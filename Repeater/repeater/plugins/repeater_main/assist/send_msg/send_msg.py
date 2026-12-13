import asyncio

from io import BytesIO
from croniter import croniter
from datetime import datetime
from pathlib import Path
from nonebot.adapters.onebot.v11 import MessageSegment, Message
from ..assist_func import (
    text_length_score,
    text_content_cutter,
)
from ...client_configs import REPEATER_DEBUG_MODE, storage_configs
from ..user_config import ChatOutput
from ..network import HTTPCode
from ..persona_info import PersonaInfo
from ..scene import Scene
from ..namespace import Namespace
from ..response import Response
# circular import
from ..base_client import (
    ContentUnit
)
from ..special_values import NoGive, nogive, is_no_give
from typing import (
    Iterable,
    Any,
    Callable,
    NoReturn,
    TypeVar,
    Literal,
    overload
)
from .sending_buffer_unit import SendingBufferUnit
from ...logger import logger as base_logger
from .send_type import SendType
from .text_render_exceptions import (
    TextRenderException,
)
from .zone_ugc_right import ZoneUGCRight
from .typings import (
    SEND_HOOK,
    RENDER_HOOK,
)
from .send_core import BaseSendCore
from .format_chat_context import format_chat_context

logger = base_logger.bind(module = "SendMsg")

T_RESPONSE = TypeVar("T_RESPONSE")

