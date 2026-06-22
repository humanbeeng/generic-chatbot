"""Application configuration, loaded from environment (12-factor).

A single ``Settings`` instance is the source of truth for runtime config. It is
read by ``app.py`` at startup and by the adapters (store, state, llm, trigger).
"""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Postgres: DBOS system DB + application source of truth.
    database_url: str = Field(
        default="postgresql://relay:relay@localhost:5432/chatbot",
        alias="DATABASE_URL",
    )

    # LLM.
    llm_provider: Literal["fake", "anthropic"] = Field(default="fake", alias="LLM_PROVIDER")
    anthropic_api_key: str = Field(default="", alias="ANTHROPIC_API_KEY")
    model: str = Field(default="claude-opus-4-8", alias="MODEL")
    # Artificial "thinking" delay for the fake LLM, to demo interruption handling
    # deterministically (messages arriving during this window get coalesced).
    fake_llm_delay_ms: int = Field(default=0, alias="FAKE_LLM_DELAY_MS")

    # Turn trigger policy.
    trigger_policy: Literal["settle", "immediate", "debounce"] = Field(
        default="settle", alias="TRIGGER_POLICY"
    )
    settle_ms: int = Field(default=800, alias="SETTLE_MS")

    # Bounded restart loop cap (KTD-2): prevents livelock under sustained typing.
    max_turn_restarts: int = Field(default=5, alias="MAX_TURN_RESTARTS")

    @property
    def settle_seconds(self) -> float:
        return self.settle_ms / 1000.0

    @property
    def use_real_llm(self) -> bool:
        return self.llm_provider == "anthropic" and bool(self.anthropic_api_key)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings singleton."""
    return Settings()
