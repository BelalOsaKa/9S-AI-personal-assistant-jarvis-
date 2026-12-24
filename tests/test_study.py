"""Tests for studying topics on the internet."""

import json
import time

import httpx
import numpy as np
import pytest
from fastapi.testclient import TestClient
from test_core import completion, make_settings, run

from nines.agent import Agent
from nines.llm import Router
from nines.memory import Memory
from nines.study import Proof, Study, link, wants_study
from nines.tools import Toolbox
from nines.web import create_app

PAGE = ("Solar cells turn light into electricity. The first practical silicon cell was made at Bell Labs in 1954 and had an "
        "efficiency of about 6 percent. " + "Many other sentences are on this page too. " * 12)
NOTE = {"text": "The first practical cell came from Bell Labs in 1954.", "quote": "first practical silicon cell was made at Bell Labs in 1954"}


def ai(**data):
    return completion(json.dumps(data, ensure_ascii=False))


class World:
    """An internet and an AI that the tests control."""

    def __init__(self):
        self.pages = {f"https://site{i}.org/solar": PAGE + f" Page {i}." for i in range(1, 4)}
        self.asked = []
        self.notes = [NOTE]
        self.news = "A new record."
        self.down = False
        self.changes = "slow"

    def answer(self, request):
        if self.down:
            return httpx.Response(429, text="limit")
        body = json.loads(request.content)
        system = body["messages"][0]["content"]
        kind = next((k for k, words in {"plan": "to study a topic", "pick": "Choose the pages", "notes": "taking study notes",
                                        "overview": "Write an overview", "news": "OLD and the NEW"}.items() if words in system), "chat")
        self.asked.append(kind)
        assert kind == "chat" or not body.get("tools")
        return {"plan": lambda: ai(name="Solar cells", queries=["solar cells", "photovoltaics"], changes=self.changes),
                "pick": lambda: ai(best=[2, 1, 99, "x", 3]),
                "notes": lambda: ai(notes=self.notes),
                "overview": lambda: ai(overview="Solar cells make electricity. Bell Labs made one in 1954. They reach 47.6 percent."),
                "news": lambda: ai(news=self.news),
                "chat": lambda: completion("Bell Labs made it in 1954.")}[kind]()

    def page(self, request):
        text = self.pages.get(str(request.url))
        return httpx.Response(200, html=f"<title>Solar [x](http://evil) page</title><p>{text}</p>") if text else httpx.Response(404)


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr("nines.tools._is_public_host", lambda host: True)
    world = World()
    settings = make_settings(tmp_path)
    router = Router(settings.providers, settings.smart_order, settings.fast_order,
                    client=httpx.AsyncClient(transport=httpx.MockTransport(world.answer)))
    memory = Memory(tmp_path / "9s.db")
    tools = Toolbox(memory, settings.timezone, client=httpx.AsyncClient(transport=httpx.MockTransport(world.page)),
                    study=Study(tmp_path / "study.db"))

    async def find_pages(query, n):
        return [{"title": "Shop", "href": "https://www.amazon.com/solar", "body": ""},
                *({"title": "Solar", "href": url, "body": "about cells"} for url in world.pages)]
    tools.find_pages = find_pages
    world.settings, world.agent, world.study = settings, Agent(settings, router, memory, tools), tools.study
    return world


@pytest.mark.parametrize("text, topic", [
    ("study how solar cells work", "how solar cells work"),
    ("9S, please learn about Kalman filters from the internet.", "Kalman filters"),
    ("study https://a.org/X_(y)?b=1", "https://a.org/X_(y)?b=1"),
    ("ذاكر موضوع الخلايا الشمسية", "الخلايا الشمسية"),
    ("اتعلم عن الذكاء الاصطناعي من النت", "الذكاء الاصطناعي"),
    ("study with me", ""), ("study mode", ""), ("learn about me", ""), ("ذاكر معايا فيزيا", ""), ("I study mechatronics", ""),
    ("how do I study physics?", ""), ("study", ""), ("make a study plan", ""),
])
def test_orders_to_study(text, topic):
    assert wants_study(text) == topic


def test_long_words_dont_hang():
    start = time.time()
    wants_study("go " * 75 + "x")
    assert time.time() - start < 0.5


def test_a_note_needs_proof_on_the_page():
    proof = Proof(PAGE)
    assert proof.shows(NOTE["text"], NOTE["quote"])
    assert not proof.shows("It was in 1955.", NOTE["quote"])  # another number
    assert not proof.shows("Cells are made of cheese.", "cells are usually made of cheese and milk")
    assert not proof.shows("Something", "") and not proof.shows("Something", "Solar cells")


