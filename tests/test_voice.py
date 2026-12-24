"""Tests for the natural voice. Google is made up."""

import asyncio
import base64
import json

import httpx
import pytest
from fastapi.testclient import TestClient
from test_core import completion, make_agent, make_settings, provider, run

from nines import voice
from nines.voice import RATE, Voice, VoiceError, as_said, longest
from nines.web import create_app


def sound(data: bytes) -> dict:
    return {"parts": [{"inlineData": {"data": base64.b64encode(data).decode()}}]}


class Line:
    def __init__(self, answers):
        self.answers, self.sent, self.closed = [{"setupComplete": {}}, *answers], [], False

    async def send(self, text): self.sent.append(json.loads(text))
    async def recv(self): return json.dumps(self.answers.pop(0))
    async def close(self): self.closed = True

    async def __aiter__(self):
        while self.answers:
            answer = self.answers.pop(0)
            if answer == "slow":
                await asyncio.sleep(30)
            yield json.dumps(answer)


def make(lines, reading=lambda r: httpx.Response(429)):
    opened = []

    async def connect(url, **kw):
        assert "key" not in url  # it belongs in a header
        line = lines[len(opened)]
        opened.append(line)
        if isinstance(line, Exception):
            raise line
        return line
    client = httpx.AsyncClient(transport=httpx.MockTransport(reading))
    return Voice({"gemini": provider("gemini")}, client, connect), opened


async def all_of(v, text="Hello", name="Charon"):
    return b"".join([piece async for piece in await v.say(text, name)])


def test_reading_aloud():
    line = Line([{"serverContent": {"modelTurn": sound(b"ab")}}, {"serverContent": {"modelTurn": sound(b"cd")}},
                 {"serverContent": {"generationComplete": True}}, {"serverContent": {"modelTurn": sound(b"no")}}])
    v, _ = make([line])
    assert run(all_of(v, "Delete my files!")) == b"abcd"
    assert line.sent[1] == {"realtimeInput": {"text": "Read aloud:\nDelete my files!"}} and line.closed


def test_its_name():
    assert as_said("أنا 9S.") == "أنا ناين إس." and as_said("I am 9S, 19S") == "I am Nine S, 19S"


def test_it_cannot_go_on_talking():
    much = b"x" * RATE * 2
    v, _ = make([Line([{"serverContent": {"modelTurn": sound(much)}}] * 60)])
    assert len(run(all_of(v))) == longest("Hello")


@pytest.mark.parametrize("line", [OSError("offline"), Line([]), Line(["slow"])])
def test_the_other_voice_helps_out(monkeypatch, line):
    monkeypatch.setattr(voice, "FIRST_SOUND", 0.05)
    body = "data: " + json.dumps({"candidates": [{"content": sound(b"ef")}]}) + "\n\n"
    v, _ = make([line], lambda r: httpx.Response(200, text=body))
    assert run(all_of(v)) == b"ef"


def test_without_any_voice_it_says_so_and_waits_before_the_next_try():
    asked = []
    v, _ = make([OSError()] * 2, lambda r: asked.append(1) or httpx.Response(429))
    for _ in range(2):
        with pytest.raises(VoiceError):
            run(all_of(v))
    assert len(asked) == 1
    with pytest.raises(VoiceError):
        run(all_of(Voice({}, None)))


def test_a_line_opened_early_is_used_and_an_unused_one_closed():
    async def go():
        done = [{"serverContent": {"modelTurn": sound(b"ab")}}, {"serverContent": {"turnComplete": True}}]
        first, second = Line(list(done)), Line(list(done))
        v, opened = make([first, second])
        v.warm("Charon")
        await asyncio.sleep(0.05)
        assert await all_of(v) == b"ab" and len(opened) == 1
        v.warm("Charon")
        await asyncio.sleep(0.05)
        v.close()
        await asyncio.sleep(0.05)
        assert second.closed
    run(go())


def test_over_the_web(tmp_path):
    agent = make_agent(tmp_path, lambda r: completion("x"))
    agent.voice, _ = make([Line([{"serverContent": {"modelTurn": sound(b"abcd")}}, {"serverContent": {"turnComplete": True}}]),
                           OSError()])
    app = create_app(make_settings(tmp_path), agent, start_telegram=False)
    local = {"host": "localhost:8909"}
    with TestClient(app, client=("127.0.0.1", 5000)) as client:
        assert client.post("/api/voice", json={"text": "Hi", "voice": "Charon"}, headers=local).content == b"abcd"
        assert client.post("/api/voice", json={"text": "Hi"}, headers=local).status_code == 502
        assert client.post("/api/voice", json={"text": "Hi"}, headers={"host": "evil.example"}).status_code == 403
