"""Tests for 9S's core. They use fake AI providers, so no API keys are needed."""

import asyncio
import json
import time
from pathlib import Path

import httpx
from fastapi.testclient import TestClient

from nines.agent import Agent
from nines.config import ProviderSettings, Settings
from nines.llm import Router, _adapt
from nines.memory import Memory
from nines.persona import detect_language
from nines.telegram_bot import split_message
from nines.tools import Toolbox, _is_public_host
from nines.web import create_app


def run(coro):
    return asyncio.run(coro)


def provider(name, enabled=True):
    return ProviderSettings(name, f"https://{name}.test/v1", "key", f"{name}-model", enabled)


def completion(content="", tool_calls=None):
    msg = {"role": "assistant", "content": content}
    if tool_calls:
        msg["tool_calls"] = tool_calls
    return httpx.Response(200, json={"choices": [{"message": msg}]})


def make_settings(tmp_path: Path, **kw) -> Settings:
    return Settings(
        providers={"gemini": provider("gemini"), "groq": provider("groq")},
        smart_order=["gemini", "groq"], fast_order=["groq", "gemini"],
        timezone="Africa/Cairo", data_dir=tmp_path, **kw)


def make_agent(tmp_path, handler, **kw):
    settings = make_settings(tmp_path, **kw)
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    router = Router(settings.providers, settings.smart_order, settings.fast_order, client=client)
    memory = Memory(tmp_path / "9s.db")
    return Agent(settings, router, memory, Toolbox(memory, settings.timezone))


# ---------- memory ----------

def test_memory_facts_and_arabic_search(tmp_path):
    mem = Memory(tmp_path / "m.db")
    fid = mem.add_fact("امتحان الفيزياء يوم الأحد")
    assert mem.add_fact("امتحان الفيزياء يوم الأحد") == fid  # no duplicates
    mem.add_fact("Likes coffee without sugar")
    # Search with diacritics still finds the plain text.
    assert [f["id"] for f in mem.search_facts("الفِيزْيَاء")] == [fid]
    assert mem.search_facts("coffee")[0]["text"] == "Likes coffee without sugar"
    assert mem.delete_fact(fid) and not mem.search_facts("الفيزياء")


def test_memory_reset_keeps_history_searchable(tmp_path):
    mem = Memory(tmp_path / "m.db")
    mem.add_message("main", "user", "my project is called Atlas")
    assert len(mem.recent("main")) == 1
    mem.reset("main")
    assert mem.recent("main") == []
    assert mem.search_messages("Atlas")[0]["content"] == "my project is called Atlas"
    assert mem.search_messages("!!!") == []  # punctuation-only query is safe


# ---------- router ----------

