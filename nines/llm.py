"""Talks to free AI providers and falls back to the next one when one fails.

Every provider here speaks the same "OpenAI-compatible" chat API, so one
small client covers Gemini, Groq, Cerebras, OpenRouter and Ollama.
"""

from __future__ import annotations

import asyncio
import itertools
import json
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
STEADY = {"cerebras": 0.3}  # the temperature. At the usual one, Qwen's Arabic has far more wrong words
LAST = ("openrouter", "ollama")  # any free model, and a small one on this computer: only if no other quick one answers
SLOW_SECONDS = 20  # give up on a stuck model after this long, if another one can answer
SLOW_SPOKEN_SECONDS = 7  # the same when someone is waiting to hear the answer
SLOW_PICTURE_SECONDS = 15  # pictures take longer to understand
SLOW_THINKING_SECONDS = 35  # and so does thinking first
SLOW_THINKING_SPOKEN_SECONDS = 14
THINKS = {"gemini"}  # providers whose quick models only think first when they are asked to; the others always do
CAN_SEE = {"gemini", "openrouter", "claude"}  # providers whose models understand pictures
REST_SECONDS = 600  # how long to skip a model that is overloaded or gone
SLOW_REST_SECONDS = 60  # when another model was quicker; three times longer every time it happens again

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)
_TOOL_TEXT = re.compile(r"<tool_call>.*?(?:</tool_call>|\Z)|<function=\w+>.*?(?:</function>|\Z)", re.S)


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


class TooBig(LLMError):
    """This message is longer than the free limit of this model for one minute."""


class AllFailed(LLMError):
    """No model answered. `reason` is short enough to show in the chat; the log has the rest."""

    def __init__(self, errors: list[LLMError]):
        super().__init__("All AI providers failed: " + " | ".join(map(str, errors)))
        # The owner's own computer (Ollama, Claude Code) says nothing about the internet.
        away = [e for e in errors if not str(e).startswith(("ollama", "claude"))]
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
    # Small models sometimes write a tool request into the answer, as text. Nobody should see or hear that.
    return _TOOL_TEXT.sub("", _THINK.sub("", text or "")).strip()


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


def _refused_calls(resp: httpx.Response, tools: list[dict] | None) -> list[dict]:
    """Groq refuses an answer of its own models when, for example, a value in it is null. It sends along what the
    model wanted to do, and that is nearly always right. So it isn't asked again."""
    names = {t["function"]["name"] for t in tools or []}
    try:
        wanted = json.loads(resp.json()["error"]["failed_generation"])
        calls = []
        for n, call in enumerate(wanted if isinstance(wanted, list) else [wanted]):
            args = call["arguments"]
            args = json.loads(args) if isinstance(args, str) else args
            if call["name"] not in names:
                return []
            args = {k: v for k, v in args.items() if v is not None}
            calls.append({"id": f"call_{n}", "type": "function",
                          "function": {"name": call["name"], "arguments": json.dumps(args, ensure_ascii=False)}})
        return calls
    except (ValueError, KeyError, TypeError, AttributeError):
        return []


