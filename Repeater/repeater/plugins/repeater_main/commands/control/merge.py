import re
from typing import Any, Type
from nonebot.adapters.onebot.v11 import Message
from ...assist import (
    PersonaInfo,
    SendMsg,
    SendType,
    Variables
)
from ...cmd_info import CmdTypes
from ...command_register import(
    CommandCaller,
    CommandPackage,
    SubCmdBreaked
)
from ._parse_input import parse_input
from ._split_by_indent import split_by_indent
from ._fill_var import fill_var

MESSAGE_REF_PATTERN = re.compile(r"\{\s*message(?:\s*:\s*(\d+))?\s*\}")


def replace_message_refs(text: str, results: list[Message]) -> str:
    """Replace {message:N} (N-th previous output) and the {message} shorthand."""
    def replace(match: re.Match[str]) -> str:
        number = 1 if match.group(1) is None else int(match.group(1))
        if 1 <= number <= len(results):
            return str(results[-number])
        return ""

    return MESSAGE_REF_PATTERN.sub(replace, text)


def merge_messages(results: list[Message]) -> Message:
    """Join all non-empty outputs in order with two newlines."""
    merged = Message()
    for result in results:
        if not result:
            continue
        if merged:
            merged.append("\n\n")
        merged.extend(result)
    return merged


@CommandCaller.register
class Merge(CommandPackage):
    cmd = "merge"
    aliases = {
        "mrg",
        "MRG",
        "Merge",
        "MERGE",
    }
    cmd_type = CmdTypes.CONTROL
    description = f"""
        Run every subcommand and merge all of their output into one message,
        with a blank line (two newlines) between adjacent outputs.

        Unlike cascade, the previous output is never passed to the next subcommand
        implicitly. Reference an earlier subcommand's output explicitly with
        {{message:N}}, counting backwards from the current step: {{message:1}} is
        the previous output, {{message:2}} is the one before that, and so on.
        {{message}} is shorthand for {{message:1}}. A reference that reaches
        further back than the number of executed subcommands expands to empty.

        Usage:
        ```
        /{cmd}
        /cmd1_trigger cmd1_args...
        /cmd2_trigger ...
        /cmd3_trigger {{message:1}}
        ```
    """

    async def handler(self, persona_info: PersonaInfo, send_msg: SendMsg):
        lines = split_by_indent(persona_info.message)
        try:
            command_call: list[tuple[Type[CommandPackage[Any]], Message]] = parse_input(lines)
        except ValueError as e:
            await send_msg.send_error(f"Invalid Input Format: {e}")
        except KeyError as e:
            await send_msg.send_error(f"Unknown Command: {e}")

        tasks: list[tuple[CommandPackage[Any], PersonaInfo]] = []
        for index, (package, args) in enumerate(command_call):
            try:
                package_instance = CommandCaller.get_instance(package)
                copied_persona_info = persona_info.copy(args = args)
                tasks.append((package_instance, copied_persona_info))
            except KeyError:
                await send_msg.send_error(f"[{index}] Handler instance not found")
                send_msg.break_handler()

        results: list[Message] = []
        last_code: int | None = None
        async with CommandCaller.variable_lock:
            user_variables = CommandCaller.variables.setdefault(persona_info.namespace, Variables())
        base_send_hooks = list(send_msg.send_core.send_hook or [])

        for package_instance, info in tasks:
            # No implicit previous result: only explicit {message:N} / {message}
            # references are substituted below.
            if info:
                messages: list[str] = str(info.message).splitlines()
                new_messages: list[str] = []
                for message in messages:
                    if not message.startswith(" "):
                        new_messages.append(
                            replace_message_refs(message, results)
                        )
                    else:
                        new_messages.append(message)

                info = info.copy(
                    args = persona_info.make_message(
                        "\n".join(new_messages)
                    )
                )

            # 用 send_hook 收集子命令的输出：enter_handler 会给每个子命令再 copy 一次
            # send_core（新 buffer），所以不能从 copied_send_msg.buffer 里读。
            captured: list[Message] = []

            async def collect_message(
                type: SendType,
                message: Message,
                reply: bool = True,
                break_code: int = 0,
                continue_handler: bool = False,
            ) -> None:
                captured.append(message)

            copied_send_core = send_msg.send_core.copy(
                persona_info = info,
                send_target = SendType.BUFFER,
                send_hook = [*base_send_hooks, collect_message],
            )
            copied_send_msg = send_msg.copy(
                component = package_instance.component,
                send_core = copied_send_core,
            )

            result = await CommandCaller.horizontal_call(
                package_instance,
                fill_var(info, user_variables),
                copied_send_msg
            )

            if isinstance(result, SubCmdBreaked):
                last_code = result.code
            else:
                last_code = None

            current_result = Message()
            for message in captured:
                if isinstance(message, Message):
                    current_result.extend(message)
                else:
                    current_result.append(message)

            results.append(current_result)

        merged_message = merge_messages(results)
        if merged_message:
            await send_msg.send_any(
                merged_message,
                reply = False,
                break_code = last_code or 0
            )
