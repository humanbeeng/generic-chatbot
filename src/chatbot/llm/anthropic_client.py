"""Anthropic LLM adapter (U5) — non-streaming.

Maps a coalesced burst of user-message contents into a single user turn (no
conversation history in v1). Errors are surfaced as ``LLMError`` so the turn
workflow can treat them as a retriable step failure.
"""

from __future__ import annotations


class LLMError(RuntimeError):
    pass


class AnthropicLLMClient:
    def __init__(self, api_key: str, model: str, max_tokens: int = 1024) -> None:
        if not api_key:
            raise ValueError("AnthropicLLMClient requires an API key")
        from anthropic import Anthropic

        self._client = Anthropic(api_key=api_key)
        self._model = model
        self._max_tokens = max_tokens

    def complete(self, messages: list[str]) -> str:
        prompt = "\n".join(messages) if messages else ""
        try:
            resp = self._client.messages.create(
                model=self._model,
                max_tokens=self._max_tokens,
                messages=[{"role": "user", "content": prompt}],
            )
        except Exception as exc:  # network, rate limit, timeout, etc.
            raise LLMError(str(exc)) from exc

        parts = [block.text for block in resp.content if getattr(block, "type", None) == "text"]
        return "".join(parts).strip()
