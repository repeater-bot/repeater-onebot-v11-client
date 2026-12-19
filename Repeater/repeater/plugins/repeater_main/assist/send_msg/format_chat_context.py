from typing import Callable

from nonebot.adapters.onebot.v11 import MessageSegment, Message

from .send_core import BaseSendCore
from ..base_client import ContentUnit, ContentRole
from ..assist_func import text_length_score, text_content_cutter
from ...client_configs import ChatOutputMode
from ..namespace import Namespace

# 相邻文本段之间的分隔符
TEXT_SEPARATOR = "\n\n---\n\n"

def _should_render(
    content: str,
    output_mode: ChatOutputMode,
    text_length_score_threshold: float
) -> bool:
    """
    判断一段文本是否应该转换为图片

    AUTO 模式下，文本长度得分达到阈值才渲染为图片
    （score 越大表示文本越长）。
    """
    if output_mode == ChatOutputMode.NULL:
        return False
    if output_mode == ChatOutputMode.IMAGE:
        return True
    if output_mode == ChatOutputMode.AUTO:
        return text_length_score(content) >= text_length_score_threshold
    return False

async def format_chat_context(
    send_core: BaseSendCore,
    context: list[ContentUnit],

    reasoning_content_om: ChatOutputMode = ChatOutputMode.IMAGE,
    tool_content_om: ChatOutputMode = ChatOutputMode.IMAGE,
    content_om: ChatOutputMode = ChatOutputMode.AUTO,

    text_length_score_threshold: float = 1.0,
    base_message: Message | None = None,
    non_text_length_limit: int | None = 10,
    tool_text_limit: int | None = 100,

    reasoning_content_handler: Callable[[str], str] | None = None,
    content_handler: Callable[[str], str] | None = None,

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
    namespace: Namespace | None = None
) -> Message:
    if base_message is None:
        message = Message()
    else:
        message = base_message

    render_buffer: list[str] = []
    last_was_text: bool = False

    async def _check_render_buffer() -> None:
        nonlocal render_buffer, last_was_text, send_core
        if render_buffer:
            rendered_image = MessageSegment.image(
                file = await send_core.render_text(
                    text = "\n\n".join(render_buffer),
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
            )
            message.append(rendered_image)
            render_buffer = []
            last_was_text = False

    def _append_text(text: str) -> None:
        nonlocal message, last_was_text
        if not text:
            return
        if last_was_text:
            message.append(
                MessageSegment.text(TEXT_SEPARATOR)
            )
        message.append(
            MessageSegment.text(text)
        )
        last_was_text = True
    
    async def _append_unit(text: str, output_mode: ChatOutputMode) -> None:
        nonlocal render_buffer, send_core
        nonlocal text_length_score_threshold
        if output_mode == ChatOutputMode.NULL:
            return
        if not text:
            return
        if _should_render(
            content = text,
            output_mode = output_mode,
            text_length_score_threshold = text_length_score_threshold
        ):
            render_buffer.append(text)
        else:
            await _check_render_buffer()
            _append_text(text)
    
    for unit in context:
        if unit.role == ContentRole.TOOL:
            tool_text = unit.content_to_string(non_text_length_limit)
            if tool_text_limit is not None:
                tool_text = text_content_cutter(
                    text = tool_text,
                    max_length = tool_text_limit
                )
            await _append_unit(
                text = f"[Tool] {unit.tool_call_id}\n```\n{tool_text}\n```",
                output_mode = tool_content_om
            )
        else:
            if unit.reasoning_content:
                reasoning_content = unit.reasoning_content
                if reasoning_content_handler is not None:
                    reasoning_content = reasoning_content_handler(reasoning_content)
                await _append_unit(
                    text = "> " + reasoning_content.replace("\n", "\n> "),
                    output_mode = reasoning_content_om
                )

            content = unit.content_to_string(non_text_length_limit)
            if content_handler is not None:
                content = content_handler(content)
            await _append_unit(
                text = content,
                output_mode = content_om
            )

            if unit.tool_calls:
                for tool_call in unit.tool_calls:
                    await _append_unit(
                        text = f"[CallTool] {tool_call.function.name}\n```\n{tool_call.function.arguments}\n```",
                        output_mode = tool_content_om
                    )
    await _check_render_buffer()
    return message
