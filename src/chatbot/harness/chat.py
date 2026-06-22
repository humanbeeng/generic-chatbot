"""Interactive chat CLI (talk to a running chatbot server).

Each line you type is sent immediately, so you can "double-text": fire several
lines in quick succession and the agent replies once, accounting for all of them.
A background poller prints assistant replies as they arrive.

Start a server first (with the real LLM configured in .env):
    uv run uvicorn --factory chatbot.app:create_app --port 8099

Then:
    uv run python -m chatbot.harness.chat --base-url http://localhost:8099

Commands:  /new  -> start a fresh conversation     /quit -> exit
"""

from __future__ import annotations

import argparse
import threading
import time
import uuid

import httpx


class ChatSession:
    def __init__(self, base_url: str) -> None:
        self._client = httpx.Client(base_url=base_url, timeout=30.0)
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self.new_conversation()

    def new_conversation(self) -> None:
        with self._lock:
            self.conv = "cli-" + uuid.uuid4().hex[:8]
            self.last_seq = 0
        print(f"\n[new conversation: {self.conv}]")

    def send(self, content: str) -> None:
        with self._lock:
            conv = self.conv
        r = self._client.post(f"/conversations/{conv}/messages", json={"content": content})
        r.raise_for_status()

    def _poll_loop(self) -> None:
        while not self._stop.is_set():
            try:
                with self._lock:
                    conv, since = self.conv, self.last_seq
                msgs = self._client.get(
                    f"/conversations/{conv}/messages", params={"since": since}
                ).json()["messages"]
                for m in msgs:
                    with self._lock:
                        if m["seq"] <= self.last_seq:
                            continue
                        self.last_seq = m["seq"]
                    if m["role"] == "assistant":
                        print(f"\n🤖 {m['content']}\n> ", end="", flush=True)
            except Exception:
                pass
            time.sleep(0.4)

    def start_poller(self) -> None:
        threading.Thread(target=self._poll_loop, daemon=True).start()

    def close(self) -> None:
        self._stop.set()
        self._client.close()


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--base-url", default="http://localhost:8099")
    args = p.parse_args()

    session = ChatSession(args.base_url)
    session.start_poller()
    print("Type a message and hit enter. Fire several quickly to interrupt/double-text.")
    print("Commands: /new  /quit")

    try:
        while True:
            line = input("> ").strip()
            if not line:
                continue
            if line == "/quit":
                break
            if line == "/new":
                session.new_conversation()
                continue
            session.send(line)
    except (EOFError, KeyboardInterrupt):
        pass
    finally:
        session.close()
        print("\nbye.")


if __name__ == "__main__":
    main()
