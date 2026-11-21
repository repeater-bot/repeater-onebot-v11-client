from ...assist import PersonaInfo, SendMsg, SendType
from ...cmd_info import CmdTypes
from ...command_register import(
    CommandCaller,
    CommandPackage
)
from ._peel_command import peel_command

@CommandCaller.register
class RenderToText(CommandPackage):
    cmd = "renderToText"
    aliases = {
        "rtt",
        "RTT",
        "render_to_text",
        "Render_To_Text",
        "RenderToText",
        "RENDER_TO_TEXT"
    }
    cmd_type = CmdTypes.CONTROL
    description = f"""
        Gets the text of Render.

        Usage:
        ```
        /{cmd} command [args]
        ```
    """

    async def handler(self, persona_info: PersonaInfo, send_msg: SendMsg):
        peeled = peel_command(persona_info.message)
        if peeled is not None:
            components_or_trigger, args = peeled

            try:
                package = CommandCaller.match_trigger_or_component(components_or_trigger)
            except KeyError:
                await send_msg.send_error(f"Command {components_or_trigger} not found")
                return
            
            try:
                package_instance = CommandCaller.get_instance(package)
            except KeyError as e:
                await send_msg.send_error(f"Command instance {package.component} not found: {e}")
                return

            texts: list[str] = []

            async def render_hook(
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
            ) -> None:
                nonlocal texts
                texts.append(text)

            copied_persona_info = persona_info.copy(
                args = args
            )
            if send_msg.send_core.render_hook is not None:
                copied_render_hook = send_msg.send_core.render_hook.copy()
                copied_render_hook.append(render_hook)
            else:
                copied_render_hook = [render_hook]
            copied_send_core = send_msg.send_core.copy(
                persona_info = copied_persona_info,
                send_target = SendType.API,
                render_hook = copied_render_hook
            )
            copied_send_msg = send_msg.copy(
                component = package_instance.component,
                send_core = copied_send_core
            )
            result = await CommandCaller.horizontal_call(
                package_instance,
                copied_persona_info,
                copied_send_msg
            )
            for text in texts:
                await send_msg.send_text(text, continue_handler = True)
            return result
        else:
            await send_msg.send_error("Invalid command format")