"""Postgres ConversationStore — durable source of truth (U3).

Per-conversation ``seq`` is assigned by locking the conversation row and bumping
its ``seq_counter``, so concurrent inserts to the same conversation can never
collide on ``(conversation_id, seq)``.
"""

from __future__ import annotations

from pathlib import Path

import psycopg
from psycopg.rows import dict_row

from ..domain.models import Message, MessageStatus, Role, TurnResult

_SCHEMA_SQL = (Path(__file__).parent / "schema.sql").read_text()


def _row_to_message(r: dict) -> Message:
    return Message(
        id=r["id"],
        conversation_id=r["conversation_id"],
        role=Role(r["role"]),
        content=r["content"],
        seq=r["seq"],
        status=MessageStatus(r["status"]),
        created_at=r["created_at"],
    )


class PostgresConversationStore:
    def __init__(self, database_url: str) -> None:
        self._url = database_url

    def _connect(self) -> psycopg.Connection:
        return psycopg.connect(self._url, row_factory=dict_row)

    def init_schema(self) -> None:
        with self._connect() as conn:
            conn.execute(_SCHEMA_SQL)
            conn.commit()

    def persist_user_message(self, conversation_id: str, content: str) -> Message:
        with self._connect() as conn:
            with conn.transaction():
                # Upsert + lock the conversation row, then bump its counter atomically.
                conn.execute(
                    "INSERT INTO conversations (id) VALUES (%s) ON CONFLICT (id) DO NOTHING",
                    (conversation_id,),
                )
                row = conn.execute(
                    "UPDATE conversations SET seq_counter = seq_counter + 1 "
                    "WHERE id = %s RETURNING seq_counter",
                    (conversation_id,),
                ).fetchone()
                seq = row["seq_counter"]
                msg = conn.execute(
                    "INSERT INTO messages (conversation_id, role, content, seq, status) "
                    "VALUES (%s, %s, %s, %s, %s) RETURNING *",
                    (conversation_id, Role.USER.value, content, seq, MessageStatus.PENDING.value),
                ).fetchone()
            return _row_to_message(msg)

    def claim_pending(self, conversation_id: str, owner: str) -> list[Message]:
        """Atomically claim this conversation's pending user messages for ``owner``.

        Returns every message owned by ``owner`` (newly grabbed + previously claimed
        by the same workflow), in seq order. The atomic UPDATE is the single-active-turn
        guard: a second concurrent turn re-evaluates the ``status='pending'`` predicate
        after row locks release, finds nothing, and gets an empty list. Re-claiming the
        caller's own rows keeps the step idempotent under DBOS crash recovery.
        """
        with self._connect() as conn:
            rows = conn.execute(
                "UPDATE messages SET status = 'claimed', claimed_by = %(owner)s "
                "WHERE conversation_id = %(c)s AND role = 'user' "
                "AND (status = 'pending' OR (status = 'claimed' AND claimed_by = %(owner)s)) "
                "RETURNING *",
                {"owner": owner, "c": conversation_id},
            ).fetchall()
            conn.commit()
        return sorted((_row_to_message(r) for r in rows), key=lambda m: m.seq)

    def has_unclaimed_pending(self, conversation_id: str) -> bool:
        """True if any user message is still ``pending`` (not yet claimed by any turn)."""
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM messages WHERE conversation_id = %s AND role = 'user' "
                "AND status = 'pending' LIMIT 1",
                (conversation_id,),
            ).fetchone()
        return row is not None

    def fetch_pending(self, conversation_id: str) -> list[Message]:
        """Pending user messages (not claimed), seq order. Read-only; used by tests."""
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = %s AND role = 'user' "
                "AND status = 'pending' ORDER BY seq",
                (conversation_id,),
            ).fetchall()
        return [_row_to_message(r) for r in rows]

    def commit_response(
        self, conversation_id: str, response: str, answered_seqs: list[int]
    ) -> TurnResult:
        max_answered = max(answered_seqs) if answered_seqs else 0
        with self._connect() as conn:
            with conn.transaction():
                conn.execute(
                    "UPDATE conversations SET seq_counter = seq_counter + 1 WHERE id = %s",
                    (conversation_id,),
                )
                resp_seq = conn.execute(
                    "SELECT seq_counter FROM conversations WHERE id = %s", (conversation_id,)
                ).fetchone()["seq_counter"]
                conn.execute(
                    "INSERT INTO messages (conversation_id, role, content, seq, status) "
                    "VALUES (%s, %s, %s, %s, %s)",
                    (conversation_id, Role.ASSISTANT.value, response, resp_seq,
                     MessageStatus.ANSWERED.value),
                )
                if answered_seqs:
                    conn.execute(
                        "UPDATE messages SET status = 'answered' WHERE conversation_id = %s "
                        "AND role = 'user' AND seq = ANY(%s)",
                        (conversation_id, answered_seqs),
                    )
        return TurnResult(
            conversation_id=conversation_id,
            response=response,
            answered_seqs=answered_seqs,
            max_answered_seq=max_answered,
            restarts=0,
        )

    def fetch_since(self, conversation_id: str, since_seq: int) -> list[Message]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM messages WHERE conversation_id = %s AND seq > %s ORDER BY seq",
                (conversation_id, since_seq),
            ).fetchall()
        return [_row_to_message(r) for r in rows]
