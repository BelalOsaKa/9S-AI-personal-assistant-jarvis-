"""Chat with 9S in the terminal:  python -m nines.cli"""

from __future__ import annotations

import asyncio
import logging
import sys

from .agent import Agent


async def main() -> None:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
        sys.stdin.reconfigure(encoding="utf-8")
    agent = Agent.create()
    agent.on_reminder = lambda text: print(f"\n\n{text}\n\nyou > ", end="", flush=True)
    agent.start_background()
    print(f"9S is online. Providers with keys: {', '.join(agent.router.available()) or 'none'}")
    print("Type /help for commands, or 'exit' to quit.\n")
    try:
        while True:
            try:
                text = await asyncio.to_thread(input, "you > ")
            except (EOFError, KeyboardInterrupt):
                break
            if text.strip().lower() in ("exit", "quit", "خروج"):
                break
            if not text.strip():
                continue
            answer = await agent.reply(text, channel="cli")
            tag = f" [{answer.provider}]" if answer.provider else ""
            print(f"\n9S{tag} > {answer.text}\n")
    finally:
        await agent.aclose()


if __name__ == "__main__":
    asyncio.run(main())
