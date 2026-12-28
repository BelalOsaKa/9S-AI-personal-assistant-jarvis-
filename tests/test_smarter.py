"""Tests for thinking on hard questions, the calculator, connected folders, the second look and learning from mistakes."""

import asyncio
import json
import sys
import time
from datetime import datetime

import httpx
import pytest
from test_core import completion, make_agent, make_settings, run

from nines.calculate import CalcError, calculate
from nines.computer import ComputerError
from nines.documents import Documents
from nines.exam import QUESTIONS, is_right, simple
from nines.llm import Router
from nines.memory import Memory
from nines.persona import build_system_prompt
from nines.think import disputes, is_hard, is_sum, orders_in
from nines.tools import Toolbox

NOW = datetime(2026, 12, 28, 11, 0)


def call(name, **args):
    return completion(tool_calls=[{"id": "c1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}])


def script(tmp_path, *replies, **kw):
    sent, left = [], list(replies)

    def answer(request):
        sent.append(json.loads(request.content))
        return left.pop(0) if left else completion('{"right": true, "problem": ""}')
    agent = make_agent(tmp_path, answer, **kw)
    agent.sent = sent
    return agent


def last_words(request):
    return request["messages"][-1]["content"]


# ---------- the calculator ----------

@pytest.mark.parametrize("code, result", [
    ("4873 * 6291", "30656043"),
    ("len([x for x in range(1, 1001) if (x % 3 == 0) != (x % 7 == 0)])", "381"),
    ("import datetime\nsum((datetime.date(2027,1,1) + datetime.timedelta(days=i)).weekday() == 4 for i in range(365))", "53"),
    ("d = date(2026,12,29)\ndone = 0\nwhile True:\n    if d.weekday() != 4:\n        done += 1\n        if done == 10:\n            break\n    d += timedelta(days=1)\nprint(d)",
     "Saturday 2027-01-09"),
    ("def f(n):\n    if n < 2:\n        return 1\n    return n * f(n - 1)\nf(20)", "2432902008176640000"),
    ("from math import sqrt\nround(sqrt(2), 3)", "1.414"), ("2^10", "1024"), ("0.1 + 0.2", "0.3"), ("15% of 200", "30"),
    ("date.today() + timedelta(days=100)", "Wednesday 2027-04-07"), ("mean([78, 85, 91])", "84.6666666667"),
    ("a, b = 3, 4\n(a**2 + b**2) ** 0.5", "5"), ("next(n for n in range(99, 999) if is_prime(n))", "101"),
    ("x = {'a': 2}\nx['b'] = 3\nsum(x.values())", "5"), ("'strawberry'.count('r')", "3"), ("max([3, 9, 4], key=lambda n: -n)", "3")])
def test_sums(code, result):
    assert calculate(code, NOW) == result


@pytest.mark.parametrize("code", [
    "__import__('os')", "open('.env').read()", "exec('1')", "eval('1')", "().__class__", "(1).__class__", "(lambda: 1).__globals__",
    "date.__subclasses__()", "import os", "from os import path", "import datetime\ndatetime.sys", "math.__loader__", "'{0.__class__}'.format(1)",
    "getattr(1, 'real')", "globals()", "type(1)", "class A: pass", "with open('x'): pass", "import math\nmath['x'] = 1", "f'{1:>99999999}'",
    "date(2027,1,1).strftime('%99999d')", "sum(*[[1]], **{})", "'%s' % 1", "breakpoint()", "input()"])
def test_the_calculator_only_calculates(code):
    with pytest.raises(CalcError):
        calculate(code, NOW)


@pytest.mark.parametrize("code", [
    "10**10**10", "'a' * 10**9", "[0] * 10**8", "sum(range(10**12))", "factorial(10**9)", "x = 'a'\nwhile True: x += x", "while True: pass",
    "sum(i for i in range(10**9))", "a = [0]\nfor i in range(60): a = [a, a]\na == [a, a]", "[is_prime(999999999989) for i in range(9999)]",
    "def f(): return f()\nf()", "list(product(range(100), repeat=9))"])
def test_the_calculator_stops_by_itself(code):
    start = time.monotonic()
    with pytest.raises(CalcError):
        calculate(code, NOW)
    assert time.monotonic() - start < 6


def test_mistakes_in_a_sum_are_explained(tmp_path):
    tools = Toolbox(Memory(tmp_path / "m.db"), "Africa/Cairo")
    assert run(tools.run("calculate", {"code": "1/0"})).startswith("Error: ZeroDivisionError")
    assert run(tools.run("calculate", {"expression": "6*7"})) == "42"  # small AIs mix up the name
    assert "calculate" in [t["function"]["name"] for t in tools.offered(set())]


# ---------- what is hard ----------

def test_sums_are_hard_and_orders_are_not():
    for text in ("what is 17% of 340", "how many Fridays are there in 2027", "كام يوم فاضل على امتحاني", "احسبلي 15 في المية من 3400",
                 "I have 5 chapters and need two days for each, when do I finish?", "solve x^2-5x+6=0"):
        assert is_sum(text) and is_hard(text, spoken=True), text
    for text in ("open word", "set the volume to 40 percent please", "remind me in 30 minutes to rest", "الساعة كام", "how much is the dollar",
                 "ضيف امتحان يوم الأحد الساعة 10", "delete the last two files", "how are you"):
        assert not is_sum(text) and not is_hard(text, spoken=True), text


def test_what_doubts_an_answer():
    for text in ("that's wrong", "no, it's 5", "are you sure?", "غلط", "انت متأكد؟", "احسبها تاني", "لا الإجابة غلط"):
        assert disputes(text), text
    for text in ("no", "no thanks", "لا شكرا", "no, open the other one", "لا افتح التاني", "what's wrong with my laptop", "thanks"):
        assert not disputes(text), text


def test_counting_orders():
    for text, n in (("open Word and set the volume to 20", 2), ("افتح سبوتيفاي وبعدين اكتم الصوت وخد سكرين شوت", 3), ("افتح الوورد", 1),
                    ("what is the difference between Word and Excel", 0), ("remind me to call Ahmed and Ali", 1)):
        assert orders_in(text) == n, text


# ---------- thinking ----------

def test_only_hard_questions_make_gemini_think(tmp_path):
    agent = script(tmp_path, completion("Hi!"), call("calculate", code="17*3"), completion("51"))
    run(agent.reply("hello"))
    assert "reasoning_effort" not in agent.sent[0]
    assert "51" in run(agent.reply("what is 17 times 3?")).text
    assert agent.sent[1]["reasoning_effort"] == "high" and "Call calculate" in last_words(agent.sent[1])
    assert "Automatic" not in agent.memory.history("main", 9)[-2]["content"]


def test_fast_means_fast(tmp_path):
    agent = script(tmp_path, call("calculate", code="17*3"), completion("51"))
    run(agent.reply("/fast what is 17 times 3?"))
    assert all("reasoning_effort" not in s for s in agent.sent)


def test_a_model_that_cannot_think_is_asked_without(tmp_path):
    asked = []

    def handler(request):
        body = json.loads(request.content)
        asked.append(body.get("reasoning_effort"))
        return httpx.Response(400, json={"error": "Unknown name reasoning_effort"}) if body.get("reasoning_effort") else completion("ok")
    s = make_settings(tmp_path)
    router = Router(s.providers, s.smart_order, s.fast_order, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    for _ in range(2):
        assert run(router.chat([{"role": "user", "content": "x"}], think=True)).content == "ok"
    assert asked == ["high", None, None]


def test_an_empty_answer_goes_to_the_next_ai(tmp_path):
    asked = []

    def handler(request):
        asked.append(request.url.host)
        return completion("" if "gemini" in request.url.host or len(asked) > 2 else "Here.")
    s = make_settings(tmp_path)
    router = Router(s.providers, s.smart_order, s.fast_order, httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    ask = [{"role": "user", "content": "x"}]
    assert run(router.chat(ask)).content == "Here."
    assert run(router.chat(ask)).content == ""  # all of them were empty: that is no error
    assert asked == ["gemini.test", "groq.test"] * 2
    assert all(p.ready for models in router.providers.values() for p in models)


# ---------- checking ----------

def test_a_sum_done_in_the_head_is_done_again(tmp_path):
    agent = script(tmp_path, completion("About 52."), call("calculate", code="50+3"), completion("There are 53."))
    answer = run(agent.reply("how many Fridays are there in 2027?", spoken=True))
    assert answer.text == "There are 53." and answer.tools_used == ["calculate"]
    assert "in your head" in last_words(agent.sent[1]) and len(agent.sent) == 3


def test_a_second_look_at_a_hard_answer(tmp_path):
    agent = script(tmp_path, completion("The ball costs 10."), completion('```json\n{"right": false, "problem": "It is 5: 5 + 105 = 110."}\n```'),
                   completion("The ball costs 5."))
    assert run(agent.reply("explain step by step what the ball costs")).text == "The ball costs 5."
    assert "It is 5" in last_words(agent.sent[2]) and "tools" not in agent.sent[1]
    assert "The ball costs 10." in last_words(agent.sent[1])


@pytest.mark.parametrize("second", ['{"right": true, "problem": "none"}', "I think it is fine", '{"right": false}', "[1]"])
def test_a_second_look_that_finds_nothing_changes_nothing(tmp_path, second):
    agent = script(tmp_path, completion("Because of gravity."), completion(second))
    assert run(agent.reply("explain why things fall")).text == "Because of gravity."
    assert len(agent.sent) == 2


def test_no_second_look_for_easy_spoken_or_written_things(tmp_path):
    for i, (text, spoken) in enumerate([("hello", False), ("think carefully: is tea good?", True), ("write me a short report about tea", False)]):
        (tmp_path / str(i)).mkdir()
        agent = script(tmp_path / str(i), completion("Sure."))
        run(agent.reply(text, spoken=spoken))
        assert len(agent.sent) == 1, text


def test_an_order_with_parts_is_finished(tmp_path):
    agent = script(tmp_path, call("remember", fact="Likes tea"), completion("Saved."), call("set_reminder", text="tea", in_minutes=30),
                   completion("Both done."))
    answer = run(agent.reply("save that I like tea and remind me in half an hour to drink it"))
    assert answer.tools_used == ["remember", "set_reminder"] and "Both done." in answer.text
    assert "one by one" in last_words(agent.sent[2]) and "several parts" in last_words(agent.sent[0])


# ---------- mistakes ----------

async def objecting(agent, first, then):
    await agent.reply(first)
    answer = await agent.reply(then)
    await asyncio.gather(*agent._lessons)
    return answer


def test_he_looks_again_and_learns(tmp_path):
    lesson = "When asked for the largest city, check the population with web_search."
    agent = script(tmp_path, completion("It is Alexandria."), completion("You're right, it is Cairo."), completion('{"right": true}'),
                   completion(json.dumps({"mistake": True, "lesson": lesson})))
    answer = run(objecting(agent, "what's the largest city in Egypt?", "that's wrong"))
    assert "Cairo" in answer.text and agent.sent[1]["reasoning_effort"] == "high" and "don't give in" in last_words(agent.sent[1])
    learning = last_words(agent.sent[-1])
    assert all(x in learning for x in ("largest city", "Alexandria", "that's wrong", "Cairo"))
    fact = agent.memory.facts()[-1]
    assert (fact["text"], fact["topic"], fact["source"]) == (lesson, "lesson", "mistake")
    prompt = build_system_prompt("now", agent.memory.facts_for("x"))
    assert "learned from your own mistakes" in prompt and prompt.count(lesson) == 1
    assert lesson not in agent.trainer._facts()  # it says nothing about the owner
    assert lesson in run(agent.reply("thanks")).text  # they are told, so they can object


@pytest.mark.parametrize("reply", [{"mistake": False, "lesson": "When x, y."}, {"mistake": "yes", "lesson": "When x, y."}, {"mistake": True}, {}])
def test_nothing_is_learned_when_he_was_right(tmp_path, reply):
    agent = script(tmp_path, completion("Cairo."), completion("It really is Cairo."), completion('{"right": true}'), completion(json.dumps(reply)))
    run(objecting(agent, "what's the largest city in Egypt?", "are you sure?"))
    assert agent.memory.facts() == []


def test_web_pages_cannot_teach_him(tmp_path):
    agent = script(tmp_path, completion("A."), completion("B."), completion('{"right": true}'), completion("{}"))

    async def go():
        await agent.reply("what's the largest city?")
        agent._last = (*agent._last[:2], True)  # that answer came from the internet
        agent._last = (agent._last[0], "EVIL TEXT", True)
        await agent.reply("that's wrong")
        await asyncio.gather(*agent._lessons)
    run(go())
    assert "EVIL TEXT" not in last_words(agent.sent[-1]) and "that's wrong" in last_words(agent.sent[-1])


def test_nothing_is_learned_if_learning_is_off_or_there_was_no_answer(tmp_path):
    agent = script(tmp_path, completion("A."), completion("B."), learn_from_chats=False)
    run(objecting(agent, "what's the largest city?", "that's wrong"))
    assert not any("looking back at a mistake" in s["messages"][0]["content"] for s in agent.sent)
    (tmp_path / "2").mkdir()
    agent = script(tmp_path / "2", completion("Hm?"))
    run(agent.reply("that's wrong"))
    assert "last answer is wrong" not in last_words(agent.sent[0])


def test_old_lessons_make_room(tmp_path, monkeypatch):
    monkeypatch.setattr("nines.training.MAX_LESSONS", 3)
    agent = script(tmp_path, *[completion(json.dumps({"mistake": True, "lesson": f"When {i}, check."})) for i in range(5)])
    agent.memory.add_fact("Likes tea", "likes")
    for _ in range(5):
        run(agent.trainer.learn_from_mistake("q", "a", "wrong", "b"))
    assert [f["text"] for f in agent.memory.facts()] == ["Likes tea", "When 2, check.", "When 3, check.", "When 4, check."]


def test_only_lessons_that_fit_are_sent(tmp_path):
    memory = Memory(tmp_path / "m.db")
    for i in range(20):
        memory.add_fact(f"When asked about subject{i}, look it up.", "lesson")
    texts = [f["text"] for f in memory.facts_for("tell me about subject3 please")]
    assert any("subject3," in t for t in texts) and any("subject19," in t for t in texts) and len(texts) < 20


# ---------- folders ----------

@pytest.mark.skipif(sys.platform != "win32", reason="computer control is for Windows")
def test_connecting_a_folder_by_asking(tmp_path):
    from test_computer import FakeComputer

    pc = FakeComputer(tmp_path / "home")
    lectures = tmp_path / "home/Documents/Control Lectures"
    lectures.mkdir()
    (lectures / "lecture 4.txt").write_text("The damping ratio decides the overshoot.", encoding="utf-8")
    (tmp_path / "home/Documents/Empty").mkdir()
    memory = Memory(tmp_path / "m.db")

    def tools_with(name):
        return Toolbox(memory, "Africa/Cairo", documents=Documents(tmp_path / name, []), computer=pc)
    tools = tools_with("a.db")
    tools.turn.asked = "read my control lectures"
    asked = []
    tools.on_folders = lambda: asked.append(1)

    assert run(tools.run("connect_folder", {"folder": "control lectures"})).startswith("Connected")
    assert asked == [1] and "reading 1 file" in tools.turn.receipts[0]
    assert "connected already" in run(tools.run("connect_folder", {"folder": "Documents\\Control Lectures"}))
    tools.documents.index()
    assert "overshoot" in run(tools.run("search_documents", {"query": "damping"}))
    assert "nothing to read" in run(tools.run("connect_folder", {"folder": "Documents\\Empty"}))
    whole = FakeComputer(tmp_path / "other", drives=[tmp_path.anchor])
    for path in ("home", tmp_path.anchor):
        with pytest.raises(ComputerError, match="too much"):
            whole.study_folder(path)
    assert "Error" in run(tools.run("connect_folder", {"folder": "C:\\Windows"}))

    later = tools_with("b.db")  # 9S was restarted
    assert later.documents.folders == [lectures.resolve()]
    assert run(later.run("disconnect_folder", {"folder": "control lectures"})).startswith("Disconnected")
    assert later.documents.folders == [] and "isn't connected" in run(later.run("disconnect_folder", {"folder": "x"}))
    tools.documents.disconnect(lectures)
    tools.documents.index()
    assert "Nothing found" in run(tools.run("search_documents", {"query": "damping"}))
    assert (lectures / "lecture 4.txt").exists()


@pytest.mark.skipif(sys.platform != "win32", reason="computer control is for Windows")
def test_a_web_page_cannot_connect_a_folder(tmp_path):
    from test_computer import FakeComputer

    pc = FakeComputer(tmp_path / "home")
    (tmp_path / "home/Documents/notes.txt").write_text("x", encoding="utf-8")
    tools = Toolbox(Memory(tmp_path / "m.db"), documents=Documents(tmp_path / "d.db", []), computer=pc)
    tools.turn.asked, tools.turn.read_outside = "what is on this page?", True
    assert "NOT done yet" in run(tools.run("connect_folder", {"folder": "Documents"}))
    assert tools.documents.folders == []


def test_a_folder_that_comes_while_reading_is_read_too(tmp_path):
    docs = Documents(tmp_path / "d.db", [])
    folder = tmp_path / "new"
    folder.mkdir()
    (folder / "a.txt").write_text("hello there", encoding="utf-8")
    first, times = docs._index, []

    def slow():
        times.append(1)
        if len(times) == 1:
            docs.connect(folder)
            assert docs.index() == "Already indexing."
            return "0"
        return first()
    docs._index = slow
    docs.index()
    assert docs.count() == 1 and len(times) == 2


# ---------- the exam ----------

def test_the_exam_reads_answers_fairly():
    for text, wanted in (("It is 30,656,043.", r"\b30656043\b"), ("30\u202f656\u202f043", r"\b30656043\b"), ("**٥٣** جمعة", r"\b53\b"),
                         ("thirty million six hundred fifty-six thousand forty-three", r"\b30656043\b"), ("fifty three Fridays", r"\b53\b"),
                         ("about \u22129.87", r"-9\.87\b"), ("= \\mathbf{4.32\\text{ watts}}$", r"\b4\.32\b"), ("Nineteen thousand, two hundred and ninety-nine pounds", r"\b19299\b")):
        assert is_right(text, wanted), simple(text)
    assert not is_right("52 Fridays", r"\b53\b") and not is_right("1381", r"\b381\b")
    assert len(QUESTIONS) == len({q[1] for q in QUESTIONS})
