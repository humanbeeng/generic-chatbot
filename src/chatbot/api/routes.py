"""HTTP routes (U8) — submit a message, poll for the response.

Thin handlers: persist (Postgres) -> update fast-path state (Redis) -> trigger a
turn (DBOS). ``conversation_id`` is client-supplied (no auth in v1).
"""

from __future__ import annotations

import time

from fastapi import APIRouter

from ..turn import workflow as wf
from .schemas import (
    MessageOut,
    MessagesResponse,
    PostMessageRequest,
    PostMessageResponse,
)

router = APIRouter()


@router.post(
    "/conversations/{conversation_id}/messages",
    response_model=PostMessageResponse,
    status_code=202,
)
def post_message(conversation_id: str, body: PostMessageRequest) -> PostMessageResponse:
    msg = wf.store().persist_user_message(conversation_id, body.content)
    wf.redis_state().incr_epoch(conversation_id)
    wf.redis_state().set_dispatch_at(conversation_id, time.time())
    wf.trigger_turn(conversation_id)
    return PostMessageResponse(
        conversation_id=conversation_id, message_id=msg.id, seq=msg.seq
    )


@router.get(
    "/conversations/{conversation_id}/messages",
    response_model=MessagesResponse,
)
def get_messages(conversation_id: str, since: int = 0) -> MessagesResponse:
    msgs = wf.store().fetch_since(conversation_id, since)
    return MessagesResponse(
        conversation_id=conversation_id,
        messages=[
            MessageOut(role=m.role.value, content=m.content, seq=m.seq, status=m.status.value)
            for m in msgs
        ],
    )
