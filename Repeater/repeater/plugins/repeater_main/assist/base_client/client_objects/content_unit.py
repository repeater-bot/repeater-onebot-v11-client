from pydantic import BaseModel, Field
from datetime import datetime
from .content_role import ContentRole
from .function_calling_response import CallingRequest
from .content_block import ContentBlock

class ContentUnit(BaseModel):
    reasoning_content: str | None = None
    content: str | list[ContentBlock] = ""
    role: ContentRole = ContentRole.SYSTEM
    role_name: str |  None = None
    prefix: bool | None = None
    created: datetime = Field(default_factory=datetime.now)
    tool_calls: list[CallingRequest] | None = None
    tool_call_id: str | None = None