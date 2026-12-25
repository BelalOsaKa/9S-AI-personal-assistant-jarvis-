"""Talks to free AI providers and falls back to the next one when one fails.

Every provider here speaks the same "OpenAI-compatible" chat API, so one
small client covers Gemini, Groq, Cerebras, OpenRouter and Ollama.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass

import httpx

from .config import ProviderSettings
from .safety import Redactor

log = logging.getLogger("nines.llm")

CONNECT_SECONDS = 4  # without internet, connecting hangs; with it, even a weak one is quicker
OFFLINE_SECONDS = 20  # after that, the natural voice is tried again
SLOW_SECONDS = 20  # give up on a stuck model after this long, if another one can answer
SLOW_SPOKEN_SECONDS = 7  # the same when someone is waiting to hear the answer
SLOW_PICTURE_SECONDS = 15  # pictures take longer to understand
CAN_SEE = {"gemini", "openrouter"}  # providers whose models understand pictures
REST_SECONDS = 600  # how long to skip a model that is overloaded or gone

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


class LLMError(Exception):
    pass


class Unavailable(LLMError):
    """Don't try this model again for `retry_after` seconds."""

    def __init__(self, message: str, retry_after: float):
        super().__init__(message)
        self.retry_after = retry_after


class NoConnection(LLMError):
    """The provider's computer can't be reached, so its other models can't either."""


class Blocked(LLMError):
    """The AI's own filter refused this message. The model itself is fine."""


class AllFailed(LLMError):
    """No model answered. `reason` is short enough to show in the chat; the log has the rest."""

    def __init__(self, errors: list[LLMError]):
        super().__init__("All AI providers failed: " + " | ".join(map(str, errors)))
        # The owner's own computer (Ollama) says nothing about the internet.
        away = [e for e in errors if not str(e).startswith("ollama")]
        self.offline = bool(away) and all(isinstance(e, NoConnection) for e in away)
        self.blocked = any(isinstance(e, Blocked) for e in errors)
        self.reason = "\n".join("- " + ": ".join(str(e).split(": ")[:2]) for e in errors)


@dataclass
class Reply:
    content: str
    tool_calls: list[dict]
    provider: str
    model: str

    def as_message(self) -> dict:
        """The assistant message to put back in the conversation."""
        msg: dict = {"role": "assistant", "content": self.content or ""}
        if self.tool_calls:
            msg["tool_calls"] = self.tool_calls
        return msg


def strip_thinking(text: str) -> str:
    return _THINK.sub("", text or "").strip()


def _adapt(messages: list[dict], gemini: bool) -> list[dict]:
    """Gemini signs its tool requests ("extra_content") and refuses to continue without
    the signature; other providers don't know that field. A request may switch provider
    half way, so add or remove it as needed."""
    out = []
    for msg in messages:
        if msg.get("tool_calls"):
            calls = []
            for call in msg["tool_calls"]:
                call = dict(call)
                signature = call.pop("extra_content", None)
                if gemini:
                    call["extra_content"] = signature or {
                        "google": {"thought_signature": "skip_thought_signature_validator"}}
                calls.append(call)
            msg = {**msg, "tool_calls": calls}
        out.append(msg)
    return out


