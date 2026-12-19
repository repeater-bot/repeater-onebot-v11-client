from typing import Callable

from typing_extensions import deprecated

from ....assist import (
    Response,
    SendMsg,
    BaseSendCore,
    ChatOutput,
    ErrorResponse,
    ContentRole,
    ContentUnit,
)
from ..response_body import ChatResponse
from ....logger import logger as base_logger
from ....client_configs import ChatOutputMode

logger = base_logger.bind(module = "Chat.SendMsg")

class ChatSendMsg(SendMsg):
    """
    聊天响应的发送适配层

    只负责三件事：

    1. 从 ChatResponse 取出本轮新增的上下文单元
    2. 合并「命令覆盖 / 用户配置」的输出模式
    3. 把结果交给基类的 format_chat_context / send_chat_response

    格式化、渲染与发送全部由基类完成，这里不再重复实现。
    """
    def __init__(
            self,
            component: str,
            send_core: BaseSendCore,
            response: Response[ChatResponse],
            reasoning_content_handler: Callable[[str], str] = lambda t: t,
            content_handler: Callable[[str], str] = lambda t: t,
            strip: bool = True,
        ):
        super().__init__(
            component = component,
            send_core = send_core
        )
        self._response: Response[ChatResponse] = response
        self._reasoning_content_handler = reasoning_content_handler
        self._content_handler = content_handler
        self._strip = strip
        if response.initialized:
            self._data: ChatResponse | None = response.get_data()
            self._error: Response[ErrorResponse] | None = response.to_error()
        else:
            self._data = None
            self._error = None

    @property
    def data(self) -> ChatResponse | None:
        """
        当前响应的解析结果
        """
        return self._data

    @property
    def context(self) -> list[ContentUnit]:
        """
        本轮新增的上下文单元
        """
        if self._data is None:
            return []
        return self._data.context.context_list

    def _wrap_handler(
        self,
        handler: Callable[[str], str]
    ) -> Callable[[str], str]:
        """
        按 strip 配置包装内容过滤器
        """
        if not self._strip:
            return handler
        return lambda text: handler(text).strip()

    @property
    def reasoning_content(self) -> str | None:
        """
        合并所有助手单元的推理内容
        """
        if self._data is None:
            return None
        buffer: list[str] = []
        for unit in self.context:
            if unit.role == ContentRole.ASSISTANT:
                if unit.reasoning_content and unit.reasoning_content.strip():
                    buffer.append(unit.reasoning_content)
        merged_content = "\n\n---\n\n".join(buffer)
        if self._strip:
            merged_content = merged_content.strip()
        return self._reasoning_content_handler(merged_content)

    @property
    def content(self) -> str | None:
        """
        合并所有助手单元的正文内容（纯文本，不含任何包装）
        """
        if self._data is None:
            return None
        buffer: list[str] = []
        for unit in self.context:
            if unit.role == ContentRole.ASSISTANT:
                content = unit.content_to_string(
                    non_text_length_limit = None
                )
                if content:
                    buffer.append(content)
        merged_content = "\n\n---\n\n".join(buffer)
        if self._strip:
            merged_content = merged_content.strip()
        return self._content_handler(merged_content)

    def _get_response_usage(self) -> str:
        """
        当前响应的用量统计文本
        """
        if self._data is None:
            return ""
        return self._data.request_statistics

    async def check_response(
        self,
        reply: bool = True,
        break_code: int = 0,
        continue_handler: bool = False
    ) -> None:
        """
        发送调试信息，或在响应异常时发送错误提示

        :param reply: 是否回复
        :param break_code: 返回码
        :param continue_handler: 是否继续处理
        """
        if self.is_debug_mode:
            await self.send_debug_mode(
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
            return

        if self._response.exception_info and self._response.exception_info.exc_value is not None:
            await self.send_error(
                self._response.exception_info.exc_value,
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
            return

        if not self._response and self._error is not None:
            await self.send_error_response(
                self._error,
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
            return

    async def send(
            self,
            output_reasoning_content_mode: ChatOutputMode | None = None,
            output_tool_call_mode: ChatOutputMode | None = None,
            output_content_mode: ChatOutputMode | None = None,

            title: str | None = None,
            document_bottom_comment: str | None = None,
            style: str | None = None,
            html_template: str | None = None,

            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> None:
        """
        解析 Chat Response 并发送

        :param output_reasoning_content_mode: 推理内容的输出模式
        :param output_tool_call_mode: 工具内容的输出模式
        :param output_content_mode: 正文的输出模式
        :param title: 文档标题
        :param document_bottom_comment: 文档底部注释
        :param style: 样式
        :param html_template: HTML 模板
        :param reply: 是否回复
        :param break_code: 返回码
        :param continue_handler: 是否继续处理
        """
        await self.check_response(
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )

        if self._data is None:
            if continue_handler:
                return
            self.break_handler()

        user_configs = await self.persona_info.get_user_configs()
        user_chat_output = user_configs.chat_output

        output_modes = ChatOutput(
            reasoning_content = (
                output_reasoning_content_mode or
                user_chat_output.reasoning_content
            ),
            tool_content = (
                output_tool_call_mode or
                user_chat_output.tool_content
            ),
            content = (
                output_content_mode or
                user_chat_output.content
            ),
        )

        logger.info(
            "Chat Output Mode: {reasoning}/{tool}/{content}",
            reasoning = output_modes.reasoning_content,
            tool = output_modes.tool_content,
            content = output_modes.content
        )

        await self.send_chat_response(
            self.context,
            output_modes = output_modes,
            document_bottom_comment = document_bottom_comment or self._get_response_usage(),

            title = title,
            style = style,
            html_template = html_template,

            reasoning_content_handler = self._wrap_handler(self._reasoning_content_handler),
            content_handler = self._wrap_handler(self._content_handler),

            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )

    @deprecated("Compatible reserved, ready to be deprecated interface.")
    async def send_tts_mode(
            self,
            text: str | None = None,
            reply: bool = True,
            break_code: int = 0,
            continue_handler: bool = False
        ) -> None:
        """
        以「推理渲染 + 正文语音」的方式发送
        """
        await self.check_response(
            reply = reply,
            break_code = break_code,
            continue_handler = continue_handler
        )

        reasoning_content = self.reasoning_content
        content = self.content
        has_content = bool(content)

        if reasoning_content:
            await self.send_render(
                reasoning_content,
                reply = reply,
                break_code = break_code,
                continue_handler = True if has_content else continue_handler
            )

        if has_content:
            await self.send_tts(
                text or content,
                reply = reply,
                break_code = break_code,
                continue_handler = continue_handler
            )
