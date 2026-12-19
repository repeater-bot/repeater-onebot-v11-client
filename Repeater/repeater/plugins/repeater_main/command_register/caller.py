import sys
import time
import uuid
import asyncio
from croniter import croniter
from datetime import datetime
from ..assist import (
    PersonaInfo,
    SendMsg,
    SendType,
    Scene,
    Namespace,
    Variables,
    format_time_duration_ns
)
from ..cmd_info import CmdTypes
from ..client_configs import storage_configs
from ..exceptions import *
from nonebot.exception import NoneBotException
from typing import (
    Any,
    Type,
    Callable,
    Awaitable,
    TypeVar,
    Union,
    NoReturn,
    Hashable,
    Generator
)
from nonebot import on_command, on_message
from nonebot import get_driver
from nonebot.matcher import Matcher
from nonebot.params import CommandArg
from nonebot.adapters.onebot.v11 import Bot, MessageEvent, Message
from ..logger import logger as base_logger
from .objects import (
    CommandPackage,
    ListenType,
    RunningPackage,
    SubCmdBreaked,
    SubCmdExit,
    ListenerPackage,
    LettersPackage,
    PipePackage,
    StatusPackage,
    ListenSendPackage,
    SendDatas,
)
from .external_trigger import register_external_trigger, et_server, ETCHandlerResult
from contextvars import ContextVar

T_Handler_Result = TypeVar("T_Handler_Result")

logger = base_logger.bind(module = "Framework")