class Provider:
    """One model at one provider."""

    def __init__(self, settings: ProviderSettings, model: str):
        self.name = settings.name
        self.base_url = settings.base_url
        self.api_key = settings.api_key
        self.model = model
        self.enabled = settings.enabled
        self.cooldown_until = 0.0

    @property
    def ready(self) -> bool:
        return self.enabled and time.monotonic() >= self.cooldown_until

    async def chat(self, client: httpx.AsyncClient, messages: list[dict],
                   tools: list[dict] | None, timeout: float) -> Reply:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: dict = {"model": self.model, "messages": _adapt(messages, self.name == "gemini")}
        if tools:
            payload["tools"] = tools
        label = f"{self.name} ({self.model})"
        try:
            # wait_for limits the whole request; httpx alone only limits each pause in it.
            resp = await asyncio.wait_for(client.post(
                f"{self.base_url}/chat/completions", json=payload, headers=headers,
                timeout=httpx.Timeout(timeout, connect=CONNECT_SECONDS)), timeout)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            raise NoConnection(f"{label}: no connection") from exc
        except (TimeoutError, httpx.TimeoutException) as exc:
            # Too slow to talk with can still be fine for typing, so that is a short rest.
            raise Unavailable(f"{label}: too slow", REST_SECONDS if timeout >= SLOW_SECONDS else 60) from exc
        if resp.status_code == 429:
            # Others say how long to wait in a header, Gemini says it in the text.
            wait = (re.match(r"([\d.]+)$", resp.headers.get("retry-after", ""))
                    or re.search(r'"retryDelay":\s*"([\d.]+)s"', resp.text))
            raise Unavailable(f"{label}: free limit reached", float(wait.group(1)) if wait else 60.0)
        if resp.status_code >= 400:
            error = f"{label}: HTTP {resp.status_code}: {' '.join(resp.text.split())[:300]}"
            if resp.status_code == 404 or resp.status_code >= 500:
                raise Unavailable(error, REST_SECONDS)
            raise LLMError(error)
        try:
            choice = resp.json()["choices"][0]
            if "message" not in choice and "content_filter" in str(choice.get("finish_reason")):
                raise Blocked(f"{label}: refused this message: {choice['finish_reason']}")
            msg = choice["message"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise LLMError(f"{label}: unexpected response: {resp.text[:300]}") from exc
        calls = []
        for call in msg.get("tool_calls") or []:
            fn = call.get("function") or {}
            calls.append({
                "id": call.get("id") or f"call_{len(calls)}",
                "type": "function",
                "function": {"name": fn.get("name", ""), "arguments": fn.get("arguments") or "{}"},
            })
            if call.get("extra_content"):
                calls[-1]["extra_content"] = call["extra_content"]
        return Reply(strip_thinking(msg.get("content") or ""), calls, self.name, self.model)


class Router:
    """Tries models in order for the chosen mode until one answers.

    A provider can have several models, smartest first. Fast mode starts from the last.
    """

    def __init__(self, providers: dict[str, ProviderSettings], smart_order: list[str],
                 fast_order: list[str], client: httpx.AsyncClient | None = None):
        self.providers = {
            name: [Provider(s, m.strip()) for m in s.model.split(",") if m.strip()]
            for name, s in providers.items()}
        self.orders = {"smart": smart_order, "fast": fast_order}
        self.client = client or httpx.AsyncClient()
        self.redactor = Redactor()
        self._offline_until = 0.0

    @property
    def offline(self) -> bool:
        """There was no internet a moment ago."""
        return time.monotonic() < self._offline_until

    def available(self) -> list[str]:
        return [n for n, models in self.providers.items() if any(p.enabled for p in models)]

    async def chat(self, messages: list[dict], tools: list[dict] | None = None,
                   mode: str = "smart", spoken: bool = False) -> Reply:
        models = [p for name in self.orders.get(mode, self.orders["smart"])
                  for p in self.providers.get(name, [])[::-1 if mode == "fast" else 1] if p.enabled]
        if not models:
            raise LLMError("No AI provider is set up. Add at least one API key to the .env file.")
        picture = any(isinstance(m.get("content"), list) for m in messages)
        if picture:
            models = [p for p in models if p.name in CAN_SEE]
            if not models:
                raise LLMError("Looking at the screen needs a Gemini key (README, step 1).")
        # The only way out to an AI, so secrets are removed here, wherever they came from.
        messages = [{**m, "content": self.redactor.clean(m["content"])} if isinstance(m.get("content"), str)
                    else m for m in messages]
        # Resting models come last: trying them is better than not answering.
        models = sorted(models, key=lambda p: not p.ready)
        slow = SLOW_SECONDS if not spoken else SLOW_PICTURE_SECONDS if picture else SLOW_SPOKEN_SECONDS
        errors: list[LLMError] = []
        unreachable: set[str] = set()
        for i, provider in enumerate(models):
            if provider.base_url in unreachable:
                continue
            last = i == len(models) - 1
            timeout = 180.0 if provider.name == "ollama" else 90.0 if last else slow
            try:
                reply = await provider.chat(self.client, messages, tools, timeout)
                self._offline_until = 0.0
                return reply
            except NoConnection as exc:  # no rest for it: the internet can be back any moment
                unreachable.add(provider.base_url)
                errors.append(exc)
            except Unavailable as exc:
                provider.cooldown_until = time.monotonic() + exc.retry_after
                errors.append(exc)
            except Blocked as exc:
                errors.append(exc)
            except (LLMError, httpx.HTTPError) as exc:
                provider.cooldown_until = time.monotonic() + 15
                errors.append(exc if isinstance(exc, LLMError) else LLMError(
                    f"{provider.name} ({provider.model}): no connection: {type(exc).__name__} {exc}"))
            log.warning("model failed, trying next: %s", errors[-1])
        failed = AllFailed(errors)
        if failed.offline:
            self._offline_until = time.monotonic() + OFFLINE_SECONDS
        raise failed

    async def aclose(self) -> None:
        await self.client.aclose()
