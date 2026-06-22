"""Select the LLM client from settings: real Anthropic when configured, else fake."""

from __future__ import annotations

from ..config import Settings
from ..domain.ports import LLMClient
from .fake_client import FakeLLMClient


def build_llm_client(settings: Settings) -> LLMClient:
    if settings.use_real_llm:
        from .anthropic_client import AnthropicLLMClient

        return AnthropicLLMClient(settings.anthropic_api_key, settings.model)
    return FakeLLMClient(delay_ms=settings.fake_llm_delay_ms)
