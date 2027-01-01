"""Tests for speech to text. The providers are faked."""

import asyncio
import json
import re
import time

import httpx
import pytest
from fastapi.testclient import TestClient
from test_core import completion, make_agent, provider, run

from nines import speech
from nines.llm import Reply
from nines.speech import Speech, SpeechError, called_by_name, without_wake_phrase
from nines.web import create_app

WAV = b"RIFF" + b"\0" * 2000


def heard(text):
    return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]})


def make_speech(handler, *names):
    providers = {n: provider(n) for n in names}
    if "gemini" in providers:
        providers["gemini"].model = "smart,quick"
        providers["gemini"].base_url = "https://gemini.test/v1beta/openai"
    return Speech(providers, httpx.AsyncClient(transport=httpx.MockTransport(handler)))


@pytest.mark.parametrize("text, rest", [
    ("Hey 9S, what time is it?", "what time is it?"), ("Hey nine S", ""), ("hi 9 S. Open it", "Open it"),
    ("هاي ناين إس، فكرني بكرة", "فكرني بكرة"), ("يا 9S افتح الملف", "افتح الملف"),
    ("9S, what time is it?", "what time is it?"), ("Nine S.", ""),
    ("ناين إس افتح الملف", "افتح الملف"), ("Nine is, open it", "open it"), ("Nine is enough", "Nine is enough"),
    ("9 seconds left", "9 seconds left"), ("Hey 9 students are here", "Hey 9 students are here"), ("What is a 9S?", "What is a 9S?")])
def test_wake_phrase_is_removed(text, rest):
    assert without_wake_phrase(text) == rest


@pytest.mark.parametrize("text, named", [
    ("9S, open it", True), ("Okay, nine S stop", True), ("ناين إس افتح", True), ("And now the weather", False),
    ("الأخبار النهاردة", False), ("we will talk about this again at 9", False), ("", False)])
def test_called_by_name(text, named):
    assert called_by_name(text) is named


def test_quickest_gemini_model_first_then_the_others():
    asked = []

    def handler(request):
        asked.append(request.url.path)
        return heard("أهلا") if "smart" in request.url.path else httpx.Response(503)

    assert run(make_speech(handler, "gemini").transcribe(WAV)) == ("أهلا", False)
    assert asked == ["/v1beta/models/gemini-transcribe-1:generateContent", "/v1beta/models/quick:generateContent", "/v1beta/models/smart:generateContent"]


def test_groq_helps_out():
    asked = []

    def handler(request):
        asked.append(request.url.path)
        return httpx.Response(200, json={"text": " hello"}) if "audio" in request.url.path else httpx.Response(429)

    assert run(make_speech(handler, "gemini", "groq").transcribe(WAV)) == ("hello", False)
    assert "transcribe" in asked[0] and "quick" in asked[1] and len(asked) == 3


def test_the_instruction_does_not_mention_the_name():
    """With it, the model wrote "9S, turn on the lights" for the sound of a fan."""
    assert not re.search(r"9|nine", speech.PROMPT, re.I)


@pytest.mark.parametrize("said", [
    {"text": "Thank you for watching."}, {"text": "شكراً على المشاهدة"}, {"text": "اشتركوا في القناة"},
    {"text": "Colossos", "language": "Portuguese"}, {"text": "أبوه", "language": "Arabic", "segments": [{"avg_logprob": -1.2}]}])
def test_words_made_up_from_noise_are_dropped(said):
    s = make_speech(lambda r: httpx.Response(200, json=said), "groq")
    assert run(s.transcribe(WAV)) == ("", False)