class Provider:
    """One model at one provider."""

    patient = False  # True: no other model is asked while this one thinks

    def __init__(self, settings: ProviderSettings, model: str):
        self.name = settings.name
        self.base_url = settings.base_url
        self.api_key = settings.api_key
        self.model = model
        self.enabled = settings.enabled
        self.cooldown_until = 0.0
        self.slow = 0  # how often in a row another model had to help out
        self.can_think = settings.name in THINKS
        self.too_big = 0  # a request of this length was refused; 0 = none yet

    @property
    def ready(self) -> bool:
        return self.enabled and time.monotonic() >= self.cooldown_until

    async def chat(self, client: httpx.AsyncClient, messages: list[dict],
                   tools: list[dict] | None, timeout: float, think: bool = False) -> Reply:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: dict = {"model": self.model, "messages": _adapt(messages, self.name == "gemini")}
        if tools:
            payload["tools"] = tools
        if self.name in STEADY:
            payload["temperature"] = STEADY[self.name]
        if think and self.can_think:
            payload["reasoning_effort"] = "high"
        label = f"{self.name} ({self.model})"
        size = len(str(payload))
        if self.too_big and size >= self.too_big:
            raise TooBig(f"{label}: this is too long for its free limit")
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
            seconds = float(wait.group(1)) if wait else 60.0
            if "PerDay" in resp.text:  # Gemini says "try again in 20 seconds" even when the whole day is used up
                seconds = max(seconds, REST_SECONDS)
            raise Unavailable(f"{label}: free limit reached", seconds)
        if resp.status_code == 400 and "reasoning_effort" in payload and re.search(r"reasoning|thinking", resp.text, re.I):
            self.can_think = False  # this model doesn't know that setting
            return await self.chat(client, messages, tools, timeout)
        if resp.status_code == 413:
            self.too_big = size
            raise TooBig(f"{label}: this is too long for its free limit")
        if resp.status_code == 400 and (calls := _refused_calls(resp, tools)):
            log.info("%s: repaired a refused tool call", label)
            return Reply("", calls, self.name, self.model)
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

    A provider can have several models, smartest first and quickest last. The smart modes start with the first of them, and
    the quick modes with the last one of every provider.
    """

    def __init__(self, providers: dict[str, ProviderSettings], smart_order: list[str],
                 fast_order: list[str], client: httpx.AsyncClient | None = None):
        from .claude_code import ClaudeCode

        self.providers = {
            name: [(ClaudeCode if name == "claude" else Provider)(s, m.strip()) for m in s.model.split(",") if m.strip()]
            for name, s in providers.items()}
        # Claude shares its limits with the owner's own work, so only the "hard" questions go there.
        smart_order, fast_order = ([n for n in order if n != "claude"] for order in (smart_order, fast_order))
        checking = [n for n in ("groq", "cerebras") if n in smart_order]  # a second look at what Google's model said
        self.orders = {"smart": smart_order, "fast": fast_order, "hard": ["claude", *smart_order],
                       "check": [*checking, *(n for n in smart_order if n not in checking)]}
        # Orders for the laptop: the quickest model that is good with tools and has room for many requests a minute,
        # then the usual quick ones, starting with another provider.
        self.laptop = self.providers.get("cerebras", [])[-1:]
        # Spoken Egyptian. Of the quick free models, Google's small ones write it best by far, the last one above all.
        small = [p for p in reversed(self.providers.get("gemini", [])) if "lite" in p.model]
        self.arabic = small[:2] or self.providers.get("gemini", [])[-1:]
        self.client = client or httpx.AsyncClient()
        self.redactor = Redactor()
        self._offline_until = 0.0

    @property
    def offline(self) -> bool:
        """There was no internet a moment ago."""
        return time.monotonic() < self._offline_until

    def available(self) -> list[str]:
        return [n for n, models in self.providers.items() if any(p.enabled for p in models)]

    def _in_order(self, mode: str, arabic: bool) -> list[Provider]:
        if mode not in ("fast", "laptop"):  # the smartest, then the quickest: whoever had to wait for a busy one doesn't wait twice
            return [p for name in self.orders.get(mode, self.orders["smart"]) for models in [self.providers.get(name, [])]
                    for p in [*models[:1], *models[:0:-1][:1], *models[1:-1]]]
        names = self.orders["fast"]
        quickest = itertools.zip_longest(*(self.providers.get(n, [])[::-1] for n in names if n not in LAST))
        models = [p for row in quickest for p in row if p] + [p for n in names if n in LAST for p in self.providers.get(n, [])[::-1]]
        first = [*(self.arabic if arabic else []), *(self.laptop if mode == "laptop" else [])]
        return [*first, *(p for p in models if p not in first)]

    async def chat(self, messages: list[dict], tools: list[dict] | None = None,
                   mode: str = "smart", spoken: bool = False, hurry: float = 0.0, think: bool = False,
                   arabic: bool = False) -> Reply:
        """|hurry|: someone is waiting. If a model hasn't answered after so many seconds, the next one is asked
        too, later a third, and the first answer counts. 0 = one after the other, which saves the free limits.
        |think|: a hard question, so the quick models think before they answer.
        |arabic|: the owner speaks Arabic, so the quick model that writes it best comes first."""
        models = [p for p in self._in_order(mode, arabic)
                  if p.enabled and (p.ready or p.name != "claude")]  # what is left of the limit is the owner's, even if all others fail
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
        if think:
            slow = SLOW_THINKING_SPOKEN_SECONDS if spoken else SLOW_THINKING_SECONDS
        else:
            slow = SLOW_SECONDS if not spoken else SLOW_PICTURE_SECONDS if picture else SLOW_SPOKEN_SECONDS
        empty: Reply | None = None
        errors: list[LLMError] = []
        unreachable: set[str] = set()
        waiting = list(models)
        running: dict[asyncio.Task, tuple[Provider, float]] = {}

        def ask_next(ready: bool = False) -> bool:
            """Start asking the next model. |ready|: only one that isn't resting, to help a slow one."""
            while waiting:
                n = 0
                if ready:
                    able = [k for k, p in enumerate(waiting) if p.ready]
                    if not able:
                        return False
                    busy = {p.name for p, _ in running.values()} if mode in ("fast", "laptop") else set()
                    n = next((k for k in able if waiting[k].name not in busy), able[0])  # one company is often slow with all its models
                provider = waiting.pop(n)
                if provider.base_url in unreachable:
                    continue
                timeout = 180.0 if provider.name == "ollama" else 90.0 if provider.patient or not waiting else slow
                more = {"think": True} if think and provider.name in THINKS else {}
                task = asyncio.create_task(provider.chat(self.client, messages, tools, timeout, **more))
                running[task] = provider, time.monotonic()
                return True
            return False

        try:
            ask_next()
            while running:
                alone = len(running) > 2 or any(p.patient for p, _ in running.values())
                done, _ = await asyncio.wait(running, timeout=hurry if hurry and not alone else None,
                                             return_when=asyncio.FIRST_COMPLETED)
                if not done:
                    if not ask_next(ready=True):  # nobody to help, so wait for this one
                        hurry = 0.0
                    continue
                for task in sorted(done, key=lambda t: running[t][1]):  # if both are there, the one that was asked first
                    provider, started = running.pop(task)
                    try:
                        reply = task.result()
                    except NoConnection as exc:  # no rest for it: the internet can be back any moment
                        unreachable.add(provider.base_url)
                        errors.append(exc)
                    except Unavailable as exc:
                        provider.cooldown_until = time.monotonic() + exc.retry_after
                        errors.append(exc)
                    except (Blocked, TooBig) as exc:  # only about this message, so no rest
                        errors.append(exc)
                    except (LLMError, httpx.HTTPError) as exc:
                        provider.cooldown_until = time.monotonic() + 15
                        errors.append(exc if isinstance(exc, LLMError) else LLMError(
                            f"{provider.name} ({provider.model}): no connection: {type(exc).__name__} {exc}"))
                    else:
                        self._offline_until, provider.slow = 0.0, 0
                        if not reply.content and not reply.tool_calls:  # it happens; another one usually has an answer
                            empty = empty or reply
                            log.warning("%s (%s) gave an empty answer, trying next", provider.name, provider.model)
                            continue
                        for late, asked in running.values():
                            if asked <= started:  # this one was helped out, so the next step doesn't wait for it again
                                late.cooldown_until = time.monotonic() + min(SLOW_REST_SECONDS * 3 ** late.slow, REST_SECONDS)
                                late.slow += 1
                        return reply
                    log.warning("model failed, trying next: %s", errors[-1])
                if not running:
                    ask_next()
        finally:
            for task in running:
                task.cancel()
        if empty:
            return empty
        failed = AllFailed(errors)
        if failed.offline:
            self._offline_until = time.monotonic() + OFFLINE_SECONDS
        raise failed

    async def aclose(self) -> None:
        await self.client.aclose()