class SendMsg:
    r"""
    Repeater 统一消息发送处理对象

    Usage:

        >>> send_msg = SendMsg(
        ...     component = component,
        ...     send_core = SendCore(
        ...         persona_info = PersonaInfo(
        ...             bot = bot,
        ...             event = event,
        ...             args = args
        ...         ),
        ...         matcher = matcher # Matcher Instance
        ...     )
        ... )
        ...
        >>> # 发送提示信息
        >>> await send_msg.send_prompt(
        ...     message
        ...     continue_handler = True # 使用 continue_handler 保证不中断流程
        ... )
        >>> # 解析一个响应对象，并发送结果
        >>> await send_msg.send_response(
        ...     message
        ...     continue_handler = True
        ... )
        >>> # 发送错误信息
        >>> await send_msg.send_error(
        ...     message # 此处也可以填写异常对象
        ...     continue_handler = True
        ... )
        >>> # 先尝试将错误信息渲染为图片，如果失败再使用文本发送
        >>> await send_msg.send_error_render(
        ...     message, # 此处也可以填写异常对象
        ...     continue_handler = True
        ... )
        >>> # 像 matcher.send() 一样发送消息
        >>> await send_msg.send_any(
        ...     message,
        ...     reply = False, # SendMsg 默认会让消息添加 reply 消息段，可用这种方法将其移除
        ...     continue_handler = True
        ... )
        >>> # 发送一个文件
        >>> await send_msg.send_file(
        ...     file_path,
        ...     continue_handler = True
        ... )
        >>> # 发送一个戳一戳
        >>> await send_msg.send_poke(
        ...     continue_handler = True
        ... )
        >>> 
        >>> # 复制一个输出为 Buffer 的 SendMsg
        >>> copied_send_msg = send_msg.copy(
        ...     continue_handler = True
        ... )
        >>> # 发送一个消息到缓冲区
        >>> await copied_send_msg.send_prompt(
        ...     "Test", # 此处也可以填写字符串
        ...     continue_handler = True
        ... )
        >>> # 从缓冲区读取内容
        >>> text_buffer: list[str] = []
        >>> while copied_send_msg.buffer.qsize() > 0:
        ...     result = await copied_send_msg.buffer.get()
        ...     text_buffer.append(result.message)
        >>> # 发送一个消息
        >>> await send_msg.send_prompt(
        ...     "\n".join(text_buffer),
        ...     continue_handler = True
        ... )
        >>> 
        >>> # 复制并设置目标为 群聊 1234567890
        >>> copied_send_msg = send_msg.copy(
        ...     continue_handler = True,
        ...     target = Scene(
        ...         source = MessageSource.GROUP,
        ...         id = "1234567890",
        ...     )
        ...     send_target = SendingTarget.API # 只有设置成 API 才能绕过 Matcher 发送消息
        ... )
        >>> # 发送一个消息到群聊 1234567890
        >>> await copied_send_msg.send_prompt(
        ...     "Test", # 此处也可以填写字符串
        ...     continue_handler = True
        ... )
        >>> 
        >>> # 复制并设置目标为 用户 1234567890
        >>> copied_send_msg = send_msg.copy(
        ...     continue_handler = True,
        ...     target = Scene(
        ...         source = MessageSource.PRIVATE,
        ...         id = "1234567890",
        ...     )
        ...     send_target = SendingTarget.API # 也是只有设置成 API 才能绕过 Matcher 发送消息
        ... )
        >>> # 发送一个消息到用户 1234567890
        >>> await copied_send_msg.send_prompt(
        ...     "Test", # 此处也可以填写字符串
        ...     continue_handler = True
        ... )
        >>> # 手动退出当前层级 Handler (不终止上层)
        >>> send_msg.break_handler(0) # 可以填写返回值告诉上层自己是否是正常结束
    """
    def __init__(
            self,
            component: str,
            send_core: BaseSendCore,
        ):
        self._component: str = component
        self._send_core: BaseSendCore = send_core
        self._prefix: Message = Message()
        self._suffix: Message = Message()

    def __repr__(self) -> str:
        args_map:  list[tuple[str, Any]] = [
            ("component", self._component),
            ("send_core", self._send_core),
        ]
        return f"{self.__class__.__name__}({', '.join([f'{k}={v!r}' for k, v in args_map if v is not None])})"
    
    def copy(
            self,
            component: str | NoGive = nogive,
            send_core: BaseSendCore | NoGive = nogive
        ) -> "SendMsg":
        component = component if not is_no_give(component) else self._component
        send_core = send_core if not is_no_give(send_core) else self._send_core

        instance = self.__class__(
            component = component,
            send_core = send_core
        )
        
        return instance

    def set_prefix(self, prefix: Message):
        """
        设置消息前缀
        """
        if not isinstance(prefix, Message):
            raise TypeError("prefix must be a Message")
        self._prefix = prefix
    
    def add_prefix(self, prefix: MessageSegment | str):
        """
        添加消息前缀
        """
        self._prefix.append(prefix)
    
    def clear_prefix(self):
        """
        清空消息前缀
        """
        self._prefix = Message()

    def set_suffix(self, suffix: Message):
        """
        设置消息后缀
        """
        if not isinstance(suffix, Message):
            raise TypeError("suffix must be a Message")
        self._suffix = suffix

    def add_suffix(self, suffix: MessageSegment | str):
        """
        添加消息后缀
        """
        self._suffix.append(suffix)

    def clear_suffix(self):
        """
        清空消息后缀
        """
        self._suffix = Message()
    
    @overload
    async def __call__(
            self,
            message: str | Message,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False,
        ) -> NoReturn: ...
    
    @overload
    async def __call__(
            self,
            message: str | Message,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True,
        ) -> None: ...
    
    async def __call__(
            self,
            message: str | Message,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False,
        ) -> None | NoReturn:
        """
        发送消息
        """
        return await self.send_prompt(
            prompt = message,
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler,
        )
    
    @property
    def is_debug_mode(self) -> bool:
        """
        是否处于调试模式
        """
        return REPEATER_DEBUG_MODE
    
    @property
    def persona_info(self) -> PersonaInfo:
        """
        当前消息的 PersonaInfo 实例
        """
        return self._send_core.persona_info

    @property
    def send_core(self) -> BaseSendCore:
        """
        当前消息的 SendCore 实例
        """
        return self._send_core
    
    @property
    def component(self) -> str:
        """
        当前消息的组件
        """
        return self._component

    @property
    def send_type(self) -> SendType:
        """
        当前消息的发送目标类型
        """
        return self._send_core._send_type

    @send_type.setter
    def send_type(self, target: SendType) -> None:
        """
        设置当前消息的发送目标类型
        """
        self._send_core._send_type = target

    @property
    def reply(self) -> MessageSegment | None:
        """
        当前消息的回复内容
        """
        return self._send_core.reply

    @property
    def prefix(self) -> Message:
        """
        当前消息的回复前缀
        """
        return self._prefix.copy()

    @property
    def suffix(self) -> Message:
        """
        当前消息的回复后缀
        """
        return self._suffix.copy()

    @property
    def target(self) -> Scene | None:
        """
        指定的发送目标
        """
        return self._send_core.target

    @property
    def send_hook(self) -> Iterable[SEND_HOOK] | None:
        """
        当前的发送钩子
        """
        return self._send_core.send_hook

    @property
    def render_hook(self) -> Iterable[RENDER_HOOK] | None:
        """
        当前的渲染钩子
        """
        return self._send_core.render_hook
    
    @property
    def buffer(self) -> asyncio.Queue[SendingBufferUnit]:
        """
        当前消息的缓冲区
        """
        return self._send_core.buffer

    @property
    def has_matcher(self) -> bool:
        """
        当前 SendCore 中是否包含 Matcher
        """
        return self._send_core.has_matcher

    def start_propagation(self) -> None:
        """
        开始消息传播
        """
        self._send_core.start_propagation()

    def stop_propagation(self) -> None:
        """
        停止消息传播
        """
        self._send_core.stop_propagation()
    
    async def get_hello_content(self) -> str:
        """
        获取每日问候语
        """
        user_configs = await self.persona_info.get_user_configs()
        if user_configs.hello_content is None:
            hello_content_configs = storage_configs.hello_content
        else:
            hello_content_configs = user_configs.hello_content
        
        now = datetime.now()
        buffer: list[str] = [
            hello_content_configs.content
        ]

        suffixs = hello_content_configs.suffixs
        for suffix in suffixs:
            if croniter.match(suffix.cron, now):
                buffer.append(suffix.content)
            
        return "".join(buffer)
    
    @overload
    async def send_debug_mode(
            self,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False,
        ) -> NoReturn: ...

    @overload
    async def send_debug_mode(
            self,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True,
        ) -> None: ...
    
    async def send_debug_mode(
            self,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False,
        ) -> NoReturn | None:
        """
        用于调试模式的信息打印

        :param reply: 是否携带引用
        :param break_code: 返回码
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send Debug Message"
        )
        await self.send_text(
            f"[{self._component}|{self.persona_info.namespace}|{self.persona_info.nickname}]: {self.persona_info.message}",
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler,
        )
    
    @overload
    async def send_response_check_code(
            self,
            response: Response[T_RESPONSE],
            message: str | None = None,
            reply: bool = True,
            break_code: int | None = None,
            continue_handler: Literal[False] = False,
        ) -> NoReturn: ...

    @overload
    async def send_response_check_code(
            self,
            response: Response[T_RESPONSE],
            message: str | None = None,
            reply: bool = True,
            break_code: int | None = None,
            continue_handler: Literal[True] = True,
        ) -> None: ...
    
    async def send_response_check_code(
            self,
            response: Response[T_RESPONSE],
            message: str | None = None,
            reply: bool = True,
            break_code: int | None = None,
            continue_handler: bool = False,
        ) -> NoReturn | None:
        """
        发送响应结果并检查状态码

        :param response: 响应体
        :param message: 消息内容，不提供时使用响应体的文本内容
        :param reply: 是否携带引用
        :param break_code: 返回码
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send Response Check Code"
        )
        logger.info(
            "Response Code Is {code}",
            code = response.code
        )
        if response:
            if break_code is None:
                break_code = 0
            await self.send_response(
                response = response,
                message = message,
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler,
            )
        else:
            if break_code is None:
                break_code = 1
            await self.send_error_response(
                response = response,
                message = message,
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler,
            )
    
    @overload
    async def send_error_response(
            self,
            response: Response[T_RESPONSE],
            message: str | None = None,
            reply: bool = True,
            break_code: int = 1,
            continue_handler: Literal[False] = False,
        ) -> NoReturn: ...

    @overload
    async def send_error_response(
            self,
            response: Response[T_RESPONSE],
            message: str | None = None,
            reply: bool = True,
            break_code: int = 1,
            continue_handler: Literal[True] = True,
        ) -> None: ...
    
    async def send_error_response(
            self,
            response: Response[T_RESPONSE],
            message: str | None = None,
            reply: bool = True,
            break_code: int = 1,
            continue_handler: bool = False,
        ) -> NoReturn | None:
            """
            发送响应对象中的报错信息

            :param response: 响应对象
            :param message: 自定义消息文本或解析处理函数
            :param reply: 是否携带引用
            :param break_code: 返回码
            :param continue_handler: 是否继续运行当前处理流程
            """
            logger.info(
                "Send Error Response"
            )
            await self.send_error_render(
                response if message is None else message,
                get_error_response = True,
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
            
    @overload
    async def send_response(
            self,
            response: Response[T_RESPONSE],
            message: Callable[[Response[T_RESPONSE]], str] | str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False,
        ) -> NoReturn: ...

    @overload
    async def send_response(
            self,
            response: Response[T_RESPONSE],
            message: Callable[[Response[T_RESPONSE]], str] | str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True,
        ) -> None: ...
    
    async def send_response(
            self,
            response: Response[T_RESPONSE],
            message: Callable[[Response[T_RESPONSE]], str] | str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False,
        ) -> NoReturn | None:
        """
        发送响应对象中的内容，主要用于HTTP错误提示

        :param response: 响应对象
        :param message: 自定义消息文本或解析处理函数
        :param reply: 是否携带引用
        :param break_code: 返回码
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send Response"
        )

        if callable(message):
            message = message(response)
        elif isinstance(message, str):
            message = message
        else:
            message = response.text
        
        await self.send_http_status(
            http_status = response.code,
            message = message,
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler,
        )
    
    @overload
    async def send_http_status(
            self,
            http_status: int,
            message: str | None = None,
            reply: bool = True,
            break_code: int | None = None,
            continue_handler: Literal[False] = False,
        ) -> NoReturn: ...

    @overload
    async def send_http_status(
            self,
            http_status: int,
            message: str | None = None,
            reply: bool = True,
            break_code: int | None = None,
            continue_handler: Literal[True] = True,
        ) -> None: ...
    
    async def send_http_status(
            self,
            http_status: int,
            message: str | None = None,
            reply: bool = True,
            break_code: int | None = None,
            continue_handler: bool = False,
        ) -> NoReturn | None:
        """
        发送 HTTP 状态码，用于提示 HTTP 错误

        :param http_status: HTTP 状态码
        :param message: 消息文本
        :param reply: 是否携带引用
        :param break_code: 返回码
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send HTTP Status"
        )

        if break_code is None:
            if http_status:
                break_code = 0
            else:
                break_code = 1

        await self.send_prompt(
            (
                f"{message}\n"
                f"HTTP Code: {http_status}({HTTPCode(code=http_status)})"
            ),
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )
    
    @overload
    async def send_multiple_responses(
            self,
            *responses: Response[T_RESPONSE] | tuple[Response[T_RESPONSE], str],
            reply: bool = True,
            break_code: int | None = None,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...
    
    @overload
    async def send_multiple_responses(
            self,
            *responses: Response[T_RESPONSE] | tuple[Response[T_RESPONSE], str],
            reply: bool = True,
            break_code: int | None = None,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def send_multiple_responses(
            self,
            *responses: Response[T_RESPONSE] | tuple[Response[T_RESPONSE], str],
            reply: bool = True,
            break_code: int | None = None,
            continue_handler: bool = False,
        ) -> NoReturn | None:
        """
        发送多个响应对象中的内容

        :param responses: 响应对象
        :param reply: 是否携带引用
        :param break_code: 返回码
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send Multiple Responses"
        )
        text_buffer: list[str] = []
        failed: int = 0
        for index, response in enumerate(responses, start=1):
            if isinstance(response, tuple):
                text_buffer.append(f"[{response[1]}] HTTP Code: {response[0].code}({HTTPCode(response[0].code)})")
                if not response[0]:
                    failed += 1
            elif isinstance(response, Response):
                text_buffer.append(f"[{index}] HTTP Code: {response.code}({HTTPCode(response.code)})")
                if not response:
                    failed += 1
            else:
                raise TypeError(f"Unsupported type: {type(response)}")
        
        if failed == 0:
            if break_code is None:
                break_code = 0
            text_buffer.append("All requests are successful.")
        else:
            if break_code is None:
                break_code = 1
            text_buffer.append(f"{failed} requests failed.")
        
        await self.send_prompt(
            "\n".join(text_buffer),
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )
    
    @overload
    async def send_hello(
            self,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False,
        ) -> NoReturn: ...
    
    @overload
    async def send_hello(
            self,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True,
        ) -> None: ...
    
    async def send_hello(
            self,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False,
        ) -> NoReturn | None:
        """
        发送欢迎信息

        :param reply: 是否携带引用
        :param break_code: 返回码
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send Hello Message"
        )
        hello_content = await self.get_hello_content()
        await self.send_text(
            hello_content,
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )
    
    @property
    def prompt_prefix(self) -> str:
        """
        提示前缀
        """
        return (
            f"== {self._component} ==\n"
            f"> [{self.persona_info.namespace}|{self.persona_info.task_id}]\n"
        )
    
    @overload
    async def send_prompt(
            self,
            prompt: Message | str,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False,
        ) -> NoReturn: ...

    @overload
    async def send_prompt(
            self,
            prompt: Message | str,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True,
        ) -> None: ...
    
    async def send_prompt(
            self,
            prompt: Message | str,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送提示信息

        :param prompt: 提示信息
        :param reply: 是否携带引用
        :param break_code: 返回码
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send Prompt"
        )
        if isinstance(prompt, Message):
            await self._send(
                Message(
                    MessageSegment.text(
                        self.prompt_prefix
                    ),
                ).extend(prompt),
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
        elif isinstance(prompt, str):
            await self._send(
                self.prompt_prefix + prompt,
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
        else:
            raise TypeError("prompt must be str or Message")
    
    @overload
    async def send_error(
            self,
            error: str | BaseException,
            reply: bool = True,
            break_code: int = 1,
            continue_handler: Literal[False] = False,
        ) -> NoReturn: ...

    @overload
    async def send_error(
            self,
            error: str | BaseException,
            reply: bool = True,
            break_code: int = 1,
            continue_handler: Literal[True] = True,
        ) -> None: ...
    
    async def send_error(
            self,
            error: str | BaseException,
            reply: bool = True,
            break_code: int = 1,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送错误信息

        :param error: 错误信息
        :param reply: 是否携带引用
        :param break_code: 返回码
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send Error"
        )
        if isinstance(error, BaseException):
            await self.send_prompt(
                (
                    f"{error.__class__.__name__}: {error}"
                ),
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
        else:
            await self.send_prompt(
                (
                    f"Error: {error}"
                ),
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
    
    @overload
    async def send_warning(
            self,
            warning: str,
            reply: bool = True,
            break_code: int = 2,
            continue_handler: Literal[True] = True
        ) -> None: ...

    @overload
    async def send_warning(
            self,
            warning: str,
            reply: bool = True,
            break_code: int = 2,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...
    
    async def send_warning(
            self,
            warning: str,
            reply: bool = True,
            break_code: int = 2,
            continue_handler: bool = True
        ) -> NoReturn | None:
        """
        发送警告信息

        :param warning: 警告信息
        :param reply: 是否携带引用
        :param break_code: 返回码
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send Warning"
        )
        await self.send_prompt(
            (
                f"Warning: {warning}"
            ),
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )
    
    @overload
    async def send_text(
            self,
            text: str,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...
    
    @overload
    async def send_text(
            self,
            text: str,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def send_text(
            self,
            text: str,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送纯文本

        :param text: 文本内容
        :param reply: 是否携带引用
        :param break_code: 返回码
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send Text"
        )
        await self._send(
            Message(
                MessageSegment.text(
                    text
                )
            ),
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )
    
    @overload
    async def send_cq_text(
            self,
            text: str,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...
    
    @overload
    async def send_cq_text(
            self,
            text: str,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def send_cq_text(
            self,
            text: str,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送纯文本

        :param text: CQ 码文本内容
        :param reply: 是否携带引用
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send CQ Text"
        )
        await self._send(
            Message(
                text
            ),
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )
    
    @overload
    async def send_mixed_render(
            self,
            text_to_render: str | Message,
            prefix_text: str | None = None,
            suffix_text: str | None = None,
            prompt_mode: bool = True,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...
    
    @overload
    async def send_mixed_render(
            self,
            text_to_render: str | Message,
            prefix_text: str | None = None,
            suffix_text: str | None = None,
            prompt_mode: bool = True,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def send_mixed_render(
            self,
            text_to_render: str | Message,
            prefix_text: str | None = None,
            suffix_text: str | None = None,
            prompt_mode: bool = True,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送混合渲染文本

        :param text_to_render: 需要渲染的文本内容
        :param prefix_text: 前缀文本内容
        :param suffix_text: 后缀文本内容
        :param prompt_mode: 是否为提示模式
        :param title: 标题
        :param document_bottom_comment: 文档底部注释
        :param style: 样式
        :param html_template: HTML模板
        :param reply: 是否携带引用
        :param break_code: 返回码
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send Mixed Render"
        )
        image = await self.render_text_to_msg_segment(
            text_to_render,
            title = title,
            document_bottom_comment = document_bottom_comment,
            style = style,
            html_template = html_template
        )
        message = Message()

        if prefix_text:
            message.append(prefix_text)

        message.append(image)

        if suffix_text:
            message.append(suffix_text)
        
        if prompt_mode:
            await self.send_prompt(
                message,
                reply=reply,
                continue_handler = continue_handler
            )
        else:
            await self._send(
                message,
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
    
    @overload
    async def send_multiple_render(
            self,
            messages: Iterable[str | Message],
            title: str | None = None,
            document_bottom_comment: str = "",
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...

    @overload
    async def send_multiple_render(
            self,
            messages: Iterable[str | Message],
            title: str | None = None,
            document_bottom_comment: str = "",
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def send_multiple_render(
            self,
            messages: Iterable[str | Message],
            title: str | None = None,
            document_bottom_comment: str = "",
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送多个渲染文本

        :param messages: 待发送的消息
        :param title: 文档标题
        :param document_bottom_comment: 文档底部注释
        :param style: 文档样式
        :param html_template: HTML模板
        :param reply: 是否回复
        :param break_code: 返回码
        :param continue_handler: 是否继续
        """
        logger.info(
            "Send Multiple Render"
        )
        tasks: list[asyncio.Task[MessageSegment]] = []
        for msg in messages:
            tasks.append(
                asyncio.create_task(
                    self.render_text_to_msg_segment(
                        msg,
                        title = title,
                        document_bottom_comment = document_bottom_comment,
                        style = style,
                        html_template = html_template
                    )
                )
            )
        
        results = await asyncio.gather(*tasks)
        message = Message(results)
        
        await self._send(
            message,
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )
    
    @overload
    async def send_render_prompt(
            self,
            text: str | Message,
            title: str | None = None,
            document_bottom_comment: str = "",
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...
    
    @overload
    async def send_render_prompt(
            self,
            text: str | Message,
            title: str | None = None,
            document_bottom_comment: str = "",
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def send_render_prompt(
            self,
            text: str | Message,
            title: str | None = None,
            document_bottom_comment: str = "",
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送提示消息（渲染为图片）

        :param text: 提示消息
        :param title: 标题
        :param document_bottom_comment: 文档底部注释
        :param style: 样式
        :param html_template: HTML模板
        :param reply: 是否回复
        :param break_code: 返回码
        :param continue_handler: 是否继续处理
        """
        logger.info(
            "Send Render Prompt"
        )
        image = await self.render_text_to_msg_segment(
            text,
            title = title,
            document_bottom_comment = document_bottom_comment,
            style = style,
            html_template = html_template
        )
        await self._send(
            Message(
                [
                    MessageSegment.text(self.prompt_prefix),
                    image
                ]
            ),
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )
    
    @overload
    async def send_render(
            self,
            text: str | Message,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    @overload
    async def send_render(
            self,
            text: str | Message,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...
    
    async def send_render(
            self,
            text: str | Message,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送渲染后的文本

        :param text: 渲染文本内容
        :param title: 文档标题
        :param document_bottom_comment: 文档底部注释
        :param style: 样式
        :param html_template: HTML模板
        :param reply: 是否携带引用
        :param break_code: 返回码
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send Render"
        )
        image = await self.render_text_to_msg_segment(
            text,
            title = title,
            style = style,
            html_template = html_template,
            document_bottom_comment = document_bottom_comment
        )
        await self._send(
            Message(image),
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )
    
    @overload
    async def send_tts(
            self,
            text: str,
            send_error_message: bool = True,
            reply: bool = False,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...

    @overload
    async def send_tts(
            self,
            text: str,
            send_error_message: bool = True,
            reply: bool = False,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def send_tts(
            self,
            text: str,
            send_error_message: bool = True,
            reply: bool = False,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送tts

        :param text: 文本
        :param send_error_message: 是否发送错误信息
        :param reply: 是否回复
        :param continue_handler: 是否继续处理流程
        """
        logger.info(
            "Send TTS"
        )
        response = await self._send_core.chat_tts_api.text_to_speech(text)
        if response:
            data = response.get_data()
            if data is not None:
                await self._send(
                    message = MessageSegment.record(data.audio_files[0].url),
                    reply = reply,
                    break_code = break_code,
                    continue_handler = continue_handler
                )
        elif send_error_message:
            await self.send_response(response, message = "TTS Error.")
        else:
            logger.error(f"Send TTS Error: {response.code} {response.text}")

    @overload
    async def send_error_render(
            self,
            *errors: str | Message | Exception | Response,
            threshold: float | None = None,
            get_error_response: bool = False,
            document_bottom_comment: str | None = None,
            reply: bool = True,
            break_code: int = 1,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...

    @overload
    async def send_error_render(
            self,
            *errors: str | Message | Exception | Response,
            threshold: float | None = None,
            get_error_response: bool = False,
            document_bottom_comment: str | None = None,
            reply: bool = True,
            break_code: int = 1,
            continue_handler: Literal[True] = True
        ) -> None: ...

    async def send_error_render(
            self,
            *errors: str | Message | Exception | Response,
            threshold: float | None = None,
            get_error_response: bool = False,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 1,
            continue_handler: bool = False
        ) -> None | NoReturn:
        """
        发送错误渲染

        :param errors: 错误信息
        :param threshold: 长度阈值
        :param get_error_response: 是否获取错误响应
        :param title: 文档标题
        :param document_bottom_comment: 文档底部注释
        :param style: 文档样式
        :param html_template: HTML模板
        :param reply: 是否回复
        :param break_code: 返回码
        :param continue_handler: 是否继续处理流程
        """
        logger.info(
            "Send Error Render"
        )
        texts: list[str] = []
        for error in errors:
            if isinstance(error, str):
                texts.append(error)
            elif isinstance(error, Message):
                texts.append(error.extract_plain_text())
            elif isinstance(error, Exception):
                texts.append(f"Source Exception: {error.__class__.__name__}\nException Message: {str(error)}")
            elif isinstance(error, Response):
                if get_error_response:
                    error_response = error.get_error()
                    if error_response is not None:
                        message = f"Error Message: {error_response.error_message}\nSource Exception: {error_response.source_exception}\nException Message: {error_response.exception_message}"
                    elif error.text:
                        message = error.text
                    else:
                        message = f"[Error Info Is Invalid]"
                    texts.append(message)
                else:
                    texts.append(f"HTTP Code: {error.code}({HTTPCode(error.code).message})\nException Message: {error.text}")

        text = "\n".join(texts)
        length_score = self.text_length_score(text)
        logger.info(
            "Text Length Score: {length_score}",
            length_score = length_score
        )
    
        message = Message()

        if threshold is None:
            threshold = self.text_length_score_threshold

        if length_score >= threshold:
            try:
                image = await self.render_text_to_msg_segment(
                    text,
                    document_bottom_comment = document_bottom_comment or storage_configs.render_error_message.document_bottom_comment,
                    style = style or storage_configs.render_error_message.style,
                    html_template = html_template or storage_configs.render_error_message.html_template,
                    title = title or storage_configs.render_error_message.title
                )
                message.append(image)
            except TextRenderException as e:
                logger.error(
                    "Render Error Message Failed: {exc_info}",
                    exc_info = e
                )
                message.append(MessageSegment.text(text))
        else:
            message.append(MessageSegment.text(text))

        await self.send_prompt(
            message,
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )
    
    @overload
    async def send_check_length(
            self,
            message: Message | str,
            code_block: bool = False,
            threshold: float | None = None,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...
    
    @overload
    async def send_check_length(
            self,
            message: Message | str,
            code_block: bool = False,
            threshold: float | None = None,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def send_check_length(
            self,
            message: Message | str,
            code_block: bool = False,
            threshold: float | None = None,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送长度检测后的文本

        :param message: 消息
        :param code_block: 当渲染为图片时使用代码块输出
        :param threshold: 长度阈值
        :param title: 文档标题
        :param document_bottom_comment: 文档底部注释
        :param style: 文档样式
        :param html_template: HTML模板
        :param reply: 是否回复
        :param break_code: 返回码
        :param continue_handler: 是否继续处理流程
        """
        logger.info(
            "Send Check Length"
        )
        if isinstance(message, Message):
            text = message.extract_plain_text()
        elif isinstance(message, str):
            text = message
        else:
            raise TypeError(f"message must be Message or str, but got {type(message)}")
        
        if threshold is None:
            threshold = self.text_length_score_threshold
        
        length_score = self.text_length_score(text)
        if length_score >= threshold:
            await self.send_render(
                f"```\n{text}\n```" if code_block else text,
                title = title,
                style = style,
                html_template = html_template,
                document_bottom_comment = document_bottom_comment,
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
        else:
            await self.send_text(
                text,
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
    
    @overload
    async def send_check_length_prompt(
            self,
            prompt: Message | str,
            code_block: bool = False,
            threshold: float | None = None,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...
    
    @overload
    async def send_check_length_prompt(
            self,
            prompt: Message | str,
            code_block: bool = False,
            threshold: float | None = None,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def send_check_length_prompt(
            self,
            prompt: Message | str,
            code_block: bool = False,
            threshold: float | None = None,
            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送提示消息并检查长度

        :param prompt: 提示消息
        :param code_block: 当渲染为图片时使用代码块输出
        :param threshold: 长度阈值
        :param title: 文档标题
        :param document_bottom_comment: 文档底部注释
        :param style: 样式
        :param html_template: HTML模板
        :param reply: 是否回复
        :param break_code: 返回码
        :param continue_handler: 是否继续处理
        """
        logger.info(
            "Send Check Length Prompt"
        )
        if isinstance(prompt, Message):
            text = prompt.extract_plain_text()
        elif isinstance(prompt, str):
            text = prompt
        else:
            raise TypeError(f"message must be Message or str, but got {type(prompt)}")

        if threshold is None:
            threshold = self.text_length_score_threshold
    
        length_score = self.text_length_score(text)
        if length_score >= threshold:
            await self.send_mixed_render(
                f"```\n{text}\n```" if code_block else text,
                title = title,
                document_bottom_comment = document_bottom_comment,
                style = style,
                html_template = html_template,
                reply = reply,
                prompt_mode = True,
                break_code = break_code,
                continue_handler = continue_handler
            )
        else:
            await self.send_prompt(
                text,
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
    
    @staticmethod
    async def empty_message() -> MessageSegment:
        """
        在发送聊天响应时，消息为空的提示

        :return: 空消息
        """
        return MessageSegment.text("[Message is empty.]")
    
    @staticmethod
    async def _get_text_message(content: str) -> MessageSegment:
        """
        获取文本消息

        :param content: 文本内容
        :return: 文本消息
        """
        return MessageSegment.text(content)

    async def format_chat_context(
            self,
            context: list[ContentUnit],
            output_modes: ChatOutput | None = None,
            text_length_score_threshold: float | None = None,
            base_message: Message | None = None,
            non_text_length_limit: int | None = 10,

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
            quality: int | None = None,
            namespace: Namespace | None = None,
            reasoning_content_handler: Callable[[str], str] | None = None,
            content_handler: Callable[[str], str] | None = None
        ) -> Message:
        """
        格式化聊天上下文

        :param context: 上下文内容
        :param output_modes: 输出模式
        :param text_length_score_threshold: 文本长度评分阈值
        :param base_message: 基础消息
        :param non_text_length_limit: 非文本长度限制
        :param style: 样式
        :param image_expiry_time: 图片过期时间
        :param html_template: HTML模板
        :param title: 标题
        :param document_bottom_comment: 文档底部注释
        :param width: 宽度
        :param height: 高度
        :param direct_output: 是否直接输出
        :param no_pre_labels: 是否不预标签
        :param no_escape: 是否不转义
        :param quality: 质量
        :param namespace: 命名空间
        :param reasoning_content_handler: 推理内容过滤器
        :param content_handler: 正文内容过滤器
        """
        reasoning_content_om = storage_configs.chat_output.reasoning_content
        tool_content_om = storage_configs.chat_output.tool_content
        content_om = storage_configs.chat_output.content
        if output_modes is not None:
            if output_modes.reasoning_content is not None:
                reasoning_content_om = output_modes.reasoning_content
            if output_modes.tool_content is not None:
                tool_content_om = output_modes.tool_content
            if output_modes.content is not None:
                content_om = output_modes.content
        
        return await format_chat_context(
            send_core = self._send_core,
            context = context,
            reasoning_content_om = reasoning_content_om,
            tool_content_om = tool_content_om,
            content_om = content_om,
            text_length_score_threshold = text_length_score_threshold if text_length_score_threshold is not None else self.text_length_score_threshold,
            base_message = base_message,
            non_text_length_limit = non_text_length_limit,
            tool_text_limit = storage_configs.max_tool_response_length,

            reasoning_content_handler = reasoning_content_handler,
            content_handler = content_handler,

            style = style,
            image_expiry_time = image_expiry_time,
            html_template = html_template,
            title = title,
            document_bottom_comment = document_bottom_comment,
            width = width,
            height = height,
            direct_output = direct_output,
            no_pre_labels = no_pre_labels,
            no_escape = no_escape,
            quality = quality,
            namespace = namespace
        )
    
    @overload
    async def send_chat_response(
            self,
            context: list[ContentUnit],

            output_modes: ChatOutput | None = None,
            text_length_score_threshold: float | None = None,
            base_message: Message | None = None,
            non_text_length_limit: int | None = 10,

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
            quality: int | None = None,
            namespace: Namespace | None = None,
            reasoning_content_handler: Callable[[str], str] | None = None,
            content_handler: Callable[[str], str] | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...
    
    @overload
    async def send_chat_response(
            self,
            context: list[ContentUnit],

            output_modes: ChatOutput | None = None,
            text_length_score_threshold: float | None = None,
            base_message: Message | None = None,
            non_text_length_limit: int | None = 10,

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
            quality: int | None = None,
            namespace: Namespace | None = None,
            reasoning_content_handler: Callable[[str], str] | None = None,
            content_handler: Callable[[str], str] | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def send_chat_response(
            self,
            context: list[ContentUnit],

            output_modes: ChatOutput | None = None,
            text_length_score_threshold: float | None = None,
            base_message: Message | None = None,
            non_text_length_limit: int | None = 10,
            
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
            quality: int | None = None,
            namespace: Namespace | None = None,
            reasoning_content_handler: Callable[[str], str] | None = None,
            content_handler: Callable[[str], str] | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送聊天响应

        :param context: 上下文内容
        :param output_modes: 输出模式
        :param text_length_score_threshold: 文本长度评分阈值
        :param base_message: 基础消息
        :param non_text_length_limit: 非文本长度限制
        :param style: 样式
        :param image_expiry_time: 图片过期时间
        :param html_template: HTML模板
        :param title: 标题
        :param document_bottom_comment: 文档底部注释
        :param width: 宽度
        :param height: 高度
        :param direct_output: 是否直接输出
        :param no_pre_labels: 是否不预标签
        :param no_escape: 是否不转义
        :param quality: 质量
        :param namespace: 命名空间
        :param reasoning_content_handler: 推理内容过滤器
        :param content_handler: 正文内容过滤器
        :param html_template: HTML模板
        :param reply: 是否回复
        :param break_code: 返回码
        :param continue_handler: 是否继续处理
        """
        logger.info(
            "Send Chat Response"
        )
        message = await self.format_chat_context(
            context,
            output_modes = output_modes,
            text_length_score_threshold = text_length_score_threshold,
            base_message = base_message,
            non_text_length_limit = non_text_length_limit,

            style = style,
            image_expiry_time = image_expiry_time,
            html_template = html_template,
            title = title,
            document_bottom_comment = document_bottom_comment,
            width = width,
            height = height,
            direct_output = direct_output,
            no_pre_labels = no_pre_labels,
            no_escape = no_escape,
            quality = quality,
            namespace = namespace,
            reasoning_content_handler = reasoning_content_handler,
            content_handler = content_handler
        )

        await self._send(
            message,
            reply=reply,
            break_code=break_code,
            continue_handler = continue_handler
        )
    
    @overload
    async def send_images(
            self,
            *images: str | bytes | BytesIO | Path,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...
    
    @overload
    async def send_images(
            self,
            *images: str | bytes | BytesIO | Path,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def send_images(
            self,
            *images: str | bytes | BytesIO | Path,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送图片

        :param images: 图片
        :param reply: 是否回复
        :param break_code: 返回码
        :param continue_handler: 是否继续处理
        """
        logger.info(
            "Send Images"
        )
        message = Message()
        for image in images:
            message.append(
                MessageSegment.image(image)
            )

        await self._send(
            message,
            reply=reply,
            break_code=break_code,
            continue_handler = continue_handler
        )
    
    @overload
    async def send_any(
            self,
            message: str | Message | MessageSegment,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...

    @overload
    async def send_any(
            self,
            message: str | Message | MessageSegment,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def send_any(
            self,
            message: str | Message | MessageSegment,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送任意消息

        :param message: 消息对象
        :param reply: 是否携带引用
        :param break_code: 返回值
        :param continue_handler: 是否继续运行当前处理流程
        """
        logger.info(
            "Send Any"
        )
        await self._send(
            message,
            reply=reply,
            break_code=break_code,
            continue_handler = continue_handler
        )

    def handler_finished(self) -> NoReturn:
        """
        关闭整个处理流程树

        :raise: FinishedException
        """
        logger.info(
            "Handler finished"
        )
        self._send_core.handler_finished()

    def block_propagation(self) -> NoReturn:
        """
        阻止事件向低优先级节点传播

        :raise: StopPropagation
        """
        logger.info(
            "Stop propagation"
        )
        self._send_core.block_propagation()

    def break_handler(self, code: int = 0) -> NoReturn:
        """
        跳出当前处理函数

        :raise: BreakHandler
        """
        logger.info(
            "Break handler"
        )
        self._send_core.break_handler(code)
    
    async def render_text_to_msg_segment(
        self,
        message: str | Message,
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
    ) -> MessageSegment:
        """
        渲染文本
        :param message: 渲染内容
        :param style: 渲染样式
        :param image_expiry_time: 图片过期时间
        :param html_template: HTML 模板
        :param title: 文档标题
        :param document_bottom_comment: 文档底部注释
        :param width: 图片宽度
        :param height: 图片高度
        :param direct_output: 是否直接输出
        :param no_pre_labels: 是否不添加标签
        :param no_escape: 是否不转义
        :param quality: 图片质量
        :return: 渲染图片的 MessageSegment
        """
        logger.info(
            "Render Text to Msg Segment"
        )

        texts: list[str] = []
        if isinstance(message, str):
            texts.append(message)
        elif isinstance(message, Message):
            for segment in message:
                if segment.type == "text":
                    texts.append(
                        segment.data["text"]
                    )
                elif segment.type == "image":
                    texts.append(
                        f"![{segment.data['file']}]({segment.data['url']})"
                    )
        else:
            raise TypeError("message must be str or Message")
        
        return MessageSegment.image(
            await self.render_text(
                text = "".join(texts),
                style = style,
                image_expiry_time = image_expiry_time,
                html_template = html_template,
                title = title,
                document_bottom_comment = document_bottom_comment,
                width = width,
                height = height,
                direct_output = direct_output,
                no_pre_labels = no_pre_labels,
                no_escape = no_escape,
                quality = quality
            )
        )

    async def render_text(
        self,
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
    ) -> str:
        """
        渲染文本

        :param text: 渲染文本内容
        :param style: 渲染样式
        :param image_expiry_time: 图片过期时间
        :param html_template: HTML 模板
        :param title: 文档标题
        :param document_bottom_comment: 文档底部注释
        :param width: 图片宽度
        :param height: 图片高度
        :param direct_output: 是否直接输出
        :param no_pre_labels: 是否不添加标签
        :param no_escape: 是否不转义
        :param quality: 图片质量
        :return: 渲染图片的 URL
        """
        logger.info(
            "Render Text:\n{text}",
            text = text,
        )
        return await self._send_core.render_text(
            text = text,
            style = style,
            image_expiry_time = image_expiry_time,
            html_template = html_template,
            title = title,
            document_bottom_comment = document_bottom_comment,
            width = width,
            height = height,
            direct_output = direct_output,
            no_pre_labels = no_pre_labels,
            no_escape = no_escape,
            quality = quality,
        )
    
    @overload
    async def _send(
            self,
            message: str | Message | MessageSegment,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[False] = False
        ) -> NoReturn: ...
    
    @overload
    async def _send(
            self,
            message: str | Message | MessageSegment,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: Literal[True] = True
        ) -> None: ...
    
    async def _send(
            self,
            message: str | Message | MessageSegment,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> NoReturn | None:
        """
        发送消息
        :param message: 消息内容
        :param reply: 是否回复
        :param break_code: 错误码
        :param continue_handler: 是否继续处理
        :return: None
        """
        return await self._send_core.send(
            message = message,
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )
    
    @staticmethod
    def text_length_score(text: str) -> float:
        """
        计算文本长度得分

        :param text: 文本
        :return: 文本长度得分
        """
        return text_length_score(
            text = text
        )
    
    @property
    def text_length_score_threshold(self) -> float:
        """
        文本长度得分阈值

        :return: 文本长度得分阈值
        """
        if self._send_core.target is None:
            target = self.persona_info.scene
        else:
            target = self._send_core.target
        
        if target.is_group:
            threshold = storage_configs.text_length_score_configs.threshold.group
        else:
            threshold = storage_configs.text_length_score_configs.threshold.private

        return threshold
    
    async def send_file(
            self,
            url: str,
            file_name: str,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> None:
        """
        发送文件

        :param url: 文件URL
        :param file_name: 文件名
        """
        return await self._send_core.send_file(
            url = url,
            file_name = file_name,
            break_code = break_code,
            continue_handler = continue_handler
        )
    
    async def send_poke(
            self,
            namespace: Namespace,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> None:
        """
        发送戳一戳
        """
        return await self._send_core.send_poke(
            namespace = namespace,
            break_code = break_code,
            continue_handler = continue_handler
        )

    async def send_zone(
            self,
            content: str,
            images: list[str] | None = None,
            ugc_right: ZoneUGCRight | None = None,
            target_uins: list[int] | None = None,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> str | None:
        """
        发送 QQ 空间说说

        :param content: 说说内容
        :param images: 图片链接列表
        :param ugc_right: 权限
        :param target_uins: 目标用户列表
        """
        return await self._send_core.send_zone(
            content = content,
            images = images,
            ugc_right = ugc_right,
            target_uins = target_uins,
            break_code = break_code,
            continue_handler = continue_handler
        )