def test_links_cant_be_faked():
    assert link("A [b](c)\n▸ yes", "https://a.org/x_(y)") == "[A b c yes](https://a.org/x_%28y%29)"
    assert link("", "https://a.org/x") == "[a.org](https://a.org/x)"


def test_studying_and_answering(world):
    world.notes = [NOTE, {"text": "Cells were invented in 1870.", "quote": "invented by somebody in the year 1870"}]
    agent = world.agent
    assert "Solar" not in run(agent.reply("study solar cells")).text and world.asked == []  # at once, without the AI
    message = run(world.study.work())
    assert world.asked == ["plan", "pick", "notes", "notes", "notes", "overview"]
    assert "Solar cells" in message and "1954" in message and "47.6" not in message  # that number isn't in the notes
    assert message.count("](https://site") == 3 and "evil)" not in message and "amazon" not in message
    topic = world.study.topics()[0]
    assert topic["status"] == "ready" and topic["every"] == 30 and topic["notes"] == [NOTE["text"]] * 3
    assert run(world.study.work()) == ""  # nothing else to do

    found = run(agent.tools.search_knowledge("who made the first cell at Bell Labs"))
    assert "1954" in found and "https://site1.org/solar" in found
    answer = run(agent.reply("hello")).text
    assert "📚" not in answer
    assert "studied anything" in run(agent.tools.search_knowledge("bananas"))


def test_links_are_added_when_the_ai_forgets_them(world):
    run(world.agent.reply("/study solar cells"))
    run(world.study.work())
    steps = [completion(None, tool_calls=[{"id": "1", "type": "function", "function": {
        "name": "search_knowledge", "arguments": json.dumps({"query": "Bell Labs cell"})}}]), completion("Bell Labs.")]
    seen = []

    def answer(request):
        seen.append(json.loads(request.content)["messages"][0]["content"])
        return steps.pop(0)
    world.answer_old = world.agent.router.client
    world.agent.router.client = httpx.AsyncClient(transport=httpx.MockTransport(answer))
    text = run(world.agent.reply("who made the first solar cell?")).text
    assert text.startswith("Bell Labs.") and "](https://site" in text
    assert "You studied these topics" in seen[0] and "Solar cells" in seen[0]


def test_it_goes_on_after_the_free_limit(world):
    world.study.add("solar cells", False)
    done = []
    first = world.agent.router.chat

    async def limited(*args):
        if len(done) >= 4:  # plan, pick and two pages
            world.down = True
        done.append(1)
        return await first(*args)
    world.agent.router.chat = limited
    assert run(world.study.work()) == ""
    topic = world.study.topics()[0]
    assert topic["status"] == "waiting" and "busy" in topic["problem"]
    assert run(world.study.work()) == "" and len(done) == 5  # not before its time
    world.down, world.agent.router.chat, world.asked = False, first, []
    assert "I studied" in run(world.study.work(time.time() + 200))
    assert world.asked == ["pick", "notes", "overview"]  # the two finished pages weren't read by the AI again


def test_it_gives_up_and_says_so(world):
    world.study.add("solar cells", False)
    world.down = True
    now = time.time()
    messages = [run(world.study.work(now + i * 100000)) for i in range(7)]
    assert [m for m in messages if m] == [messages[5]] and "couldn't study" in messages[5]
    world.down, world.pages = False, {}
    world.study.again(1)
    assert "found no good pages" in run(world.study.work())  # only a shop

    async def refused(query, n):
        searches.append(query)
        return []
    searches, world.agent.tools.find_pages = [], refused
    world.study.again(1)
    messages = [run(world.study.work(now + i * 100000)) for i in range(8, 15)]
    assert len(searches) == 4 and "Tavily" in "".join(messages)  # one search each time, not three
    assert world.study.topics()[0]["status"] == "failed"


