"""Request/response schemas (U8)."""

from __future__ import annotations

from pydantic import BaseModel, Field

from ..domain.models import MessageStatus, Role


class PostMessageRequest(BaseModel):
    content: str = Field(min_length=1)


class PostMessageResponse(BaseModel):
    conversation_id: str
    message_id: int
    seq: int


class MessageOut(BaseModel):
    role: Role
    content: str
    seq: int
    status: MessageStatus


class MessagesResponse(BaseModel):
    conversation_id: str
    messages: list[MessageOut]