class CommandCaller:
    """
    复读机命令调度器
    """

    # 命令注册索引
    commands: dict[Type[CommandPackage[Any]], CommandPackage[Any]] = {}
    triggers: dict[str | tuple[str, ...], Type[CommandPackage[Any]]] = {}
    class_names: dict[str, Type[CommandPackage[Any]]] = {}
    classes: set[type[CommandPackage[Any]]] = set()
    types: dict[str | CmdTypes, set[Type[CommandPackage[Any]]]] = {}
    matchers: dict[Type[CommandPackage[Any]], Type[Matcher]] = {}
    components: dict[str, Type[CommandPackage[Any]]] = {}

    # 运行中的命令
    runnings: dict[uuid.UUID, RunningPackage] = {}
    running_map: dict[Namespace, set[uuid.UUID]] = {}
    running_packages: dict[Type[CommandPackage[Any]], set[uuid.UUID]] = {}
    running_lock = asyncio.Lock()

    # 变量系统
    variables: dict[Namespace, Variables[str]] = {}
    variable_lock = asyncio.Lock()

    # 消息监听器
    message_listener: dict[uuid.UUID, ListenerPackage] = {}
    message_listener_map: dict[Namespace | Scene, set[uuid.UUID]] = {}
    low_priority_listener_map: dict[Namespace | Scene, set[uuid.UUID]] = {}
    message_listener_lock: asyncio.Lock = asyncio.Lock()

    # 发送监听器
    send_listener: dict[uuid.UUID, ListenSendPackage] = {}
    send_listener_map: dict[Scene, set[uuid.UUID]] = {}
    send_listener_lock: asyncio.Lock = asyncio.Lock()

    # 信件监听器
    # 
    # PS：信件是一种命令对命令的通信通道
    # 通过提交命名信件与监听命名信件来实现通信并传递数据
    letters_listener: dict[uuid.UUID, LettersPackage[Any]] = {}
    letters_listener_map: dict[Hashable, uuid.UUID] = {}
    letters_listener_lock: asyncio.Lock = asyncio.Lock()

    # 管道系统
    # 通过管道实现命令对命令的全双工通信
    pipes: dict[uuid.UUID, PipePackage[Any, Any]] = {}
    pipe_map: dict[Hashable, uuid.UUID] = {}
    pipe_lock: asyncio.Lock = asyncio.Lock()

    # 状态系统
    # 通过状态实现命令对命令的事件通信
    # 与信件类似但不可传递数据，只能传递状态
    statuses: dict[uuid.UUID, StatusPackage] = {}
    statuses_map: dict[Hashable, uuid.UUID] = {}
    status_lock: asyncio.Lock = asyncio.Lock()

    # 外部触发器服务器循环挂载位置
    et_server_task: asyncio.Task[None] | None = None

    # 命令横向调用的索引记录
    # 正向查询可获得命令数
    # 反向查询可获得执行栈
    forward_call_index: dict[uuid.UUID, set[uuid.UUID]] = {}
    reverse_call_index: dict[uuid.UUID, uuid.UUID] = {}
    call_index_lock = asyncio.Lock()

    # 接口使用的上下文变量
    # 用于在接口中传递数据
    _identity: ContextVar[CommandPackage[Any] | None] = ContextVar("_identity", default=None)
    _task_id: ContextVar[uuid.UUID | None] = ContextVar("_task_id", default=None)

    @classmethod
    async def run_et_server(cls):
        """Run the external trigger server."""
        logger.info(
            "Starting external trigger server..."
        )
        await et_server.serve()

    @classmethod
    async def on_startup(cls):
        """
        Called by the NoneBot on_startup driver event wired in lifespan.py.

        It starts the external trigger server task when
        storage_configs.external_trigger_server.enabled is set, then broadcasts
        on_framework_startup to every registered package concurrently; exceptions from those hooks
        are swallowed by asyncio.gather(..., return_exceptions=True).
        """
        logger.info(
            "startup..."
        )

        start_time = time.perf_counter_ns()
        if storage_configs.external_trigger_server.enabled:
            cls.et_server_task = asyncio.create_task(
                cls.run_et_server()
            )
        else:
            logger.info(
                "External trigger server is disabled."
            )

        tasks: list[asyncio.Task] = []
        for command in cls.commands.values():
            tasks.append(
                asyncio.create_task(
                    command.on_framework_startup()
                )
            )
        await asyncio.gather(*tasks, return_exceptions=True)
        end_time = time.perf_counter_ns()

        logger.info(
            "Broadcast Startup Event Complete, {time:.2f}ms.",
            time = (end_time - start_time) / 1e6
        )

    @classmethod
    async def on_shutdown(cls):
        """
        Called by the NoneBot on_shutdown driver event wired in lifespan.py.

        It stops the external trigger server task if it was started, broadcasts
        on_framework_shutdown to every registered package concurrently, then calls close_packages(),
        which cancels listeners, running handlers, pipes and statuses and clears the variable and
        call indexes. Hook exceptions are swallowed by asyncio.gather(..., return_exceptions=True).
        """
        logger.info(
            "shutdown..."
        )

        start_time = time.perf_counter_ns()
        if cls.et_server_task is not None:
            await et_server.shutdown()
            cls.et_server_task.cancel()
        tasks: list[asyncio.Task] = []
        for command in cls.commands.values():
            tasks.append(
                asyncio.create_task(
                    command.on_framework_shutdown()
                )
            )
        await asyncio.gather(*tasks, return_exceptions=True)

        await cls.close_packages()
        
        end_time = time.perf_counter_ns()

        logger.info(
            "Broadcast Shutdown Event Complete, {time:.2f}ms.",
            time = (end_time - start_time) / 1e6
        )

    @classmethod
    async def on_bot_connect(cls, bot: Bot):
        """
        Called by the NoneBot on_bot_connect driver event wired in lifespan.py.

        It registers the external-trigger callback for bot.self_id first, then broadcasts
        on_bot_connect(bot) to every registered package concurrently; hook exceptions are swallowed
        by asyncio.gather(..., return_exceptions=True).

        :param bot: bot instance
        """
        logger.info(
            "bot {bot_id} connect...",
            bot_id = bot.self_id
        )

        start_time = time.perf_counter_ns()
        async def external_trigger_callback(
                handler: str,
                event: MessageEvent,
                args: Message | None,
                output: bool = True
            ) -> ETCHandlerResult:
            nonlocal cls, bot
            package = cls.match_trigger_or_component(handler)
                
            messages, rendered_texts, result = await cls.external_enter(
                package = package,
                bot = bot,
                event = event,
                args = args,
                output = output
            )

            retcode: int = 0

            if isinstance(result, SubCmdExit):
                retcode = result.code

            return ETCHandlerResult(
                messages,
                rendered_texts,
                retcode
            )

        
        register_external_trigger.register(
            bot.self_id,
            external_trigger_callback
        )

        tasks: list[asyncio.Task] = []
        for command in cls.commands.values():
            tasks.append(
                asyncio.create_task(
                    command.on_bot_connect(bot)
                )
            )
        await asyncio.gather(*tasks, return_exceptions=True)
        end_time = time.perf_counter_ns()

        logger.info(
            "Broadcast Connect Event Complete, {time:.2f}ms.",
            time = (end_time - start_time) / 1e6
        )

    @classmethod
    async def on_bot_disconnect(cls, bot: Bot):
        """
        Called by the NoneBot on_bot_disconnect driver event wired in lifespan.py.

        It unregisters the external-trigger callback for bot.self_id first, then broadcasts
        on_bot_disconnect(bot) to every registered package concurrently; hook exceptions are
        swallowed by asyncio.gather(..., return_exceptions=True).

        :param bot: bot instance
        """
        logger.info(
            "bot {bot_id} disconnect...",
            bot_id = bot.self_id
        )

        start_time = time.perf_counter_ns()
        register_external_trigger.unregister(bot.self_id)

        tasks: list[asyncio.Task] = []
        for command in cls.commands.values():
            tasks.append(
                asyncio.create_task(
                    command.on_bot_disconnect(bot)
                )
            )
        await asyncio.gather(*tasks, return_exceptions=True)
        end_time = time.perf_counter_ns()

        logger.info(
            "Broadcast Disconnect Event Complete, {time:.2f}ms.",
            time = (end_time - start_time) / 1e6
        )

    @classmethod
    async def close_packages(cls):
        """
        Close all packages.
        """
        async with cls.message_listener_lock:
            for listening in cls.message_listener.values():
                listening.cancel()
            
            cls.message_listener = {}
            cls.message_listener_map = {}
            cls.low_priority_listener_map = {}

        async with cls.running_lock:
            for runnings in cls.runnings.values():
                runnings.cancel()

            cls.runnings = {}
            cls.running_map = {}
            cls.running_packages = {}

        async with cls.letters_listener_lock:
            for letter in cls.letters_listener.values():
                letter.cancel()
            
            cls.letters_listener = {}
            cls.letters_listener_map = {}

        async with cls.pipe_lock:
            for pipe in cls.pipes.values():
                await pipe.close()

            cls.pipes = {}
            cls.pipe_map = {}

        async with cls.status_lock:
            for status in cls.statuses.values():
                status.cancel()

            cls.statuses = {}
            cls.statuses_map = {}

        async with cls.variable_lock:
            cls.variables = {}

        async with cls.call_index_lock:
            cls.forward_call_index = {}
            cls.reverse_call_index = {}

    @classmethod
    def get_task_id(cls) -> uuid.UUID:
        """
        Get task id.

        :return: task id
        """
        task_id = cls._task_id.get()
        if task_id is None:
            raise RuntimeError(f"This interface is not used in the {cls.__name__} context.")
        return task_id

    @staticmethod
    def cmd_prefixs() -> set[str]:
        """
        Get command prefixs.

        :return: command prefixs
        """
        return get_driver().config.command_start

    @staticmethod
    def delimiters() -> set[str]:
        """
        Get command delimiters.

        :return: command delimiters
        """
        return get_driver().config.command_sep
    
    @classmethod
    def match_trigger(cls, trigger: str | tuple[str, ...]) -> Type[CommandPackage[Any]]:
        """
        Match trigger to command package.

        :param trigger: trigger
        :return: command package
        """
        return cls.triggers[trigger]

    @classmethod
    def match_component(cls, component: str) -> Type[CommandPackage[Any]]:
        """
        Match component to command package.

        :param component: component
        :return: command package
        """
        return cls.components[component]

    @classmethod
    async def has_running_task(cls, namespace: Namespace, task: uuid.UUID) -> bool:
        """
        Check if a task is running.

        :param namespace: namespace
        :param task: task
        :return: True if task is running, False otherwise
        """
        async with cls.running_lock:
            return task in cls.running_map.get(namespace, set())

    @classmethod
    async def get_runnings(cls, namespace: Namespace) -> set[RunningPackage]:
        """
        Get running tasks.

        :param namespace: namespace
        :return: set of running tasks
        """
        async with cls.running_lock:
            runnings = cls.running_map.get(namespace, set())
            return {cls.runnings[i] for i in runnings if i in cls.runnings}

    @classmethod
    async def get_running_ids(cls, namespace: Namespace) -> set[uuid.UUID]:
        """
        Get running tasks.

        :param namespace: namespace
        :return: set of running tasks
        """
        async with cls.running_lock:
            runnings = cls.running_map.get(namespace, set())
            return {i for i in runnings if i in cls.runnings}

    @classmethod
    async def get_running(cls, namespace: Namespace, task_id: uuid.UUID) -> RunningPackage | None:
        """
        Get running task.

        :param namespace: namespace
        :param task_id: task id
        :return: running task
        """
        async with cls.running_lock:
            runnings = cls.running_map.get(namespace, set())
            if task_id not in runnings:
                return None
            return cls.runnings.get(task_id)

    @classmethod
    async def now_running(cls) -> RunningPackage | None:
        """
        Gets the RunningPackage that is currently running.
        """
        async with cls.running_lock:
            task = cls.get_task_id()
            return cls.runnings.get(task)

    @classmethod
    async def get_global_running(cls, task_id: uuid.UUID) -> RunningPackage | None:
        """
        Get running task.

        :param task_id: task id
        :return: running task
        """
        async with cls.running_lock:
            if task_id not in cls.runnings:
                return None
            return cls.runnings.get(task_id)
        
    @classmethod
    async def another_running(cls, namespace: Namespace | None = None) -> set[uuid.UUID]:
        """
        Gets other tasks (not including itself) of the same type as this command that are running

        :param namespace: namespace
        :return: set of running tasks
        """
        identity = cls._identity.get()
        task_id = cls._task_id.get()
        if identity is None or task_id is None:
            raise RuntimeError(f"This interface is not used in the {cls.__name__} context.")
        async with cls.running_lock:
            runnings = cls.running_packages.get(type(identity), set())
            if namespace is not None:
                output_runnings = runnings.intersection(cls.running_map.get(namespace, set()))
            else:
                output_runnings = runnings.copy()
            output_runnings.discard(task_id)
            return output_runnings

    @classmethod
    async def all_this_running(cls, package: Type[CommandPackage[Any]], namespace: Namespace | None = None) -> set[uuid.UUID]:
        """
        Gets all tasks of the same type as this command that are running

        :param package: package
        :return: set of running tasks
        """
        async with cls.running_lock:
            runnings = cls.running_packages.get(package, set())
            if namespace is not None:
                output_runnings = runnings.intersection(cls.running_map.get(namespace, set()))
            else:
                output_runnings = runnings.copy()
            return output_runnings

    @classmethod
    def match_trigger_or_component(cls, string: str | tuple[str, ...]) -> Type[CommandPackage[Any]]:
        """
        Match a trigger or component to a command package.

        Query triggers if an initiator is used.
        If not, the component is queried.

        :param string: trigger or component
        :return: command package
        """
        if isinstance(string, str):
            package: type[CommandPackage] | None = None
            try:
                package = CommandCaller.match_component(string)
            except KeyError:
                for prefix in CommandCaller.cmd_prefixs():
                    if string.startswith(prefix):
                        package = CommandCaller.match_trigger(
                            string.removeprefix(prefix)
                        )
                        break
            if package is None:
                raise KeyError(f"Unknown component: {string}")
            return package
        elif isinstance(string, tuple):
            return cls.match_trigger(string)
        else:
            raise TypeError(f"Unsupported type: {type(string).__name__}")
    
    @classmethod
    def get_instance(cls, package: Type[CommandPackage[T_Handler_Result]]) -> CommandPackage[T_Handler_Result]:
        """
        Get the instance of the command package.

        :param package: The command package.
        :return: The instance of the command package.
        """
        return cls.commands[package]

    @classmethod
    def get_command_handler(
        cls,
        package: CommandPackage[T_Handler_Result]
    ) -> Callable[[Bot, MessageEvent, Matcher, Message], Awaitable[T_Handler_Result | Any | SubCmdBreaked | None | NoReturn]]:
        """
        Get the command handler.

        :param package: The command package.
        :param matcher: The matcher.
        :return: The command handler.
        """
        async def command_handler(
            bot: Bot,
            event: MessageEvent,
            matcher: Matcher,
            args: Message = CommandArg()
        ) -> T_Handler_Result | Any | SubCmdBreaked | None | NoReturn:
            nonlocal package
            logger.info(
                "Run command handler: {name}",
                name = package.component,
            )
            task_id = uuid.uuid4()
            persona_info ,send_msg = await package.command_enter(
                task_id = task_id,
                bot = bot,
                event = event,
                args = args,
                matcher = matcher,
            )
            return await cls.run_handle(
                task_id,
                package,
                persona_info,
                send_msg
            )
        return command_handler
    
    @classmethod
    def get_message_handler(
        cls,
        package: CommandPackage[T_Handler_Result]
    ) -> Callable[[Bot, MessageEvent, Matcher], Awaitable[T_Handler_Result | Any | SubCmdBreaked | None | NoReturn]]:
        """
        Get the message handler.

        :param package: The command package.
        :param matcher: The matcher.
        :return: The message handler.
        """
        async def message_handler(
            bot: Bot,
            event: MessageEvent,
            matcher: Matcher,
        ) -> T_Handler_Result | Any | SubCmdBreaked | None | NoReturn:
            nonlocal package
            logger.info(
                "Run message handler: {name}",
                name = package.component,
            )
            task_id = uuid.uuid4()
            persona_info ,send_msg = await package.message_enter(
                task_id = task_id,
                bot = bot,
                event = event,
                matcher = matcher,
            )
            return await cls.run_handle(
                task_id,
                package,
                persona_info,
                send_msg
            )
        return message_handler
    
    @classmethod
    async def wait_message(
        cls,
        target: Namespace | Scene,
        timeout: int | float | None = None,
        auto_cancel: bool = False,
        block_propagation: bool | Callable[[PersonaInfo], bool] = False,
        low_priority: bool = False
    ) -> PersonaInfo:
        """
        Wait for one message that reaches the target.

        The listener is one-shot: it leaves the listener tables as soon as a message is
        delivered, so a loop must call this again for every message. Use `message_future`
        instead when the listener id is needed, e.g. to cancel the wait from another task.

        :param target: The target of listening: a `Namespace` or a `Scene`.
        :param timeout: The timeout of waiting; `None` waits without a deadline.
        :param auto_cancel: Whether to remove the listener from the tables once its future is done.
        :param block_propagation: Prevents messages from being passed backward to other handlers.
        :param low_priority: Deliver through `LowFrameworkMessageListener`, the lowest-priority handler in the process: the message arrives only after every other handler has run, and a message blocked by an earlier handler never arrives at all.
        :return: `PersonaInfo` object.
        """
        future = await cls.message_future(
            target = target,
            timeout = timeout,
            auto_cancel = auto_cancel,
            block_propagation = block_propagation,
            low_priority = low_priority
        )
        result = await future
        return result
    
    @classmethod
    async def message_future(
        cls,
        target: Namespace | Scene,
        timeout: int | float | None = None,
        auto_cancel: bool = False,
        block_propagation: bool | Callable[[PersonaInfo], bool] = False,
        low_priority: bool = False
    ) -> ListenerPackage:
        """
        Create a listener and hand back its package without waiting for a message.

        The package exposes `id` and `future`; awaiting it yields the message. Unlike
        `wait_message`, the id exists before the message arrives, which is what makes
        cancellation possible: a task cancelled while waiting must call
        `cancel_message_future(id)`. Otherwise the dead listener stays in the tables, and the
        next message calls `set_result` on a cancelled future and raises `InvalidStateError`,
        breaking message dispatch.

        :param target: The target of listening: a `Namespace` or a `Scene`.
        :param timeout: The timeout of waiting; `None` waits without a deadline.
        :param auto_cancel: Whether to remove the listener from the tables once its future is done.
        :param block_propagation: Prevents messages from being passed backward to other handlers.
        :param low_priority: Deliver through `LowFrameworkMessageListener`, the lowest-priority handler in the process: the message arrives only after every other handler has run, and a message blocked by an earlier handler never arrives at all.
        :return: The `ListenerPackage` object.
        """
        source: uuid.UUID | None = cls._task_id.get()
        identity: CommandPackage[Any] | None = cls._identity.get()
        if source is None or identity is None:
            raise RuntimeError(f"This interface is not used in the {cls.__name__} context.")
        listener_id = uuid.uuid4()
        loop: asyncio.AbstractEventLoop = asyncio.get_event_loop()
        future: asyncio.Future[PersonaInfo] = loop.create_future()

        listen_package = ListenerPackage(
            future = future,
            target = target,
            id = listener_id,
            sponsor = source,
            block_propagation = block_propagation
        )

        async with cls.message_listener_lock:
            logger.info(
                "{handler}({task_id}) Create Wait {target} Message Task: {future}",
                handler = identity.component,
                task_id = source,
                target = str(target),
                future = repr(future),
            )
            if low_priority:
                cls.low_priority_listener_map.setdefault(target, set()).add(listener_id)
            else:
                cls.message_listener_map.setdefault(target, set()).add(listener_id)
            cls.message_listener[listener_id] = listen_package

        if timeout is not None:
            async def timeout_handler():
                try:
                    await asyncio.wait_for(
                        fut=asyncio.shield(
                            arg=future
                        ),
                        timeout = timeout
                    )
                except asyncio.TimeoutError:
                    async with cls.message_listener_lock:
                        logger.info(
                            "{handler}({task_id}) Timeout Wait {target} Message Task: {future}",
                            handler = identity.component,
                            task_id = source,
                            target = str(target),
                            future = repr(future),
                        )
                        listener = cls.message_listener.pop(listener_id, None)
                        if listener is not None:
                            if low_priority:
                                cls.low_priority_listener_map.pop(target, None)
                            else:
                                cls.message_listener_map.pop(target, None)
                            # 与 report_message 抢锁时消息可能刚好先到；已投递就不再写异常，
                            # 也避免对已完成的 Future 调 set_exception。
                            if not listener.done():
                                listener.set_exception(
                                    asyncio.TimeoutError(f"Message Future {listener_id} Timeout.")
                                )
            timeout_task = asyncio.create_task(
                timeout_handler()
            )

        if auto_cancel:
            async def cancel_handler():
                nonlocal cls, listener_id
                try:
                    await future
                except Exception:
                    pass
                finally:
                    task = asyncio.create_task(
                        cls.cancel_message_future(listener_id)
                    )

            cancel_task = asyncio.create_task(
                cancel_handler()
            )

        return listen_package

    @classmethod
    async def cancel_message_future(cls, listener_id: uuid.UUID) -> bool:
        """
        Cancel the wait message listener.

        :param listener_id: The listener id.
        :return: Whether the cancel is successful.
        """
        async with cls.message_listener_lock:
            logger.info(
                "Cancel Wait Message Task {listener_id}",
                listener_id = listener_id,
            )
            if listener_id in cls.message_listener:
                listener = cls.message_listener.get(listener_id)
                if listener is not None:
                    listener.cancel()
                    listener_map = cls.message_listener_map.get(listener.target)
                    if listener_map is not None:
                        listener_map.discard(listener_id)
                        if not listener_map:
                            cls.message_listener_map.pop(listener.target, None)
                    low_listener_map = cls.low_priority_listener_map.get(listener.target)
                    if low_listener_map is not None:
                        low_listener_map.discard(listener_id)
                        if not low_listener_map:
                            cls.low_priority_listener_map.pop(listener.target, None)
                cls.message_listener.pop(listener_id, None)
                logger.info(
                    "Cancel listener: {listener_id}",
                    listener_id = listener_id,
                )
                return True
        return False
    
    @classmethod
    async def wait_send(cls, target: Scene, auto_cancel: bool = False) -> SendDatas:
        """
        Wait for a message.

        :param target: The target scene.
        :return: The listen send package.
        """
        package = await cls.send_future(
            target = target,
            auto_cancel = auto_cancel,
        )
        return await package

    @classmethod
    async def send_future(cls, target: Scene, auto_cancel: bool = False) -> ListenSendPackage:
        """
        Send a future message.

        :param target: The target scene.
        :return: The listen send package.
        """
        source: uuid.UUID | None = cls._task_id.get()
        identity: CommandPackage[Any] | None = cls._identity.get()
        if source is None or identity is None:
            raise RuntimeError(f"This interface is not used in the {cls.__name__} context.")
        listener_id = uuid.uuid4()
        loop: asyncio.AbstractEventLoop = asyncio.get_event_loop()
        future: asyncio.Future[SendDatas] = loop.create_future()

        listen_package = ListenSendPackage(
            future = future,
            target = target,
            id = listener_id,
            sponsor = source
        )

        async with cls.send_listener_lock:
            logger.info(
                "{handler}({task_id}) Create Wait {target} Send Message Task: {future}",
                handler = identity.component,
                task_id = source,
                target = str(target),
                future = repr(future),
            )
            cls.send_listener_map.setdefault(target, set()).add(listener_id)
            cls.send_listener[listener_id] = listen_package

        if auto_cancel:
            async def cancel_handler():
                nonlocal cls, listener_id
                try:
                    await future
                except Exception:
                    pass
                finally:
                    task = asyncio.create_task(
                        cls.cancel_send_future(listener_id)
                    )

            cancel_task = asyncio.create_task(
                cancel_handler()
            )

        return listen_package

    @classmethod
    async def cancel_send_future(cls, listener_id: uuid.UUID) -> bool:
        """
        Cancel the send future

        :param listener_id: the listener id
        :return: True if the future is cancelled, False otherwise
        """
        async with cls.send_listener_lock:
            logger.info(
                "Cancel Wait Message Task {listener_id}",
                listener_id = listener_id,
            )
            if listener_id in cls.send_listener:
                listener = cls.send_listener.get(listener_id)
                if listener is not None:
                    listener.cancel()
                    listener_map = cls.send_listener_map.get(listener.target)
                    if listener_map is not None:
                        listener_map.discard(listener_id)
                        if not listener_map:
                            cls.send_listener_map.pop(listener.target, None)
                            
                cls.send_listener.pop(listener_id, None)
                logger.info(
                    "Cancel listener: {listener_id}",
                    listener_id = listener_id,
                )
                return True
        return False

    @classmethod
    async def create_letters(cls, name: Hashable) -> LettersPackage:
        """
        Create a letters package.

        :param name: The name of the letters package.
        :return: The letters package.
        """
        loop = asyncio.get_event_loop()
        future = loop.create_future()
        sponsor = cls._task_id.get()
        if sponsor is None:
            raise RuntimeError(f"This interface is not used in the {cls.__name__} context.")

        letters_id = uuid.uuid4()
        letters_package = LettersPackage(
            future = future,
            name = name,
            id = letters_id,
            sponsor = sponsor,
        )

        async with cls.letters_listener_lock:
            cls.letters_listener_map[name] = letters_id
            cls.letters_listener[letters_id] = letters_package

        return letters_package

    @classmethod
    async def exists_letters(cls, name: Hashable) -> bool:
        """
        Check whether the letters package exists.

        :param name: The name of the letters package.
        :return: Whether the letters package exists.
        """
        async with cls.letters_listener_lock:
            letter_id = cls.letters_listener_map.get(name)
            if letter_id is None:
                return False
            return cls.letters_listener.get(letter_id) is not None

    @classmethod
    async def submit_letters(cls, name: Hashable, value: Any) -> bool:
        """
        Submit a letters.

        :param letters_package: The letters package.
        :return: Whether the submit is successful.
        """
        async with cls.letters_listener_lock:
            letter_id = cls.letters_listener_map.pop(name, None)
            if letter_id is None:
                return False

            if letter_id:
                letters_packages = cls.letters_listener.pop(letter_id, None)
                if letters_packages is not None:
                    letters_packages.set_result(value)
                    return True
            return False

    @classmethod
    async def open_pipe(cls, name: Hashable) -> PipePackage[Any, Any]:
        """
        Open a pipe package.

        :param name: The name of the pipe package.
        :return: The pipe package.
        """
        loop = asyncio.get_event_loop()
        future = loop.create_future()
        sponsor = cls._task_id.get()
        if sponsor is None:
            raise RuntimeError(f"This interface is not used in the {cls.__name__} context.")

        pipe_id = uuid.uuid4()
        pipe_package = PipePackage(
            upstream = asyncio.Queue(),
            downstream = future,
            name = name,
            sponsor = sponsor,
            id = pipe_id,
        )

        async with cls.pipe_lock:
            if name in cls.pipe_map:
                other_pipe_id = cls.pipe_map[name]
                other_pipe = cls.pipes[other_pipe_id]
                if other_pipe.opened:
                    raise RuntimeError("The pipe is already opened.")
                other_pipe.downstream.set_result(pipe_package.upstream)
                pipe_package.downstream.set_result(other_pipe.upstream)
                other_pipe.other_id = pipe_id
                pipe_package.other_id = other_pipe_id
            else:
                cls.pipe_map[name] = pipe_id
            cls.pipes[pipe_id] = pipe_package

        return pipe_package

    @classmethod
    async def exists_pipe(cls, name: Hashable) -> bool:
        """
        Check whether the pipe package exists.

        :param name: The name of the pipe package.
        :return: Whether the pipe package exists.
        """
        async with cls.pipe_lock:
            pipe_id = cls.pipe_map.get(name)
            if pipe_id is None:
                return False
            return cls.pipes.get(pipe_id) is not None

    @classmethod
    async def close_pipe(cls, name: Hashable) -> bool:
        """
        Close a pipe package.

        :param name: The name of the pipe package.
        :return: Whether the close is successful.
        """

        async with cls.pipe_lock:
            pipe_id = cls.pipe_map.get(name)
            if pipe_id is None:
                return False
            
            pipe_package = cls.pipes.pop(pipe_id, None)
            if pipe_package is not None:
                await pipe_package.close()

                other_pipe_id = pipe_package.other_id
                if other_pipe_id is not None:
                    other_pipe = cls.pipes.pop(other_pipe_id, None)
                    if other_pipe is not None:
                        await other_pipe.close()
                return True
            return False

    @classmethod
    async def create_status(cls, name: Hashable) -> StatusPackage:
        """
        Create a status package.

        :param name: The name of the status package.
        :return: The status package.
        """
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        sponsor = cls._task_id.get()
        if sponsor is None:
            raise RuntimeError(f"This interface is not used in the {cls.__name__} context.")

        status_id = uuid.uuid4()
        status_package = StatusPackage(
            future = future,
            status_id = status_id,
            sponsor = sponsor,
            name = name,
        )

        async with cls.status_lock:
            cls.statuses_map[name] = status_id
            cls.statuses[status_id] = status_package

        return status_package

    @classmethod
    async def wait_status(cls, name: Hashable) -> None:
        """
        Wait a status.

        :param name: The name of the status.
        :return: The status.
        """
        async with cls.status_lock:
            status_id = cls.statuses_map.pop(name, None)
            if status_id is None:
                raise RuntimeError("The status is not found.")
            status_package = cls.statuses[status_id]
        await status_package.wait_finish()
    
    @classmethod
    async def finish_status(cls, name: Hashable) -> bool:
        """
        Finish a status.

        :param name: The name of the status.
        :return: Whether the finish is successful.
        """
        async with cls.status_lock:
            status_id = cls.statuses_map.pop(name, None)
            if status_id is None:
                return False
            if not status_id:
                cls.statuses_map.pop(status_id)
            status_package = cls.statuses.pop(status_id)
            status_package.finish()
            return True

    @classmethod
    async def check_status(cls, name: Hashable) -> bool:
        """
        Check a status.

        :param name: The name of the status.
        :return: Whether the status is active.
        """
        async with cls.status_lock:
            status_id = cls.statuses_map.get(name)
            if status_id is None:
                raise ValueError("The status is not found.")
            status_package = cls.statuses.get(status_id)
            if status_package is None:
                raise RuntimeError("The status is not found.")
            return not status_package.is_finished()

    @classmethod
    async def exists_status(cls, name: Hashable) -> bool:
        """
        Check whether a status exists.

        :param name: The name of the status.
        :return: Whether the status exists.
        """
        async with cls.status_lock:
            status_id = cls.statuses_map.get(name)
            if status_id is None:
                return False
            return cls.statuses.get(status_id) is not None

    @classmethod
    async def run_handle(
        cls,
        task_id: uuid.UUID,
        package: CommandPackage[T_Handler_Result],
        persona_info: PersonaInfo,
        send_msg: SendMsg,
        debug_mode: bool | None = None,
        created: asyncio.Future[RunningPackage[T_Handler_Result]] | None = None
    ) -> T_Handler_Result | Any | SubCmdBreaked | None | NoReturn:
        package_type = type(package)
        try:
            task = asyncio.create_task(
                cls.enter_handler(
                    task_id = task_id,
                    package = package,
                    persona_info = persona_info,
                    send_msg = send_msg,
                    debug_mode = debug_mode,
                )
            )
            running: RunningPackage[T_Handler_Result] = RunningPackage(
                task_id = task_id,
                start_time = time.time_ns(),
                start_monotonic_time = time.perf_counter_ns(),
                package = package,
                matcher = send_msg.send_core.matcher_type,
                persona_info = persona_info,
                send_msg = send_msg,
                task = task
            )

            async with cls.running_lock:
                cls.runnings[task_id] = running
                cls.running_map.setdefault(
                    persona_info.namespace,
                    set()
                ).add(task_id)
                cls.running_packages.setdefault(
                    package_type,
                    set()
                ).add(task_id)
        except Exception as e:
            if created is not None:
                created.set_exception(e)
            raise

        if created is not None:
            created.set_result(running)

        try:
            result = await running
            return result
        finally:
            async with cls.running_lock:
                cls.runnings.pop(task_id, None)
                if persona_info.namespace in cls.running_map:
                    user_running = cls.running_map[persona_info.namespace]
                    user_running.discard(task_id)
                    if not user_running:
                        cls.running_map.pop(persona_info.namespace, None)
                if package_type in cls.running_packages:
                    package_running = cls.running_packages[package_type]
                    package_running.discard(task_id)
                    if not package_running:
                        cls.running_packages.pop(package_type, None)
                    
    
    @classmethod
    async def enter_handler(
        cls,
        task_id: uuid.UUID,
        package: CommandPackage[T_Handler_Result],
        persona_info: PersonaInfo,
        send_msg: SendMsg,
        debug_mode: bool | None = None,
    ) -> T_Handler_Result | Any:
        """
        Enter the message handler.

        :param task_id: The task id.
        :param package: The command package.
        :param persona_info: The persona info.
        :param send_msg: The send message function.
        :param debug_mode: The debug mode.
        :return: The result of the message handler.
        """
        if debug_mode is None:
            if send_msg.is_debug_mode:
                debug_mode = True
            else:
                debug_mode = False

        cls._identity.set(package)
        cls._task_id.set(task_id)

        async def get_message_outputs(
            type: SendType,
            message: Message,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> bool | None: # only return None
            nonlocal cls, task_id, persona_info

            send_datas = SendDatas(
                type = type,
                message = message,
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
            async with cls.send_listener_lock:
                listener = cls.send_listener_map.pop(persona_info.scene, None)
                if listener is not None:
                    for listener_id in listener:
                        listener = cls.send_listener.pop(listener_id, None)
                        if listener is not None:
                            listener.set_result(send_datas)

        if send_msg.send_core.send_hook is None:
            send_hooks = [get_message_outputs]
        else:
            send_hooks = send_msg.send_core.send_hook
            send_hooks.append(get_message_outputs)

        copied_send_core = send_msg.send_core.copy(
            send_hook = send_hooks
        )

        copied_send_msg = send_msg.copy(
            send_core = copied_send_core
        )

        start_time = time.perf_counter_ns()
        result = await cls._enter_handler(
            task_id = task_id,
            package = package,
            persona_info = persona_info,
            send_msg = copied_send_msg,
            debug_mode = debug_mode,
        )
        end_time = time.perf_counter_ns()

        if isinstance(result, type):
            if issubclass(result, SubCmdExit):
                result = result()

        if isinstance(result, SubCmdExit):
            result_code = result.code
        else:
            result_code = 0
        
        logger.success(
            "Handler {handler}[{task_id}] time: {time}, result: {result}({type}), return code: {code}, debug: {debug_mode}",
            handler = package.component,
            task_id = task_id,
            time = f"{(end_time - start_time) / 1e6}ms({format_time_duration_ns(end_time - start_time, use_abbreviation=True)})",
            result = repr(result),
            code = result_code,
            type = type(result).__name__,
            debug_mode = debug_mode
        )
        return result
    
    @classmethod
    async def _enter_handler(
        cls,
        task_id: uuid.UUID,
        package: CommandPackage[T_Handler_Result],
        persona_info: PersonaInfo,
        send_msg: SendMsg,
        debug_mode: bool = False,
    ) -> T_Handler_Result | Any:
        """
        Enter the message handler lifespan.

        :param task_id: The task id.
        :param package: The command package.
        :param persona_info: The persona info.
        :param send_msg: The send message function.
        :param debug_mode: Whether to enable debug mode.
        :return: The result of the message handler.
        """
        try:
            try:
                logger.info(
                    "Enter {command}[{task_id}] from message: {message_id} ({enter_mode} Mode)",
                    command = package.component,
                    task_id = task_id,
                    message_id = persona_info.message_id,
                    enter_mode = persona_info.enter_type.name,
                )

                if not await package.enter_check(persona_info, send_msg):
                    logger.warning(
                        "Enter check blocked: {name}[{task_id}]",
                        name = package.component,
                        task_id = task_id,
                    )
                    send_msg.break_handler(1)

                if not await package.permissions_check(persona_info, send_msg):
                    logger.warning(
                        "Command {name}[{task_id}] from message {message_id} has insufficient access",
                        name = package.component,
                        message_id = persona_info.message_id,
                        task_id = task_id,
                    )
                    return await package.insufficient_access(persona_info, send_msg)
                
                if not await cls.check_acceptable_sources(package, persona_info):
                    return await package.on_unacceptable_source(persona_info, send_msg)

                if debug_mode:
                    return await package.on_debug_mode(persona_info, send_msg)
                
                task = asyncio.create_task(
                    package.enter_handler(
                        persona_info = persona_info,
                        send_msg = send_msg
                    )
                )
                return await asyncio.wait_for(
                    task,
                    timeout = storage_configs.handler_timeout,
                )
            
            except asyncio.CancelledError:
                return await package.on_cancel(persona_info, send_msg)
            except asyncio.TimeoutError:
                return await package.on_timeout(persona_info, send_msg)
            except NoneBotException as e:
                return await package.on_nonebot_exception(e, persona_info, send_msg)
            except RepeaterException as e:
                return await package.on_repeater_exception(e, persona_info, send_msg)
            except Exception as e:
                return await package.on_error(e, persona_info, send_msg)
            except BaseException as e:
                return await package.on_interpreter_error(e, persona_info, send_msg)
            finally:
                await package.handler_exit(persona_info, send_msg)
        except BreakHandler as e:
            return await package.on_exception_parser_error(e, persona_info, send_msg)

    @classmethod
    async def timed_scheduling(
        cls,
        package: Type[CommandPackage[T_Handler_Result]] | CommandPackage[T_Handler_Result],
        cron: str,
        persona_info: PersonaInfo,
        send_msg: SendMsg | None = None,
        debug_mode: bool | None = None
    ):
        if isinstance(package, CommandPackage):
            package_instance = package
        elif isinstance(package, type) and issubclass(package, CommandPackage):
            package_instance: CommandPackage[T_Handler_Result] = cls.commands[package]
        else:
            raise TypeError("package must be CommandPackage or subclass of CommandPackage")
        
        try:
            cron_iter = croniter(
                expr_format = cron,
                start_time = datetime.now()
            )
        except ValueError as e:
            raise ValueError(f"Invalid cron expression: {e}") from e
        while True:
            now = datetime.now()
            next_time = cron_iter.get_next(datetime)
            delta = next_time - now
            logger.info(
                "{command} next runtime is {next_time}(wait {delta} seconds)",
                command = package_instance.component,
                next_time = next_time,
                delta = delta.total_seconds()
            )
            await asyncio.sleep(delta.total_seconds())
            await cls.horizontal_call(
                package = package_instance,
                persona_info = persona_info,
                send_msg = send_msg,
                debug_mode = debug_mode
            )

    @classmethod
    async def _horizontal_enter(
        cls,
        task_id: uuid.UUID,
        package: CommandPackage[T_Handler_Result],
        persona_info: PersonaInfo,
        send_msg: SendMsg,
        debug_mode: bool | None = None,
        created: asyncio.Future[RunningPackage[T_Handler_Result]] | None = None
    ):
        now_task_id = cls._task_id.get()
        identity = cls._identity.get()
        if now_task_id is None or identity is None:
            raise RuntimeError(f"This interface is not used in the {cls.__name__} context.")

        async with cls.call_index_lock:
            childs = cls.forward_call_index.setdefault(now_task_id, set())
            childs.add(task_id)

            cls.reverse_call_index[task_id] = now_task_id

        logger.info(
            "Horizontal Enter {handler}({task_id}) -> {sub_handler}({sub_task_id})",
            handler = identity.component,
            task_id = now_task_id,
            sub_handler = package.component,
            sub_task_id = task_id
        )
        
        try:
            return await cls.run_handle(
                task_id = task_id,
                package = package,
                persona_info = persona_info,
                send_msg = send_msg,
                debug_mode = debug_mode,
                created = created
            )
        finally:
            async with cls.call_index_lock:
                childs = cls.forward_call_index.get(now_task_id)
                if childs is not None:
                    childs.discard(task_id)
                    if not childs:
                        cls.forward_call_index.pop(now_task_id)
                cls.reverse_call_index.pop(task_id, None)
    
    @classmethod
    async def horizontal_call(
        cls,
        package: Type[CommandPackage[T_Handler_Result]] | CommandPackage[T_Handler_Result],
        persona_info: PersonaInfo,
        send_msg: SendMsg | None = None,
        debug_mode: bool | None = None
    ) -> T_Handler_Result | Any:
        """
        Horizontal call handler

        :param package: CommandPackage
        :param persona_info: PersonaInfo
        :param send_msg: SendMsg
        :param debug_mode: run handler at debug mode
        :return: Handler result
        """
        if isinstance(package, CommandPackage):
            package_instance = package
        elif isinstance(package, type) and issubclass(package, CommandPackage):
            package_instance: CommandPackage[T_Handler_Result] = cls.commands[package]
        else:
            raise TypeError("package must be CommandPackage or subclass of CommandPackage")
        
        task_id = uuid.uuid4()
        persona_info_copy, send_msg_copy = await package_instance.horizontal_enter(persona_info, send_msg, task_id)
        return await cls._horizontal_enter(
            task_id = task_id,
            package = package_instance,
            persona_info = persona_info_copy,
            send_msg = send_msg_copy,
            debug_mode = debug_mode
        )

    @classmethod
    async def horizontal_enter_wait_created(
        cls,
        package: Type[CommandPackage[T_Handler_Result]] | CommandPackage[T_Handler_Result],
        persona_info: PersonaInfo,
        send_msg: SendMsg | None = None,
        debug_mode: bool | None = None
    ) -> RunningPackage[T_Handler_Result]:
        """
        Horizontal call handler and waiting for the running package to created.

        :param package: CommandPackage
        :param persona_info: PersonaInfo
        :param send_msg: SendMsg
        :param debug_mode: DebugMode
        :return: RunningPackage
        """
        if isinstance(package, CommandPackage):
            package_instance = package
        elif isinstance(package, type) and issubclass(package, CommandPackage):
            package_instance: CommandPackage[T_Handler_Result] = cls.commands[package]
        else:
            raise TypeError("package must be CommandPackage or subclass of CommandPackage")
        
        task_id = uuid.uuid4()
        persona_info_copy, send_msg_copy = await package_instance.horizontal_enter(persona_info, send_msg, task_id)
        loop = asyncio.get_running_loop()
        created: asyncio.Future[RunningPackage[T_Handler_Result]] = loop.create_future()
        async def _task_exception_processor():
            nonlocal cls
            nonlocal task_id
            nonlocal package_instance
            nonlocal persona_info_copy
            nonlocal send_msg_copy
            nonlocal debug_mode
            nonlocal created

            try:
                await cls._horizontal_enter(
                    task_id = task_id,
                    package = package_instance,
                    persona_info = persona_info_copy,
                    send_msg = send_msg_copy,
                    debug_mode = debug_mode,
                    created = created,
                )
            except BaseException as e:
                created.set_exception(e)
        
        task = asyncio.create_task(
            coro=_task_exception_processor(),
        )
        return await created

    @classmethod
    async def external_enter(
        cls,
        package: Type[CommandPackage[T_Handler_Result]] | CommandPackage[T_Handler_Result],
        bot: Bot,
        event: MessageEvent,
        args: Message | None = None,
        output: bool = True,
        debug_mode: bool | None = None
    ) -> tuple[list[Message], list[str], T_Handler_Result | Any]:
        """
        Horizontal call handler and waiting for the running package to created.

        :param package: CommandPackage
        :param bot: Bot
        :param event: MessageEvent
        :param args: Message
        :param output: bool
        :param debug_mode: bool
        :return: Output Messages, Handler Result
        """
        if isinstance(package, CommandPackage):
            package_instance = package
        elif isinstance(package, type) and issubclass(package, CommandPackage):
            package_instance: CommandPackage[T_Handler_Result] = cls.commands[package]
        else:
            raise TypeError("package must be CommandPackage or subclass of CommandPackage")
        
        task_id = uuid.uuid4()
        persona_info, send_msg = await package_instance.external_enter(
            task_id = task_id,
            bot = bot,
            event = event,
            args = args,
            output = output
        )

        outputs: list[Message] = []
        async def get_message_outputs(
            type: SendType,
            message: Message,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ):
            nonlocal outputs
            outputs.append(message)

        rendered_texts: list[str] = []
        async def get_rendered_text(
            text: str,
            style: str | None = None,
            image_expiry_time: int | None = None,
            html_template: str | None = None,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            width: int | None = None,
            height: int | None = None,
            direct_output: bool | None = None,
            no_pre_labels: bool | None = None,
            no_escape: bool | None = None,
            quality: int | None = None
        ):
            nonlocal rendered_texts
            rendered_texts.append(text)

        send_hooks = send_msg.send_core.send_hook or []
        render_hooks = send_msg.send_core.render_hook or []

        send_hooks.append(get_message_outputs)
        render_hooks.append(get_rendered_text)

        copied_send_core = send_msg.send_core.copy(
            send_hook = send_hooks,
            render_hook = render_hooks
        )

        copied_send_msg = send_msg.copy(
            send_core = copied_send_core
        )

        result = await cls.run_handle(
            task_id = task_id,
            package = package_instance,
            persona_info = persona_info,
            send_msg = copied_send_msg,
            debug_mode = debug_mode
        )
        return outputs, rendered_texts, result

    
    @staticmethod
    async def check_acceptable_sources(package: CommandPackage[T_Handler_Result], persona_info: PersonaInfo) -> bool:
        """
        Check if the persona is allowed to call the command

        :param package: CommandPackage
        :param persona_info: PersonaInfo
        :return: True if the persona is allowed to call the command, False otherwise
        """
        if package.acceptable_sources is None:
            return True
        return persona_info.source in package.acceptable_sources

    @classmethod
    def register(
        cls,
        package: Type[CommandPackage[T_Handler_Result]]
    ) -> Type[CommandPackage[T_Handler_Result]]:
        """
        Register a command

        :param package: CommandPackage
        :return: CommandPackage
        """
        return cls._register(
            package,
            args = (),
            kwargs = {}
        )

    @classmethod
    def register_with_args(
        cls,
        *args,
        **kwargs,
    ) -> Callable[[Type[CommandPackage[T_Handler_Result]]], type[CommandPackage[T_Handler_Result]]]:
        """
        Register a command with args

        :param args: args
        :param kwargs: kwargs
        :return: a decorator that registers a command with args
        """
        def _decorator(package: Type[CommandPackage[T_Handler_Result]]) -> Type[CommandPackage[T_Handler_Result]]:
            """
            Register a command with args

            WARNING: This is a decorator, so if you get this function, pass a command class into it.
            It will pass the data to the registry through the closure.

            :param package: CommandPackage
            :return: CommandPackage
            """
            nonlocal args, kwargs
            return cls._register(
                package,
                args = args,
                kwargs = kwargs
            )
        return _decorator
    
    @classmethod
    def register_with_all_init_args(
        cls,
        *args,
        **kwargs,
    ) -> Callable[[Type[CommandPackage[T_Handler_Result]]], type[CommandPackage[T_Handler_Result]]]:
        """
        Register a command with all init args

        :param args: args
        :param kwargs: kwargs
        :return: a decorator that registers a command with args
        """
        def _decorator(package: Type[CommandPackage[T_Handler_Result]]) -> Type[CommandPackage[T_Handler_Result]]:
            """
            Register a command with args

            WARNING: This is a decorator, so if you get this function, pass a command class into it.
            It will pass the data to the registry through the closure.

            :param package: CommandPackage
            :return: CommandPackage
            """
            nonlocal args, kwargs
            return cls._register(
                package,
                args = args,
                kwargs = kwargs,
                init_only = False
            )
        return _decorator
    
    @classmethod
    def _register(
        cls,
        package: Type[CommandPackage[T_Handler_Result]],
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        init_only: bool = True
    ) -> Type[CommandPackage[T_Handler_Result]]:
        """
        Register a command

        :param package: CommandPackage Type
        :param args: args
        :param kwargs: kwargs
        :param init_only: if True, only init args are used
        :return: CommandPackage Type
        """
        if package.enabled:
            register_start_time = time.perf_counter_ns()
            try:
                package_instance, matcher, handler = cls._make_pack(
                    package,
                    args = args,
                    kwargs = kwargs,
                    init_only = init_only
                )
            except Exception as e:
                package.on_reg_failed(*sys.exc_info())
                raise # Make sure the follow-up will not be carried out.
            
            cls._reg_package_instance(
                package = package,
                package_instance = package_instance,
                matcher = matcher,
                handler = handler
            )
            if init_only:
                package_instance.__post_init__()
            else:
                package_instance.__post_init__(*args, **kwargs)
            package_instance.__time_for_registered__ = time.time_ns()
            register_end_time = time.perf_counter_ns()
            package_instance.__time_for_registered_monotonic__ = register_end_time

            logger.info(
                "Register command {name} done, cost {cost:.3f} ms",
                name = package_instance.component,
                cost = (register_end_time - register_start_time) / 1e6
            )
        return package
    
    @classmethod
    def _make_pack(
        cls,
        package: Type[CommandPackage[T_Handler_Result]],
        args: tuple[Any, ...],
        kwargs: dict[str, Any],
        init_only: bool = True
    )  -> tuple[
        CommandPackage[T_Handler_Result], # package_instance
        type[Matcher], # matcher
        Union[
        # Command Handler
            Callable[
                [Bot, MessageEvent, Matcher, Message],
                Awaitable[T_Handler_Result | Any | SubCmdBreaked | None]
            ],
            # Message Handler
            Callable[
                [Bot, MessageEvent, Matcher],
                Awaitable[T_Handler_Result | Any | SubCmdBreaked | None]
            ]
        ]
    ]:
        """
        Make a command package instance

        :param package: Package class
        :param args: Package class initialization parameters
        :param kwargs: Package class initialization parameters
        :param init_only: if True, only init args are used
        :return: package_instance, matcher, handler
        """
        package.on_before_instantiate()

        if package.__raw_new__ is None:
            package_raw_new = package.__new__
            def package_new(cls: Type[CommandPackage[T_Handler_Result]], *new_args: Any, **new_kwargs: Any):
                nonlocal package_raw_new, args, kwargs, init_only
                package_instance = package_raw_new(cls, *new_args, **new_kwargs)
                if init_only:
                    package_instance.__pre_init__()
                else:
                    package_instance.__pre_init__(*args, **kwargs)
                return package_instance
            package.__new__ = package_new
            package.__raw_new__ = package_raw_new

        package_instance = package(*args, **kwargs)
        package_instance.__time_for_created__ = time.time_ns()
        package_instance.__time_for_created_monotonic__ = time.perf_counter_ns()
            
        match package_instance.listen_type:
            case ListenType.Command:
                matcher = cls._create_command_matcher(package_instance)
                if storage_configs.log_registed_handler_name:
                    logger.info(
                        "Register Command Handler: {name}",
                        name = package_instance.component
                    )
                handler = cls.get_command_handler(package_instance)
            case ListenType.Message:
                matcher = cls._create_message_matcher(package_instance)
                if storage_configs.log_registed_handler_name:
                    logger.info(
                        "Register Message Handler: {name}",
                        name = package_instance.component
                    )
                handler = cls.get_message_handler(package_instance)
            case _:
                raise ValueError(f"{package_instance.listen_type} is not supported")
        return package_instance, matcher, handler
    
    @classmethod
    def _reg_package_instance(
        cls,
        package: Type[CommandPackage[T_Handler_Result]],
        package_instance: CommandPackage[T_Handler_Result],
        matcher: Type[Matcher],
        handler: Union[
            # Command Handler
            Callable[
                [Bot, MessageEvent, Matcher, Message],
                Awaitable[T_Handler_Result | Any | SubCmdBreaked | None]
            ],
            # Message Handler
            Callable[
                [Bot, MessageEvent, Matcher],
                Awaitable[T_Handler_Result | Any | SubCmdBreaked | None]
            ]
        ]
    ) -> None:
        """
        Register a package instance

        :param package: Package class
        :param package_instance: Package instance
        :param matcher: Matcher class
        :param handler: Handler function
        """
        matcher.append_handler(handler)
        cls._reg_package(
            package = package,
            package_instance = package_instance,
            matcher = matcher
        )
        package_instance.on_registed()
    
    @classmethod
    def _unreg_package_instance(
        cls,
        package: Type[CommandPackage[T_Handler_Result]],
    ) -> tuple[
        CommandPackage[Any],
        type[Matcher] | None
    ]:
        """
        Unregister a package instance

        :param package: Package class
        :return: Package instance and Matcher class
        """
        package_instance: CommandPackage[Any] | None = cls.commands.pop(package, None)
        if package_instance is None:
            raise KeyError("We can not log off all resources from the package instance because we can not find the package instance.")
        main_trigger: Type[CommandPackage[Any]] | None = cls.triggers.pop(package.cmd, None)
        if package_instance.cmd_type in cls.types:
            cls.types[package_instance.cmd_type].discard(package)
        triggers: list[Type[CommandPackage[T_Handler_Result]] | None] = []
        components: Type[CommandPackage[Any]] | None = cls.components.pop(package_instance.component, None)
        classes: Type[CommandPackage[Any]] | None = cls.classes.discard(package)
        class_names: Type[CommandPackage[Any]] | None = cls.class_names.pop(package.__name__, None)
        if package_instance.aliases is not None:
            triggers = [
                cls.triggers.pop(trigger, None)
                for trigger in
                cls.get_package_aliases(package_instance)
            ]
        
        matcher: Type[Matcher] | None = cls.matchers.pop(package, None)

        return (
            package_instance,
            matcher
        )

    
    @classmethod
    def _reg_package(
        cls,
        package: Type[CommandPackage[T_Handler_Result]],
        package_instance: CommandPackage[T_Handler_Result],
        matcher: Type[Matcher]
    ) -> None:
        """
        Register package to resource pool

        :param package: package class
        :param package_instance: package instance
        :param matcher: matcher class
        """
        if package in cls.commands:
            package_instance.on_duplicate_handler()
        cls.commands[package] = package_instance

        if package in cls.matchers:
            package.on_duplicate_matcher(matcher)
        cls.matchers[package] = matcher

        cls._reg_cmd_types(package_instance.cmd_type, package)

        if package in cls.classes:
            package.on_duplicate_type()
        cls.classes.add(package)

        if package_instance.component in cls.components:
            package_instance.on_duplicate_component(
                cls.components[package_instance.component]
            )
        cls.components[package_instance.component] = package
        
        if package.__name__ in cls.class_names:
            package.on_duplicate_class_name(
                cls.class_names[package.__name__]
            )
        cls.class_names[package.__name__] = package
        
        if package_instance.listen_type == ListenType.Command:
            cls._reg_triggers(package_instance.cmd, package)
            if package_instance.aliases:
                for trigger in cls.get_package_aliases(package_instance):
                    cls._reg_triggers(trigger, package)
        
        if storage_configs.loading.recommended_class_name_is_trigger:
            if package.aliases is not None:
                commands = cls.get_package_aliases(package_instance)
            else:
                commands = set()

            if hasattr(package, "cmd"):
                commands.add(package.cmd)

            if package.__name__ not in commands:
                logger.warning(
                    "Recommended class name is trigger, but {class_name} is not",
                    class_name = package_instance.component
                )
    
    @classmethod
    def _reg_cmd_types(cls, cmd_type: str | CmdTypes, package: Type[CommandPackage[T_Handler_Result]]) -> None:
        """
        Register package to types pool

        :param cmd_type: Command type
        :param package: Package
        """
        types_list: set[Type[CommandPackage[Any]]] = cls.types.setdefault(cmd_type, set())
        types_list.add(package)
    
    @classmethod
    def _reg_triggers(cls, trigger: str | tuple[str, ...], package: Type[CommandPackage[T_Handler_Result]]) -> None:
        """
        Register package to triggers pool

        :param trigger: Trigger
        :param package: Package
        """
        if trigger in cls.triggers:
            package.on_duplicate_trigger(cls.triggers[trigger])
        cls.triggers[trigger] = package
    
    @classmethod
    def registed_info_table(cls) -> Generator[str, None, None]:
        """
        Get registed info table
        """
        total = len(cls.commands)
        yield f"Registed {total} commands"
        yield f"Registed {len(cls.triggers)} triggers"
        yield f"Registed {len(cls.components)} components"
        
        if total > 0:
            yield "Repeater:"
            for cmd_type, packages in cls.types.items():
                if isinstance(cmd_type, CmdTypes):
                    yield f"  {cmd_type.value}({len(packages) / total:.2%})"
                else:
                    yield f"  {cmd_type}({len(packages) / total:.2%})"
                for package in packages:
                    package_instance = cls.commands[package]
                    yield f"    {package_instance.component}"

    @classmethod
    def log_registed_info(cls) -> None:
        """
        Log registed info
        """
        for info in cls.registed_info_table():
            logger.info(
                "{info}",
                info = info
            )
    
    @classmethod
    def destroy(cls, package: Type[CommandPackage[T_Handler_Result]]) -> None:
        """
        Destroy a Handler

        :param package: The package of the Handler
        """
        if package in cls.commands:
            package_instance, matcher = cls._unreg_package_instance(package)

            logger.info(
                "Destroy Handler: {name}",
                name = package_instance.component
            )
            
            package_instance.on_destroy()
            if matcher is not None:
                matcher.destroy()
    
    @classmethod
    async def adestroy(cls, package: Type[CommandPackage[T_Handler_Result]]) -> None:
        """
        Destroy a Handler on an async context
        
        :param package: The package of the Handler
        """
        if package in cls.commands:
            package_instance, matcher = cls._unreg_package_instance(package)

            logger.info(
                "Async Destroy command: {name}",
                name = package_instance.component
            )
            
            await package_instance.on_adestroy()
            if matcher is not None:
                matcher.destroy()

    @staticmethod
    def get_package_aliases(package: CommandPackage) -> set[str | tuple[str, ...]]:
        """
        Get the aliases of a package

        :param package: The package of the Handler
        :return: The aliases
        """
        aliases: set[str | tuple[str, ...]]
        if isinstance(package.aliases, set):
            aliases = package.aliases.copy()
        elif package.aliases is not None:
            aliases = set(package.aliases)
        else:
            aliases = set()
        
        if storage_configs.loading.component_is_trigger:
            aliases.add(package.component)

        return aliases
    
    @classmethod
    def _create_command_matcher(cls, package: CommandPackage) -> Type[Matcher]:
        """
        Create a matcher for a package

        :param package: The package of the Handler
        :return: The matcher
        """
        if package.listen_type == ListenType.Command:
            matcher = on_command(
                cmd = package.cmd,
                rule = package.rule,
                aliases = cls.get_package_aliases(package),
                force_whitespace = package.force_whitespace,
                permission = package.permission,
                handlers = package.handlers,
                temp = package.temp,
                expire_time = package.expire_time,
                priority = package.priority,
                block = package.block,
                state = package.state,
            )
            return matcher
        else:
            raise ValueError(f"Unknown listen type: {package.listen_type}")
    
    @classmethod
    def _create_message_matcher(cls, package: CommandPackage) -> Type[Matcher]:
        """
        Create a matcher for a package

        :param package: The package of the Handler
        :return: The matcher
        """
        if package.listen_type == ListenType.Message:
            matcher = on_message(
                rule = package.rule,
                permission = package.permission,
                handlers = package.handlers,
                temp = package.temp,
                expire_time = package.expire_time,
                priority = package.priority,
                block = package.block,
                state = package.state,
            )
            return matcher
        else:
            raise ValueError(f"Unknown listen type: {package.listen_type}")

    @classmethod
    def _submit_message(
        cls,
        task_ids: set[uuid.UUID],
        persona_info: PersonaInfo,
    ) -> list[ListenerPackage]:
        listeners: list[ListenerPackage] = []
        for listener_id in task_ids:
            listener = cls.message_listener.pop(listener_id)
            if listener:
                listener.set_result(persona_info)
                listeners.append(listener)
                logger.info(
                    "{namespace} Message Wait Finished",
                    namespace = persona_info.namespace_str,
                )
        return listeners
    
    @classmethod
    def _report_message(
        cls,
        persona_info: PersonaInfo,
    ):
        namespace = persona_info.namespace
        scene = persona_info.scene
        listeners: list[ListenerPackage] = []
        if namespace in cls.message_listener_map:
            listener_ids = cls.message_listener_map.pop(namespace, None)
            if listener_ids is not None:
                listeners.extend(
                    cls._submit_message(
                        task_ids = listener_ids,
                        persona_info = persona_info
                    )
                )

        if scene in cls.message_listener_map:
            listener_ids = cls.message_listener_map.pop(scene, None)
            if listener_ids is not None:
                listeners.extend(
                    cls._submit_message(
                        task_ids = listener_ids,
                        persona_info = persona_info
                    )
                )
        return listeners
    
    @classmethod
    def _low_report_message(
        cls,
        persona_info: PersonaInfo,
    ):
        namespace = persona_info.namespace
        scene = persona_info.scene
        listeners: list[ListenerPackage] = []
        if namespace in cls.low_priority_listener_map:
            listener_ids = cls.low_priority_listener_map.pop(namespace, None)
            if listener_ids is not None:
                listeners.extend(
                    cls._submit_message(
                        task_ids = listener_ids,
                        persona_info = persona_info
                    )
                )

        if scene in cls.low_priority_listener_map:
            listener_ids = cls.low_priority_listener_map.pop(scene, None)
            if listener_ids is not None:
                listeners.extend(
                    cls._submit_message(
                        task_ids = listener_ids,
                        persona_info = persona_info
                    )
                )
        return listeners
    
    @classmethod
    async def report_message(
        cls,
        persona_info: PersonaInfo,
        send_msg: SendMsg,
        allow_block_propagation: bool = False,
        low_priority: bool = False,
    ):
        """
        Submits a new message to the listening system.
        
        :param persona_info: The `PersonaInfo` object of the message
        """
        async with cls.message_listener_lock:

            if low_priority:
                listeners = cls._low_report_message(
                    persona_info = persona_info
                )
            else:
                listeners = cls._report_message(
                    persona_info = persona_info
                )
            
            for listener in listeners:
                if not allow_block_propagation:
                    continue
                block = listener.block_propagation
                if callable(block):
                    block = block(persona_info)
                if block:
                    send_msg.block_propagation()