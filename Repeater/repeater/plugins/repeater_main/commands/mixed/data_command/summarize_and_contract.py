from ....clients import (
    ChatClient,
    ContextClient
)
from ....command_register import CommandCaller
from ....assist import PersonaInfo, SendMsg
from ..._bases import BaseChat
from ....cmd_info import CmdTypes
from ._default_sac_prompt import DEFAULT_SAC_PROMPT, DEFAULT_SAC_FINISHED_PROMPT

@CommandCaller.register
class SummarizeAndContract(BaseChat):
    cmd = "summarizeAndContract"
    aliases = {
        "sac",
        "SAC",
        "summarize_and_contract",
        "Summarize_And_Contract",
        "SummarizeAndContract",
        "SUMARAIZE_AND_CONTRACT"
    }
    cmd_type = CmdTypes.MIXED
    description = f"""
        Summarizes the user's contextual content
        And save only summary information

        Usage:
        ```
        /{cmd} new_branch_id
        ```
    """
    async def get_client(self, persona_info: PersonaInfo) -> tuple[ChatClient, ContextClient]:
        user_configs = await persona_info.get_user_configs()
        chat_client = ChatClient(persona_info, user_configs)
        config_client = ContextClient(persona_info, user_configs)
        return chat_client, config_client

    async def handler(self, persona_info: PersonaInfo, send_msg: SendMsg):
        chat_client, context_client = await self.get_client(persona_info)
        new_branch_id = persona_info.message_stripped_str

        clone_context_response = await context_client.clone(
            dst_branch_id = new_branch_id
        )
        if not clone_context_response:
            await send_msg.send_error("Failed to clone context")
            return

        change_context_response = await context_client.change_branch(
            new_branch_id = new_branch_id
        )
        if not change_context_response:
            await send_msg.send_error("Failed to change context")
            return

        context_response = await context_client.get_context()
        if not context_response:
            await send_msg.send_error("Failed to get context request")
            return
        context = context_response.get_data()
        if context is None:
            await send_msg.send_error("Failed to get context")
            return

        s80_content = context[:int(len(context) * 0.8)]
        e20_content = context[len(context) - len(s80_content):]

        set_context_response = await context_client.set_context(
            contents = s80_content
        )
        if not set_context_response:
            await send_msg.send_error("Failed to set summarize context")
            return

        response = await chat_client.send_message(
            message = DEFAULT_SAC_PROMPT,
            raw_message = True
        )
        chat_send_msg = self.make_send_msg(send_msg, response)
        content = chat_send_msg.content
        if content is None:
            await send_msg.send_error("Contract content is not found")
            return

        delete_context_response = await context_client.delete()
        if not delete_context_response:
            await send_msg.send_error("Failed to delete summarize context")
            return

        second_chat_response = await chat_client.send_message(
            message = DEFAULT_SAC_FINISHED_PROMPT.format(summary = content),
            raw_message = True
        )
        if not second_chat_response:
            await send_msg.send_error("Failed to send second chat")
            return

        context_response = await context_client.get_context()
        if not context_response:
            await send_msg.send_error("Failed to get context")
            return
        context = context_response.get_data()
        if context is None:
            await send_msg.send_error("Failed to get context")
            return

        context.extend(e20_content)
        set_context_response = await context_client.set_context(
            contents = context
        )
        if not set_context_response:
            await send_msg.send_error("Failed to set context")

        await send_msg.send_prompt("Summarized and contracted")