"""Burst harness (U9) — reproduce the interruption requirement against a live API.

Sends hello -> weather -> leftoff with a configurable inter-message delay, polls,
and asserts a SINGLE coalesced assistant response that references all three.

Coalescing happens when the messages either land within the settle window, or land
while the agent is still "thinking" (the mid-turn restart path). To demonstrate the
interruption path deterministically, run the server with a fake thinking delay so
messages sent during it get coalesced:

    LLM_PROVIDER=fake FAKE_LLM_DELAY_MS=1500 \
        uv run uvicorn --factory chatbot.app:create_app --port 8099
    uv run python -m chatbot.harness.simulate_burst --delay 0.4

With a fast/instant agent, messages spaced wider than the settle window are answered
separately by design — they're new turns, not interruptions.
"""

from __future__ import annotations

import argparse
import sys
import time
import uuid

import httpx

BURST = ["hello", "what's the weather today", "where did we leave off yesterday"]


def run(base_url: str, delay: float, poll_timeout: float) -> int:
    conv = "harness-" + uuid.uuid4().hex[:8]
    print(f"conversation: {conv}  delay={delay}s  base={base_url}")

    with httpx.Client(base_url=base_url, timeout=10.0) as client:
        for content in BURST:
            r = client.post(f"/conversations/{conv}/messages", json={"content": content})
            r.raise_for_status()
            print(f"  -> sent {content!r} (seq={r.json()['seq']})")
            time.sleep(delay)

        deadline = time.time() + poll_timeout
        assistant = []
        while time.time() < deadline:
            msgs = client.get(f"/conversations/{conv}/messages", params={"since": 0}).json()
            assistant = [m for m in msgs["messages"] if m["role"] == "assistant"]
            if assistant:
                break
            time.sleep(0.25)

    if len(assistant) != 1:
        print(f"FAIL: expected exactly 1 assistant response, got {len(assistant)}")
        for a in assistant:
            print("   ", a["content"])
        return 1

    text = assistant[0]["content"]
    missing = [m for m in BURST if m not in text]
    if missing:
        print(f"FAIL: response did not account for all messages. Missing: {missing}")
        print("   response:", text)
        return 1

    print("PASS: one response accounting for all three messages:")
    print("   ", text)
    return 0


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--base-url", default="http://localhost:8099")
    p.add_argument("--delay", type=float, default=0.2, help="seconds between messages")
    p.add_argument("--poll-timeout", type=float, default=15.0)
    args = p.parse_args()
    sys.exit(run(args.base_url, args.delay, args.poll_timeout))


if __name__ == "__main__":
    main()