def test_router_falls_back_when_rate_limited(tmp_path):
    calls = []

    def handler(request):
        calls.append(request.url.host)
        if request.url.host == "gemini.test":
            return httpx.Response(429, headers={"retry-after": "30"})
        return completion("hello from groq")

    settings = make_settings(tmp_path)
    router = Router(settings.providers, settings.smart_order, settings.fast_order,
                    client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    reply = run(router.chat([{"role": "user", "content": "hi"}]))
    assert reply.provider == "groq" and reply.content == "hello from groq"
    # Gemini is now cooling down, so the next call goes straight to Groq.
    run(router.chat([{"role": "user", "content": "hi"}]))
    assert calls == ["gemini.test", "groq.test", "groq.test"]


def test_router_fast_mode_order_and_no_keys(tmp_path):
    def handler(request):
        return completion(f"<think>hmm</think>answer from {request.url.host}")

    settings = make_settings(tmp_path)
    router = Router(settings.providers, settings.smart_order, settings.fast_order,
                    client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    reply = run(router.chat([{"role": "user", "content": "hi"}], mode="fast"))
    assert reply.content == "answer from groq.test"  # thinking tags removed

    empty = Router({"gemini": provider("gemini", enabled=False)}, ["gemini"], ["gemini"],
                   client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    try:
        run(empty.chat([{"role": "user", "content": "hi"}]))
        raise AssertionError("expected an error")
    except Exception as exc:
        assert "No AI provider" in str(exc)


def test_overloaded_model_falls_back_to_the_next_model_and_rests(tmp_path):
    used = []

    def handler(request):
        model = json.loads(request.content)["model"]
        used.append(model)
        return httpx.Response(503, text="overloaded") if model == "big" else completion("hi")

    one = ProviderSettings("gemini", "https://gemini.test/v1", "key", "big, small", True)
    router = Router({"gemini": one}, ["gemini"], ["gemini"],
                    client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    ask = [{"role": "user", "content": "hi"}]
    assert run(router.chat(ask)).model == "small"
    run(router.chat(ask))
    assert used == ["big", "small", "small"]


def test_resting_models_are_tried_rather_than_giving_up(tmp_path):
    replies = [httpx.Response(503, text="overloaded"), completion("back again")]
    router = Router({"groq": provider("groq")}, ["groq"], ["groq"],
                    client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: replies.pop(0))))
    ask = [{"role": "user", "content": "hi"}]
    try:
        run(router.chat(ask))
        raise AssertionError("expected an error")
    except Exception as exc:
        assert "overloaded" in str(exc)
    assert run(router.chat(ask)).content == "back again"


def test_resting_models_are_tried_last_and_talking_waits_less(tmp_path, monkeypatch):
    monkeypatch.setattr("nines.llm.SLOW_SPOKEN_SECONDS", 0.05)
    state = {"small": 503}
    used = []

    async def handler(request):
        model = json.loads(request.content)["model"]
        used.append(model)
        if model == "big":
            await asyncio.sleep(0.3)
        return httpx.Response(503, text="overloaded") if state.get(model) else completion("hi")

    one = ProviderSettings("gemini", "https://gemini.test/v1", "key", "big, small", True)
    router = Router({"gemini": one}, ["gemini"], ["gemini"],
                    client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    ask = [{"role": "user", "content": "hi"}]
    state["small"] = None
    assert run(router.chat(ask, spoken=True)).model == "small"
    assert router.providers["gemini"][0].cooldown_until - time.monotonic() <= 60
    state["small"] = 503  # now the model that works is the one that rests
    assert run(router.chat(ask)).model == "big"
    assert used == ["big", "small", "small", "big"]


def test_gemini_signature_is_sent_back_only_to_gemini():
    signed = {"id": "1", "type": "function", "function": {"name": "x", "arguments": "{}"},
              "extra_content": {"google": {"thought_signature": "abc"}}}
    unsigned = {k: v for k, v in signed.items() if k != "extra_content"}

    def sent(call, gemini):
        return _adapt([{"role": "assistant", "content": "", "tool_calls": [call]}], gemini)[0]["tool_calls"][0]

    assert sent(signed, True) == signed
    assert sent(signed, False) == unsigned
    assert "extra_content" in sent(unsigned, True)  # the request began at another provider
    assert "extra_content" in signed  # the original is untouched


def test_gemini_retry_delay_is_read_from_the_error_text(tmp_path):
    limited = httpx.Response(429, text='[{"error": {"details": [{"retryDelay": "34s"}]}}]')
    router = Router({"gemini": provider("gemini")}, ["gemini"], ["gemini"],
                    client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: limited)))
    try:
        run(router.chat([{"role": "user", "content": "hi"}]))
    except Exception as exc:
        assert "free limit reached" in str(exc)
    rest = router.providers["gemini"][0].cooldown_until - time.monotonic()
    assert 30 < rest <= 34


# ---------- agent ----------

def test_detect_language():
    assert detect_language("ازيك يا 9S؟") == "Arabic"
    assert detect_language("What do you know about me?") == "English"
    assert detect_language("لخص ملف thermo.pdf من فضلك") == "Arabic"
    assert detect_language("123 👍") == "the same language as before"


def test_agent_uses_tool_then_answers(tmp_path):
    requests = []

    def handler(request):
        body = json.loads(request.content)
        requests.append(body)
        if len(requests) == 1:
            return completion("", [{"id": "c1", "type": "function", "function": {
                "name": "remember", "arguments": json.dumps({"fact": "Owner studies engineering"})}}])
        if len(requests) == 2:
            assert body["messages"][-1] == {"role": "tool", "tool_call_id": "c1",
                                            "content": "Saved as fact #1."}
            return completion("تمام، حفظت إنك بتدرس هندسة.")
        return completion("أهلاً")

    agent = make_agent(tmp_path, handler)
    answer = run(agent.reply("أنا بدرس هندسة"))
    assert answer.text == "تمام، حفظت إنك بتدرس هندسة."
    assert answer.tools_used == ["remember"] and answer.provider == "gemini"
    assert agent.memory.facts()[0]["text"] == "Owner studies engineering"
    # The saved fact appears in the system prompt next time.
    run(agent.reply("hi"))
    assert "#1: Owner studies engineering" in requests[-1]["messages"][0]["content"]
    # History contains only user/assistant text, not tool chatter.
    assert [m["role"] for m in agent.memory.recent("main")] == ["user", "assistant"] * 2


def test_agent_commands(tmp_path):
    agent = make_agent(tmp_path, lambda r: completion("ok"))
    assert "/fast" in run(agent.reply("/help")).text
    assert run(agent.reply("/facts")).text == "I haven't noted anything about you yet, sir."
    assert run(agent.reply("/fast hi")).provider == "groq"


def test_agent_reports_provider_failure(tmp_path):
    agent = make_agent(tmp_path, lambda r: httpx.Response(500, text="boom"))
    answer = run(agent.reply("hello"))
    assert "couldn't reach any AI provider" in answer.text
    assert agent.memory.recent("main") == []


# ---------- tools ----------

def test_tool_errors_do_not_crash(tmp_path):
    tools = Toolbox(Memory(tmp_path / "m.db"))
    assert "unknown tool" in run(tools.run("nope", "{}"))
    assert "bad arguments" in run(tools.run("remember", "not json"))
    assert "wrong arguments" in run(tools.run("remember", '{"x": 1}'))


def test_read_webpage_blocks_private_addresses(tmp_path):
    tools = Toolbox(Memory(tmp_path / "m.db"))
    assert not _is_public_host("127.0.0.1")
    assert not _is_public_host("169.254.169.254")  # cloud metadata
    tools.turn.seen = "open http://localhost:8909/api/history"  # even if the owner asks
    assert "private or local" in run(tools.read_webpage("http://localhost:8909/api/history"))
    assert "only http" in run(tools.read_webpage("file:///etc/passwd"))


def test_split_message():
    parts = split_message("a" * 9000)
    assert [len(p) for p in parts] == [4000, 4000, 1000]
    assert split_message("short") == ["short"]


# ---------- web ----------

def test_web_requires_token(tmp_path):
    agent = make_agent(tmp_path, lambda r: completion("hi there"), web_token="s3cret")
    app = create_app(agent.settings, agent=agent, start_telegram=False)
    with TestClient(app) as client:
        assert client.get("/").status_code == 200
        assert client.post("/api/chat", json={"message": "hi"}).status_code == 401
        ok = client.post("/api/chat", json={"message": "hi"},
                         headers={"Authorization": "Bearer s3cret"})
        assert ok.status_code == 200 and ok.json()["reply"] == "hi there"


def test_web_without_token_refuses_proxied_requests(tmp_path):
    agent = make_agent(tmp_path, lambda r: completion("hi"))
    app = create_app(agent.settings, agent=agent, start_telegram=False)
    with TestClient(app, client=("127.0.0.1", 5000), base_url="http://localhost") as client:
        assert client.get("/api/status").status_code == 200
        assert client.get("/api/status", headers={"X-Forwarded-For": "1.2.3.4"}).status_code == 403


def test_apps_share_chat_reminders_and_facts(tmp_path):
    agent = make_agent(tmp_path, lambda r: completion("hi there"))
    agent.reminders.add("call mum", "2030-01-01 10:00")
    agent.memory.add_fact("Likes tea")
    app = create_app(agent.settings, agent=agent, start_telegram=False)
    with TestClient(app, client=("127.0.0.1", 5000), base_url="http://localhost") as client:
        assert client.post("/api/chat", json={"message": "hello"}).json()["saved"] is True
        assert client.post("/api/chat", json={"message": "/facts"}).json()["saved"] is False
        got = client.get("/api/sync").json()
        assert [m["content"] for m in got["messages"]] == ["hello", "hi there"]
        last = got["messages"][-1]["id"]
        assert client.get(f"/api/sync?after={last}").json()["messages"] == []
        client.post("/api/chat", json={"message": "/reset"})  # a new chat on one device...
        again = client.get("/api/sync").json()
        assert again["messages"] == [] and again["since"] > got["since"]  # ...is new on all of them

        reminder = client.get("/api/reminders/active").json()[0]
        assert reminder["text"] == "call mum"
        assert client.delete(f"/api/reminders/{reminder['id']}").status_code == 200
        assert client.delete(f"/api/reminders/{reminder['id']}").status_code == 404
        assert client.delete(f"/api/facts/{client.get('/api/facts').json()[0]['id']}").status_code == 200
        assert client.get("/api/facts").json() == [] and "forget" in agent.tools.log.recent()[-1]["tool"]


def test_app_endpoints_need_the_password(tmp_path):
    agent = make_agent(tmp_path, lambda r: completion("x"), web_token="s3cret-token")
    with TestClient(create_app(agent.settings, agent=agent, start_telegram=False)) as client:
        for method, path in (("GET", "/api/sync"), ("GET", "/api/reminders/active"), ("GET", "/api/facts"),
                             ("DELETE", "/api/reminders/1"), ("DELETE", "/api/facts/1")):
            assert client.request(method, path).status_code == 401


def test_ai_failures_are_explained_without_technical_text(tmp_path):
    def refuse(request):
        return httpx.Response(200, json={"choices": [{"finish_reason": "content_filter: PROHIBITED_CONTENT"}]})

    agent = make_agent(tmp_path, refuse)
    answer = run(agent.reply("hello"))
    assert "other words" in answer.text and "{" not in answer.text and not answer.saved
    assert "بكلام تاني" in run(agent.reply("إزيك عامل إيه")).text
    assert all(p.ready for models in agent.router.providers.values() for p in models)  # nothing wrong with the AI

    agent = make_agent(tmp_path / "b", lambda r: httpx.Response(400, json={"error": "technical details"}))
    answer = run(agent.reply("hello"))
    assert "HTTP 400" in answer.text and "technical" not in answer.text


# ---------- without internet ----------

def test_no_internet_is_said_plainly_and_not_tried_again_and_again(tmp_path):
    asked, down = [], [True]

    def handler(request):
        asked.append(str(request.url))
        if down[0]:
            raise httpx.ConnectTimeout("offline")
        return completion("Hello.")
    agent = make_agent(tmp_path, handler)
    for models in agent.router.providers.values():
        models *= 3  # several models at the same address

    async def go():
        said = await agent.reply("مين اخترع التليفون؟")
        assert "مش قادر أوصل للإنترنت" in said.text and len(asked) == 2 and agent.router.offline
        said = await agent.reply("who invented the phone?")
        assert "can't reach the internet" in said.text and "HTTP" not in said.text
        down[0] = False
        assert (await agent.reply("hello there")).text == "Hello." and not agent.router.offline
    run(go())


def test_a_busy_ai_is_not_offline(tmp_path):
    agent = make_agent(tmp_path, lambda r: httpx.Response(429, text="limit"))
    said = run(agent.reply("who invented the phone?"))
    assert "internet" not in said.text and not agent.router.offline
