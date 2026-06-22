"""Shared fixtures."""

from __future__ import annotations

import uuid

import pytest

from chatbot.config import get_settings
from chatbot.store.postgres_store import PostgresConversationStore


@pytest.fixture(scope="session")
def store() -> PostgresConversationStore:
    s = PostgresConversationStore(get_settings().database_url)
    s.init_schema()
    return s


@pytest.fixture
def conv_id() -> str:
    """A unique conversation id per test."""
    return f"test-{uuid.uuid4().hex[:12]}"
