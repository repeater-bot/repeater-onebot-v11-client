from pydantic import BaseModel, Field
from datetime import datetime
from typing import Any
from ...assist_func import text_content_cutter
from .content_role import ContentRole
from .function_calling_response import CallingRequest
from .content_block import (
    ContentBlock,
    TextBlock,
    ImageBlock,
    VideoBlock,
    AudioBlock,
    FileBlock,
)

class ContentUnit(BaseModel):
    reasoning_content: str | None = None
    content: str | list[ContentBlock] = ""
    role: ContentRole = ContentRole.SYSTEM
    role_name: str |  None = None
    prefix: bool | None = None
    created: datetime = Field(default_factory=datetime.now)
    tool_calls: list[CallingRequest] | None = None
    tool_call_id: str | None = None

    def __len__(self) -> int:
        length: int = 0
        if isinstance(self.content, str):
            length = len(self.content)
        else:
            for block in self.content:
                if isinstance(block, TextBlock):
                    length += len(block.text)
        if self.reasoning_content:
            length += len(self.reasoning_content)
        return length
    
    def only_context_block(self, block_type: type[ContentBlock]) -> bool:
        """
        检查上下文单元是否只包含指定类型的ContentBlock
        """
        if isinstance(self.content, str):
            raise ValueError("ContentUnit is not a list of ContentBlock")
        for block in self.content:
            if not isinstance(block, block_type):
                return False
        return True
    
    def remove_context_block(self, *block_type: type[ContentBlock]) -> "ContentUnit":
        """
        移除指定类型的上下文块
        """
        if isinstance(self.content, str):
            raise ValueError("ContentUnit is not a list of ContentBlock")
        new_content: list[ContentBlock] = []
        for block in self.content:
            if not isinstance(block, block_type):
                new_content.append(block)
        new = self.model_copy()
        new.content = new_content
        return new
    
    def to_plaintext_content(self, separator: str = "") -> str:
        if isinstance(self.content, str):
            return self.content
        else:
            text_buffer: list[str] = []
            for block in self.content:
                if isinstance(block, TextBlock):
                    text_buffer.append(block.text)
            return separator.join(text_buffer)
 
    def to_content(
            self,
            remove_reasoning_prompt: bool = False,
            remove_created: bool = False
        ) -> dict[str, Any]:
        exclude: set[str] = set()
        
        if remove_reasoning_prompt:
            exclude.add("reasoning_content")
        if remove_created:
            exclude.add("created")
        
        if exclude:
            return self.model_dump(exclude = exclude)
        return self.model_dump()
    
    def to_text(
            self,
            remove_reasoning_prompt: bool = False,
        ) -> str:
        buffer: list[str] = []
        if not remove_reasoning_prompt and self.reasoning_content:
            buffer.append(self.reasoning_content)
        
        if self.content:
            if isinstance(self.content, str):
                buffer.append(self.content)
            elif isinstance(self.content, list):
                for block in self.content:
                    if isinstance(block, TextBlock):
                        buffer.append(block.text)
            else:
                raise TypeError(f"Unsupported content type: {type(self.content).__name__}")
        
        return "\n".join(buffer)
    
    def __bool__(self) -> bool:
        return bool(self.content) or bool(self.reasoning_content) or bool(self.tool_call_id)
    
    def reduce_to_text(self) -> "ContentUnit":
        if isinstance(self.content, list):
            buffer: list[str] = []
            for block in self.content:
                if isinstance(block, TextBlock):
                    buffer.append(block.text)
            new = self.model_copy()
            new.content = "\n".join(buffer)
            return new
        else:
            return self
    
    def content_to_string(self, non_text_length_limit: int | None = 10) -> str:
        if isinstance(self.content, str):
            return self.content
        else:
            message_texts: list[str] = []
            for block in self.content:
                if isinstance(block, TextBlock):
                    message_texts.append(block.text)
                elif isinstance(block, ImageBlock):
                    message_texts.append(
                        f"[Image: {text_content_cutter(block.image_url.url, non_text_length_limit)}]"
                    )
                elif isinstance(block, VideoBlock):
                    message_texts.append(
                        f"[Video: {text_content_cutter(block.video_url.url, non_text_length_limit)}]"
                    )
                elif isinstance(block, AudioBlock):
                    message_texts.append(
                        f"[Audio: {text_content_cutter(block.input_audio.data, non_text_length_limit)}]"
                    )
                elif isinstance(block, FileBlock):
                    message_texts.append(
                        f"[File: {text_content_cutter(block.file.filename, non_text_length_limit)}]"
                    )
                else:
                    message_texts.append(f"[Unknown Block: {block}]")
        
            return "\n".join(message_texts)

    def __str__(self) -> str:
        text_buffer: list[str] = []
        if self.reasoning_content:
            text_buffer.append("Reasoning:")
            text_buffer.append(
                "  " + self.reasoning_content.replace("\n", "\n  ")
            )
        if self.content:
            text_buffer.append("Content:")
            text_buffer.append(
                "  " + self.content_to_string().replace("\n", "\n  ")
            )
        return "\n".join(text_buffer)