def test_thanks_and_unsure_words_that_another_model_understands():
    clear = {"text": "Thank you", "language": "English", "segments": [{"avg_logprob": -0.3}]}
    assert run(make_speech(lambda r: httpx.Response(200, json=clear), "groq").transcribe(WAV)) == ("Thank you", False)

    def handler(request):
        if "audio" in request.url.path:
            return httpx.Response(200, json={"text": "you"})
        return heard("افتح الوورد") if "smart" in request.url.path else httpx.Response(503)

    assert run(make_speech(handler, "gemini", "groq").transcribe(WAV)) == ("افتح الوورد", False)
    assert run(make_speech(lambda r: httpx.Response(503) if "transcribe" in r.url.path else heard("NOTHING\n"), "gemini").transcribe(WAV)) == ("", False)


def test_a_slow_model_gets_competition(monkeypatch):
    monkeypatch.setattr(speech, "HEDGE_SECONDS", 0.05)

    async def handler(request):
        if "quick" in request.url.path:
            await asyncio.sleep(5)
        return heard("done")

    async def timed():
        return await asyncio.wait_for(make_speech(handler, "gemini").transcribe(WAV), 2)

    assert run(timed()) == ("done", False)


def test_silence_failure_and_missing_key():
    assert run(make_speech(lambda r: httpx.Response(200, json={"candidates": [{"finishReason": "STOP"}]}),
                           "gemini").transcribe(WAV)) == ("", False)
    with pytest.raises(SpeechError, match="type it"):
        run(make_speech(lambda r: httpx.Response(500), "gemini").transcribe(WAV))
    with pytest.raises(SpeechError, match="key"):
        run(make_speech(lambda r: httpx.Response(500)).transcribe(WAV))


def test_speech_endpoint(tmp_path):
    agent = make_agent(tmp_path, lambda r: httpx.Response(200, json={"text": "Hey 9S, hello"}))
    with TestClient(create_app(agent.settings, agent=agent, start_telegram=False), base_url="http://localhost",
                    client=("127.0.0.1", 5000)) as client:
        assert client.post("/api/speech", content=WAV).json() == {"text": "hello", "named": True}
        assert client.post("/api/speech", content=b"hello").status_code == 400
        assert client.post("/api/speech", content=WAV + b"\0" * speech.MAX_BYTES).status_code == 413
    with TestClient(create_app(agent.settings, agent=agent, start_telegram=False), base_url="http://localhost",
                    client=("10.0.0.9", 5000)) as client:
        assert client.post("/api/speech", content=WAV).status_code == 403


@pytest.mark.parametrize("text, spoken, mode", [
    ("hello", True, "fast"), ("hello", False, "smart"), ("/smart hello", True, "hard"), ("/fast hello", False, "fast")])
def test_talking_uses_the_quick_models(tmp_path, text, spoken, mode):
    agent = make_agent(tmp_path, None)
    used = []

    async def chat(messages, tools=None, mode="smart", spoken=False, hurry=0.0, think=False):
        used.append(mode)
        return Reply("hi", [], "test", "test")

    agent.router.chat = chat
    run(agent.reply(text, spoken=spoken))
    assert used == [mode]


def test_spoken_messages_get_short_answers_but_the_hint_is_not_saved(tmp_path):
    requests = []

    def handler(request):
        requests.append(json.loads(request.content)["messages"])
        return completion("ok")

    agent = make_agent(tmp_path, handler)
    run(agent.reply("hello", spoken=True))
    run(agent.reply("hello"))
    assert "read aloud" in requests[0][-1]["content"] and "read aloud" not in str(requests[1])
    assert agent.memory.recent("main")[0]["content"] == "hello"


def test_news_feed_is_read():
    from nines.tools import read_news
    item = "<item><title>A</title><link>https://example.com</link><pubDate>Mon, 21 Dec 2026</pubDate></item>"
    assert read_news(f"<rss><channel>{item * 3}</channel></rss>".encode(), 2) == [
        {"title": "A", "href": "https://example.com", "body": "News from Mon, 21 Dec 2026"}] * 2


