"""The thinking loop: build context, ask the AI, run tools, repeat, answer."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field

from .config import Settings, load_settings
from .documents import create_documents
from .llm import LLMError, Router
from .memory import Memory
from .persona import build_system_prompt
from .tools import Toolbox

log = logging.getLogger("nines.agent")

CONVERSATION = "main"  # one shared thread, so 9S remembers across Telegram, web and CLI
MAX_STEPS = 8
HISTORY = 20
REINDEX_SECONDS = 600  # how often to look for new or changed documents


@dataclass
class Answer:
    text: str
    provider: str = ""
    tools_used: list[str] = field(default_factory=list)


class Agent:
    def __init__(self, settings: Settings, router: Router, memory: Memory, tools: Toolbox):
        self.settings = settings
        self.router = router
        self.memory = memory
        self.tools = tools
        self.documents = tools.documents
        self._index_task: asyncio.Task | None = None

    @classmethod
    def create(cls, settings: Settings | None = None) -> "Agent":
        settings = settings or load_settings()
        memory = Memory(settings.data_dir / "9s.db")
        router = Router(settings.providers, settings.smart_order, settings.fast_order)
        tools = Toolbox(memory, settings.timezone, documents=create_documents(settings))
        return cls(settings, router, memory, tools)

    def start_indexing(self) -> None:
        """Keep the document index up to date in the background. Calling again checks right now."""
        if self.documents is None:
            return
        if self._index_task:
            self._index_task.cancel()
        self._index_task = asyncio.create_task(self._keep_indexed())

    async def _keep_indexed(self) -> None:
        while True:
            try:
                log.info("documents: %s", await asyncio.to_thread(self.documents.index))
            except Exception:
                log.exception("indexing documents failed")
            await asyncio.sleep(REINDEX_SECONDS)

    def handle_command(self, text: str) -> tuple[str | None, str, str]:
        """Returns (immediate reply or None, message text, mode)."""
        mode = self.settings.default_mode
        stripped = text.strip()
        lower = stripped.lower()
        if lower in ("/reset", "/new"):
            self.memory.reset(CONVERSATION)
            return "Fresh start. I still remember the facts you told me.", "", mode
        if lower in ("/facts", "/memory"):
            facts = self.memory.facts()
            listing = "\n".join(f"#{f['id']}: {f['text']}" for f in facts)
            return listing or "I haven't saved any facts yet.", "", mode
        if lower == "/docs" and self.documents:
            return self.documents.status(), "", mode
        if lower == "/index" and self.documents:
            self.start_indexing()
            return "Checking your folders for new documents. Type /docs to see the result.", "", mode
        if lower in ("/help", "/start"):
            return HELP, "", mode
        for prefix in ("/fast", "/smart"):
            if lower.startswith(prefix + " ") or lower == prefix:
                return None, stripped[len(prefix):].strip(), prefix[1:]
        return None, stripped, mode

    async def reply(self, text: str, channel: str = "cli") -> Answer:
        immediate, text, mode = self.handle_command(text)
        if immediate is not None:
            return Answer(immediate)
        if not text:
            return Answer("Write something after the command.")

        now = await self.tools.get_datetime()
        system = build_system_prompt(now, self.memory.facts(), self.settings.owner_name, text)
        messages = [{"role": "system", "content": system},
                    *self.memory.recent(CONVERSATION, HISTORY),
                    {"role": "user", "content": text}]
        used: list[str] = []
        provider = ""
        answer = ""
        try:
            for step in range(MAX_STEPS):
                # On the last step, take tools away so the AI must answer.
                tools = self.tools.schemas if step < MAX_STEPS - 1 else None
                reply = await self.router.chat(messages, tools, mode)
                provider = reply.provider
                if not reply.tool_calls:
                    answer = reply.content
                    break
                messages.append(reply.as_message())
                for call in reply.tool_calls:
                    name = call["function"]["name"]
                    used.append(name)
                    log.info("tool %s %s", name, call["function"]["arguments"][:200])
                    result = await self.tools.run(name, call["function"]["arguments"])
                    messages.append({"role": "tool", "tool_call_id": call["id"], "content": result})
        except LLMError as exc:
            log.error("%s", exc)
            return Answer(f"⚠️ I couldn't reach any AI provider right now.\n{exc}", tools_used=used)

        answer = answer or "(I got an empty answer. Please try again.)"
        self.memory.add_message(CONVERSATION, "user", text, channel)
        self.memory.add_message(CONVERSATION, "assistant", answer, channel)
        return Answer(answer, provider, used)

    async def aclose(self) -> None:
        if self._index_task:
            self._index_task.cancel()
        if self.documents:
            await asyncio.to_thread(self.documents.close)
        await self.router.aclose()
        await self.tools.aclose()
        self.memory.close()


HELP = """I'm 9S, your assistant. Just talk to me in Arabic or English.

Commands:
/fast <message> — quick answer from the fastest model
/smart <message> — careful answer from the smartest model
/facts — what I remember about you
/docs — which of your documents I can search
/index — check your folders for new documents now
/reset — start a fresh conversation (I keep the facts)
"""
