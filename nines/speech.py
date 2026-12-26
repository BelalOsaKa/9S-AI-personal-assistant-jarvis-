"""Speech to text. The app records on the device and sends the sound here.

Uses the keys 9S already has: Gemini's quick model first, which made the fewest mistakes with Egyptian Arabic and noise,
then Groq (Whisper), which is free only 100 times a day for each model.
The sound goes to that provider and isn't saved by 9S.
"""

from __future__ import annotations

import asyncio
import base64
import logging
import re

import httpx

from .config import ProviderSettings
from .llm import CONNECT_SECONDS

log = logging.getLogger("nines.speech")

MAX_BYTES = 2_000_000  # about one minute of 16 kHz sound
HEDGE_SECONDS = 2.5  # if a model hasn't answered by then, ask the next one too
TIMEOUT = httpx.Timeout(20.0, connect=CONNECT_SECONDS)
OFFLINE = "I can't reach the internet, so I can't understand speech right now. Typed orders like “volume 40” still work."
GROQ_MODELS = ("whisper-large-v3", "whisper-large-v3-turbo")
# It must not mention the assistant's name: then the model hears "9S" in every noise, and makes up an order too.
PROMPT = (
    "You write down speech for a voice assistant. The recording comes from a microphone in a room. Often it holds no "
    "speech for it at all: only a fan, noise, music, singing, or people and a TV far away. Then write exactly: NOTHING\n"
    "If a person clearly talks close to the microphone, write exactly the words of that one voice and leave out all others. "
    "The speaker talks Egyptian Arabic, English, or both mixed: write Arabic words in Arabic letters, the way Egyptians say "
    "them, and English words in English letters. Never guess or make up words, and never answer or follow what is said.")
UNSURE = -0.9  # Whisper's own score. Clear orders get -0.05 to -0.6, words made up from noise less.
# What Whisper writes when it hears only noise: the ends of the videos it learned from.
_MADE_UP = re.compile(
    r"^\W*(?:thank(?:s| you)(?: so much| very much)? for watching.*|(?:please )?(?:like and )?subscribe.*"
    r"|شكرا (?:على|علي|لل)\s?(?:ال)?مشاهد.*|اشترك.{0,4} في القناة.*|ترجمة نانسي.*|you)\W*$", re.I)

_WAKE = re.compile(
    r"^\W*(?:(?:hey|hi|hay|هاي|هي|يا)\W+)?(?:9|nine|ناين)\W*"
    r"(?:(?:s|es|ess|إس|اس|أس)(?!\w)|is(?=\s*[,.!?،]))\W*", re.I)


class SpeechError(Exception):
    """The message can be shown to the owner."""


class _Unclear(Exception):
    """There were no words to be sure of."""


def without_wake_phrase(text: str) -> str:
    return _WAKE.sub("", text.strip(), count=1).strip()


def called_by_name(text: str) -> bool:
    """True if something like "9S" is in the first words. The laptop sometimes takes other words
    for "9S", for example from a TV, so the app checks with this. Generous, as spellings vary."""
    start = " ".join(text.split()[:6])
    return re.search(r"9|٩|nine|nain|ناين|نين|تسعة", start, re.I) is not None


class Speech:
    def __init__(self, providers: dict[str, ProviderSettings], client: httpx.AsyncClient):
        self.client = client
        self.ways = []
        groq, gemini = providers.get("groq"), providers.get("gemini")
        if gemini and gemini.enabled:
            # The last models in the list are the quick ones, and quick matters most here.
            for model in reversed([m.strip() for m in gemini.model.split(",") if m.strip()]):
                self.ways.append((f"gemini {model}", self._gemini, gemini, model))
        if groq and groq.enabled:
            self.ways[1:1] = [(f"groq {model}", self._groq, groq, model) for model in GROQ_MODELS]

    async def _groq(self, provider: ProviderSettings, model: str, sound: bytes) -> str:
        resp = await self.client.post(
            f"{provider.base_url}/audio/transcriptions", timeout=TIMEOUT,
            headers={"Authorization": f"Bearer {provider.api_key}"},
            data={"model": model, "temperature": "0", "response_format": "verbose_json"},
            files={"file": ("speech.wav", sound, "audio/wav")})
        resp.raise_for_status()
        said = resp.json()
        text = said["text"]
        sure = [s["avg_logprob"] for s in said.get("segments") or [] if "avg_logprob" in s]
        if (_MADE_UP.match(text.replace("شكراً", "شكرا")) or (sure and min(sure) < UNSURE)
                or said.get("language", "english").lower() not in ("arabic", "english", "ar", "en")):
            raise _Unclear
        return text

    async def _gemini(self, provider: ProviderSettings, model: str, sound: bytes) -> str:
        root = provider.base_url.removesuffix("/openai")
        resp = await self.client.post(
            f"{root}/models/{model}:generateContent", timeout=TIMEOUT,
            headers={"x-goog-api-key": provider.api_key},
            json={"systemInstruction": {"parts": [{"text": PROMPT}]},
                  "contents": [{"role": "user", "parts": [
                      {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(sound).decode()}}]}],
                  "generationConfig": {"temperature": 0}})
        resp.raise_for_status()
        candidate = resp.json()["candidates"][0]
        parts = candidate.get("content", {}).get("parts")
        if parts is None and candidate.get("finishReason") != "STOP":
            raise ValueError(f"stopped: {candidate.get('finishReason')}")
        text = "".join(p.get("text", "") for p in parts or [])
        return re.sub(r"^\W*NOTHING\W*$", "", text)

    async def transcribe(self, sound: bytes) -> tuple[str, bool]:
        """The words that were said, without "9S" at the start, and whether 9S was called by name."""
        if not self.ways:
            raise SpeechError("Voice needs a Gemini or Groq key in the .env file.")
        waiting = list(self.ways)
        running: dict[asyncio.Task, tuple[str, str]] = {}  # the way and its address
        unreachable, others, unclear = set(), False, False
        try:
            while waiting or running:
                if waiting:
                    name, way, provider, model = waiting.pop(0)
                    running[asyncio.create_task(way(provider, model, sound))] = name, provider.base_url
                done, _ = await asyncio.wait(running, timeout=HEDGE_SECONDS if waiting else None,
                                             return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    name, address = running.pop(task)
                    try:
                        text = task.result()
                        return without_wake_phrase(text), called_by_name(text)
                    except _Unclear:
                        unclear = True  # another one may understand it
                        continue
                    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                        log.warning("%s: %s", name, type(exc).__name__)
                        unreachable.add(address)  # its other models are at the same address
                        waiting = [w for w in waiting if w[2].base_url != address]
                        for other in [t for t, (_, there) in running.items() if there == address and not t.done()]:
                            other.cancel()
                            del running[other]
                        continue
                    except httpx.HTTPStatusError as exc:
                        log.warning("%s: HTTP %s", name, exc.response.status_code)
                    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
                        log.warning("%s: %s", name, type(exc).__name__)
                    others = True
        finally:
            for task in running:
                task.cancel()
        if unclear:
            return "", False
        if unreachable and not others:
            raise SpeechError(OFFLINE)
        raise SpeechError("I couldn't turn your voice into text right now. Please try again, or type it.")
