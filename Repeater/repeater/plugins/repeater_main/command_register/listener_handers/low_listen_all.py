import asyncio
import sys
from ..objects.package import CommandPackage
from ..objects.listen_type import ListenType
from ..caller import CommandCaller
from ...cmd_info import CmdTypes
from ...assist import PersonaInfo, SendMsg, SendType

@CommandCaller.register
class LowFrameworkMessageListener(CommandPackage):
    rule = None
    listen_type = ListenType.Message
    cmd_type = CmdTypes.LISTEN_ALL
    priority = sys.maxsize # The lowest priority
    block = False
    description = """
    A Handler within the Repeater framework for listening for low-priority messages.
    """

    async def enter_check(self, persona_info: PersonaInfo, send_msg: SendMsg) -> bool:
        send_msg.send_type = SendType.NULL
        return True

    async def handler(self, persona_info: PersonaInfo, send_msg: SendMsg):
        await CommandCaller.report_message(
            persona_info = persona_info,
            send_msg = send_msg,
            allow_block_propagation = True,
            low_priority = True
        )