def test_a_stuck_search_engine_does_not_hold_up_the_answer(tmp_path, monkeypatch):
    class Engines:
        def __init__(self, **kw):
            pass

        def text(self, query, max_results, backend):
            if backend == "bing":
                time.sleep(0.6)
            if backend == "yahoo":
                raise RuntimeError("blocked")
            return [{"title": backend, "href": "https://example.com", "body": ""}]

    monkeypatch.setattr("ddgs.DDGS", Engines)
    monkeypatch.setattr("nines.tools.SEARCH_HEDGE", 0.05)
    monkeypatch.setattr("nines.tools.SEARCH_BACKENDS", ("bing", "yahoo", "duckduckgo"))
    agent = make_agent(tmp_path, None)
    began = time.monotonic()
    agent.tools.client = httpx.AsyncClient(transport=httpx.MockTransport(lambda request: httpx.Response(503)))
    assert "duckduckgo" in run_quickly(agent.tools.web_search("x"))
    assert time.monotonic() - began < 0.5


def run_quickly(job):
    """Like run, but doesn't wait for abandoned threads."""
    loop = asyncio.new_event_loop()
    return loop.run_until_complete(job)


def test_without_internet_it_gives_up_at_once():
    asked = []

    def handler(request):
        asked.append(request)
        raise httpx.ConnectTimeout("offline")
    with pytest.raises(SpeechError, match="can't reach the internet"):
        run(make_speech(handler, "gemini").transcribe(WAV))
    assert len(asked) == 1  # the other models are at the same address


def test_one_provider_away_is_not_offline():
    def handler(request):
        if "groq" in str(request.url):
            raise httpx.ConnectError("away")
        return httpx.Response(500)
    with pytest.raises(SpeechError, match="right now"):
        run(make_speech(handler, "groq", "gemini").transcribe(WAV))


def test_the_speech_model_comes_first_and_gets_names(tmp_path):
    asked = []

    def handler(request):
        asked.append((request.url.path, json.loads(request.content)))
        return heard("افتح الـ Arduino IDE.")

    s = make_speech(handler, "gemini", "groq")
    s.names = lambda: ["Arduino  IDE", "9S", "x", "وضع المذاكرة"]
    assert run(s.transcribe(WAV)) == ("افتح الـ Arduino IDE.", False)
    (path, body), = asked
    hints = body["generationConfig"]["audioTranscriptionConfig"]
    assert path.endswith("gemini-transcribe-1:generateContent") and "ar-EG" in hints["languageCodes"] and "systemInstruction" not in body
    assert {"Arduino IDE", "وضع المذاكرة", "واتساب"} <= set(hints["customVocabulary"]) and not {"9S", "x"} & set(hints["customVocabulary"])


def test_broken_hints_do_not_matter():
    s = make_speech(lambda r: heard("أهلا"), "gemini")
    s.names = lambda: 1 / 0
    assert run(s.transcribe(WAV)) == ("أهلا", False)


def test_a_used_up_model_rests():
    asked = []

    def handler(request):
        asked.append(request.url.path.split("/")[-1].split(":")[0])
        return httpx.Response(429, json={"quotaId": "RequestsPerDay"}) if "transcribe" in request.url.path else heard("أهلا")

    s = make_speech(handler, "gemini")
    assert [run(s.transcribe(WAV))[0] for _ in range(3)] == ["أهلا"] * 3
    assert asked == ["gemini-transcribe-1", "quick", "quick", "quick"]


def test_names_come_from_what_9s_knows(tmp_path):
    agent = make_agent(tmp_path, lambda r: heard(""))
    agent.memory.add_fact("Studies at E-JUST with Mostafa", "studies", "test")
    agent.memory.add_fact("بيشتغل على ESP32 كل يوم", "work", "test")
    agent.tools.routines.save("وضع المذاكرة", [{"do": "volume", "what": "20"}])
    names = agent._names()
    assert {"E-JUST", "Mostafa", "ESP32", "وضع المذاكرة"} <= set(names) and "Studies" not in names
