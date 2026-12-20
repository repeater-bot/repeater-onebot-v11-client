from ...command_register import(
    CommandCaller,
    CommandPackage
)
from ...cmd_info import CmdTypes
from ...assist import PersonaInfo, SendMsg, SendType

@CommandCaller.register
class ForceSend(CommandPackage):
    cmd = "forceSend"
    aliases = {
        "fs",
        "FS",
        "force_send",
        "ForceSend",
        "Force_Send",
        "FORCESEND",
    }
    cmd_type = CmdTypes.ECHO
    description = f"""
    Send a message immediately with the API send target, overriding the
    inherited send mode (for example BUFFER inside /cascade or /merge).
    If no arguments are given, wait for the next message.

    Usage:
    ```
    /{cmd} [message]
    ```
    """

    # 定义一个主逻辑函数
    async def handler(self, persona_info: PersonaInfo, send_msg: SendMsg):

        # 判断命令输入是否为空
        if not persona_info:
            # 如果为空，则等待用户输入消息

            # 输出一条消息，告诉用户在等待消息输入
            await send_msg.send_prompt("Wait for input message...", continue_handler = True)

            # 等待用户输入一条消息
            new_message = await CommandCaller.wait_message(persona_info.namespace)

            # 将用户输入的消息放进 message 中
            message = new_message.message
        else:
            # 如果不为空，直接从命令参数提取消息
            message =  persona_info.message

        # 复制一份 send_core，把发送模式改为 API（不污染原来的发送设置）
        copied_send_core = send_msg.send_core.copy(send_target = SendType.API)
        copied_send_msg = send_msg.copy(send_core = copied_send_core)

        # 将消息发送出去
        await copied_send_msg.send_any(message, reply = False)