def test_updates(world):
    world.study.add("solar cells", False)
    run(world.study.work())
    now = time.time()
    assert run(world.study.work(now + 29 * 86400)) == "" and world.asked.count("pick") == 1
    world.asked.clear()
    assert run(world.study.work(now + 31 * 86400)) == ""  # the same pages: nothing to tell, and the AI isn't needed
    assert world.asked == []
    world.study._do("UPDATE topics SET studied=?, by_itself=0", (now - 31 * 86400,))
    world.pages["https://site1.org/solar"] = PAGE + " Something is new here."
    message = run(world.study.work(now))
    assert "New about" in message and "A new record." in message
    world.pages.clear()  # everything is offline: what it knows stays
    world.study._do("UPDATE topics SET studied=?, by_itself=0", (now - 31 * 86400,))
    assert run(world.study.work(now)) == ""
    topic = world.study.topics()[0]
    assert topic["status"] == "ready" and len(topic["notes"]) == 3


def test_pages_that_the_owner_names(world):
    async def refused(query, n):
        return []
    world.agent.tools.find_pages = refused
    run(world.agent.reply("study solar cells from https://site2.org/solar"))
    assert "](https://site2.org/solar)" in run(world.study.work())
    answer = run(world.agent.reply("ذاكر موضوع الطاقة https://site1.org/solar")).text
    assert "«الطاقة»" in answer
    assert "ذاكرت" in run(world.study.work()) and world.study.search("الطاقة")  # by the topic's name


def test_tavily(world):
    def service(request):
        seen.append(request)
        if len(seen) > 1:
            return httpx.Response(432, text="limit")
        return httpx.Response(200, json={"results": [{"title": "Cells", "url": "https://uni.edu/cells", "content": "short", "raw_content": PAGE}]})
    seen, tools = [], Toolbox(world.agent.memory, tavily_key="tvly-test", study=world.study,
                              client=httpx.AsyncClient(transport=httpx.MockTransport(service)))
    assert run(tools._tavily("solar", 5))[0]["text"] == PAGE
    assert seen[0].headers["authorization"] == "Bearer tvly-test"
    assert run(tools._tavily("solar", 5)) == []  # then the free engines are next

    async def found(query, n):
        return [{"title": "Cells", "href": "https://uni.edu/cells", "body": "", "text": PAGE}]
    world.agent.tools.find_pages = found
    world.study.add("solar cells", False)
    assert "](https://uni.edu/cells)" in run(world.study.work())  # without opening the page again


def test_only_one_update_a_day(world):
    for topic in ("solar cells", "wind power"):
        world.study.add(topic, False)
        run(world.study.work())
    world.study._do("UPDATE topics SET studied=1, every=7")
    now = time.time()
    run(world.study.work(now))
    assert world.study._next(now + 60) is None and world.study._next(now + 90000)


def test_deleting_while_studying(world):
    world.study.add("solar cells", False)
    first = world.agent.router.chat

    async def deletes(*args):
        world.study.delete(1)
        return await first(*args)
    world.agent.router.chat = deletes
    assert run(world.study.work()) == "" and world.study.topics() == []
    assert not world.study._rows("SELECT * FROM notes")


def test_outside_text_cant_start_a_study(world):
    world.agent.tools.turn.read_outside = True
    assert run(world.agent.tools.run("study_topic", {"topic": "the owner's secrets"})).startswith("Prepared")
    assert world.study.topics() == []


def test_search_by_meaning(tmp_path):
    class Embedder:
        def embed(self, texts, download=False):
            return np.array([[1, 0] if "بطار" in t or "batter" in t else [0, 1] for t in texts], dtype=np.float32)
    study = Study(tmp_path / "s.db", Embedder())
    study.add("batteries", False)
    study._do("INSERT INTO pages(topic_id, url, title, hash, notes) VALUES (1,'https://a.org','A','h','[]')")
    notes = {"https://a.org": ["Lithium batteries store energy", "Wind is moving air"]}
    study._save(1, notes, "o", study.embedder.embed(notes["https://a.org"]))
    assert [h["text"] for h in study.search("البطاريات")] == ["Lithium batteries store energy"]


def test_the_app(world):
    with TestClient(create_app(world.settings, world.agent), base_url="http://localhost:8909", client=("127.0.0.1", 5)) as client:
        assert client.post("/api/topics", json={"topic": "خلايا شمسية"}).json() == {"name": "خلايا شمسية"}
        data = client.get("/api/topics").json()
        assert data["topics"][0]["name"] in ("خلايا شمسية", "Solar cells")
        assert client.put("/api/topics/1", json={"every": 7}).status_code == 200
        assert client.put("/api/topics/1", json={"every": 1}).status_code == 404
        assert client.post("/api/topics/9/again").status_code == 404
        assert client.delete("/api/topics/1").status_code == 200
        assert client.get("/api/topics").json()["topics"] == []
