"""Request/response schemas (U8)."""

from __future__ import annotations

from pydantic import BaseModel, Field


class PostMessageRequest(BaseModel):
    content: str = Field(min_length=1)


class PostMessageResponse(BaseModel):
    conversation_id: str
    message_id: int
    seq: int


class MessageOut(BaseModel):
    role: str
    content: str
    seq: int
    status: str


class MessagesResponse(BaseModel):
    conversation_id: str
    messages: list[MessageOut]
