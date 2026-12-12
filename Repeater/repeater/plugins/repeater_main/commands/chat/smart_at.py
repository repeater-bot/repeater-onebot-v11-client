from ...assist import PersonaInfo, SendMsg, MessageSource, EnterType
from ...command_register import CommandCaller, ListenType
from .._bases import BaseChat, SendMessage
from ...client_configs import storage_configs
from typing import NoReturn

@CommandCaller.register
class SmartAT(BaseChat):
    listen_type = ListenType.Message
    priority = 100
    description = """
        Determines whether the input is null,
        to perform a build task,
        or output the specified text

        Usage:
        ```
        @Bot message
        ```

        Or:
        ```
        @Bot
        ```
    """

    async def _enter_check(self, persona_info: PersonaInfo, send_msg: SendMsg) -> bool:
        if not storage_configs.ignore_enter.allow_check_online:
            return False
        return not (await CommandCaller.exists_status(f"SmartAT_Block_{persona_info.scene_str}") and persona_info.enter_type is EnterType.Message)

    async def enter_check(self, persona_info: PersonaInfo, send_msg: SendMsg) -> bool:
        enter_check = await self._enter_check(persona_info, send_msg)
        if not enter_check and send_msg.has_matcher:
            send_msg.start_propagation()
        return enter_check

    async def parse_message(
        self,
        persona_info: PersonaInfo,
        send_msg: SendMsg,
    ) -> SendMessage:
        if persona_info:
            if await super().enter_check(persona_info, send_msg):
                return await super().parse_message(persona_info, send_msg)
            else:
                send_msg.break_handler()
        else:
            await self.empty_message(persona_info, send_msg)

    async def empty_message(
        self,
        persona_info: PersonaInfo,
        send_msg: SendMsg
    ) -> NoReturn: 
        if persona_info.source == MessageSource.GROUP:
            await send_msg.send_hello()
        send_msg.break_handler()