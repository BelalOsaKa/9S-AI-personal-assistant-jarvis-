"""Talks to free AI providers and falls back to the next one when one fails.

Every provider here speaks the same "OpenAI-compatible" chat API, so one
small client covers Gemini, Groq, Cerebras, OpenRouter and Ollama.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass

import httpx

from .config import ProviderSettings

log = logging.getLogger("nines.llm")

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


class LLMError(Exception):
    pass


class RateLimited(LLMError):
    def __init__(self, message: str, retry_after: float = 60.0):
        super().__init__(message)
        self.retry_after = retry_after


@dataclass
class Reply:
    content: str
    tool_calls: list[dict]
    provider: str
    model: str

    def as_message(self) -> dict:
        """The assistant message to put back in the conversation.

        Only standard fields are kept, so the next request can go to a
        different provider without being rejected for unknown fields.
        """
        msg: dict = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            msg["tool_calls"] = self.tool_calls
        return msg


def strip_thinking(text: str) -> str:
    return _THINK.sub("", text or "").strip()


class Provider:
    def __init__(self, settings: ProviderSettings):
        self.name = settings.name
        self.base_url = settings.base_url
        self.api_key = settings.api_key
        self.model = settings.model
        self.enabled = settings.enabled
        self.cooldown_until = 0.0

    @property
    def ready(self) -> bool:
        return self.enabled and time.monotonic() >= self.cooldown_until

    async def chat(self, client: httpx.AsyncClient, messages: list[dict],
                   tools: list[dict] | None) -> Reply:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: dict = {"model": self.model, "messages": messages}
        if tools:
            payload["tools"] = tools
        timeout = 180.0 if self.name == "ollama" else 90.0
        resp = await client.post(f"{self.base_url}/chat/completions",
                                 json=payload, headers=headers, timeout=timeout)
        if resp.status_code == 429:
            retry = resp.headers.get("retry-after", "")
            raise RateLimited(f"{self.name}: rate limited",
                              float(retry) if retry.replace(".", "", 1).isdigit() else 60.0)
        if resp.status_code >= 400:
            raise LLMError(f"{self.name}: HTTP {resp.status_code}: {resp.text[:300]}")
        try:
            msg = resp.json()["choices"][0]["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"{self.name}: unexpected response: {resp.text[:300]}") from exc
        calls = []
        for call in msg.get("tool_calls") or []:
            fn = call.get("function") or {}
            calls.append({
                "id": call.get("id") or f"call_{len(calls)}",
                "type": "function",
                "function": {"name": fn.get("name", ""), "arguments": fn.get("arguments") or "{}"},
            })
        return Reply(strip_thinking(msg.get("content") or ""), calls, self.name, self.model)


class Router:
    """Tries providers in order for the chosen mode until one answers."""

    def __init__(self, providers: dict[str, ProviderSettings], smart_order: list[str],
                 fast_order: list[str], client: httpx.AsyncClient | None = None):
        self.providers = {name: Provider(s) for name, s in providers.items()}
        self.orders = {"smart": smart_order, "fast": fast_order}
        self.client = client or httpx.AsyncClient()

    def available(self) -> list[str]:
        return [n for n, p in self.providers.items() if p.enabled]

    async def chat(self, messages: list[dict], tools: list[dict] | None = None,
                   mode: str = "smart") -> Reply:
        errors: list[str] = []
        for name in self.orders.get(mode, self.orders["smart"]):
            provider = self.providers.get(name)
            if provider is None or not provider.ready:
                continue
            try:
                return await provider.chat(self.client, messages, tools)
            except RateLimited as exc:
                provider.cooldown_until = time.monotonic() + exc.retry_after
                errors.append(str(exc))
            except (LLMError, httpx.HTTPError) as exc:
                provider.cooldown_until = time.monotonic() + 15
                errors.append(str(exc) or f"{name}: {type(exc).__name__}")
            log.warning("provider failed, trying next: %s", errors[-1])
        if not errors:
            raise LLMError("No AI provider is set up. Add at least one API key to the .env file.")
        raise LLMError("All AI providers failed: " + " | ".join(errors))

    async def aclose(self) -> None:
        await self.client.aclose()
