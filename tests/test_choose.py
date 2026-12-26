"""Which tools go with a message, and what happens when a model is slow."""

import asyncio
import json
import time

import httpx
import pytest
from test_computer import FakeComputer
from test_core import completion, make_agent, run

from nines.choose import ALL, BASIC, GROUPS, groups_for
from nines.config import ProviderSettings
from nines.llm import Router
from nines.safety import says_it_cant
from nines.screen import Screen
from nines.tools import Toolbox
from test_screen import FakeWindows


@pytest.mark.parametrize("text, wanted", [
    ("what time is it?", set()), ("who won the match yesterday", set()), ("عامل ايه", set()), ("what is a Kalman filter", set()),
    ("عندي ايه بكرة؟", {"calendar"}), ("ضيف امتحان الكنترول يوم الأحد الساعة 10", {"calendar"}), ("Move the control exam to 12", {"calendar"}),
    ("any important emails today?", {"email"}), ("ابعت ايميل لأحمد", {"email"}), ("find my physics report and open it", {"files"}),
    ("دور على ملف المحاضرة", {"files"}), ("how much space is left on D?", {"files"}), ("what does this error mean?", {"computer"}),
    ("اشرحلي اللي على الشاشة", {"computer"}), ("pause the video please and dim it", {"computer"}), ("open Settings and turn on dark mode", {"windows"}),
    ("دوس على حفظ", {"windows"}), ("اكتب الكلام ده هنا", {"windows"}), ("When I say study mode, set the volume to 20", {"routines", "computer"}),
    ("كل يوم الساعة 8 الصبح قولي حالة الطقس", {"routines"}), ("compare these two boards and write me a report", {"work"}),
    ("ذاكر موضوع مرشح كالمان", {"work"})])
def test_the_words_choose_the_tools(text, wanted):
    assert wanted <= groups_for(text)
    assert wanted or not groups_for(text)  # a plain question gets the basic tools only


def full_agent(tmp_path, replies):
    bodies = []

    def ai(request):
        bodies.append(json.loads(request.content))
        return replies.pop(0) if replies else completion("ok")
    agent = make_agent(tmp_path, ai)
    pc = FakeComputer(tmp_path / "home")
    pc.volume = lambda level=None, change=None, mute=None: "Volume is 30%."
    agent.tools = Toolbox(agent.memory, "Africa/Cairo", computer=pc, screen=Screen(FakeWindows()))
    return agent, bodies


def names(body):
    return {t["function"]["name"] for t in body.get("tools", [])}


def call(name, **args):
    return completion("", [{"id": "1", "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}])


def test_every_tool_is_basic_or_in_a_group(tmp_path):
    agent, _ = full_agent(tmp_path, [])
    known = {*BASIC, *(n for tools, _ in GROUPS.values() for n in tools)}
    assert {s["function"]["name"] for s in agent.tools.schemas} - known == {"get_datetime"}  # the time is in the instructions


def test_a_plain_question_is_small(tmp_path):
    agent, bodies = full_agent(tmp_path, [])
    run(agent.reply("what is a Kalman filter"))
    assert names(bodies[0]) <= {*BASIC, "more_tools"} and "more_tools" in names(bodies[0])
    everything = len(json.dumps(agent.tools.schemas))
    assert len(json.dumps(bodies[0]["tools"])) < everything / 2
    assert "read_screen shows" not in bodies[0]["messages"][0]["content"] and "windows" in bodies[0]["messages"][0]["content"]


def test_the_ai_can_get_the_other_tools(tmp_path):
    agent, bodies = full_agent(tmp_path, [call("more_tools", groups=["files"]), completion("Here you are.")])
    answer = run(agent.reply("where did I leave it?" .replace("where", "Any idea when")))
    assert "find_files" not in names(bodies[0]) and "find_files" in names(bodies[1])
    assert answer.tools_used == []  # asking for tools does nothing for the owner


def test_i_cant_is_checked_once_with_all_tools(tmp_path):
    agent, bodies = full_agent(tmp_path, [completion("Sorry, I can't do that."), completion("Sorry, I can't do that.")])
    answer = run(agent.reply("make me a coffee"))
    assert len(bodies) == 2 and {"find_files", "click"} <= names(bodies[1]) and "more_tools" not in names(bodies[1])
    assert "can't" in answer.text


@pytest.mark.parametrize("text, cant", [
    ("I can't access your email.", True), ("I don't have a tool for that", True), ("للأسف مش هقدر أفتح الملف", True), ("لا أستطيع ذلك", True),
    ("You can't divide by zero.", False), ("Done, I opened it.", False), ("تمام، فتحته", False)])
def test_says_it_cant(text, cant):
    assert says_it_cant(text) is cant


def test_the_next_message_keeps_the_tools_of_this_one(tmp_path):
    agent, bodies = full_agent(tmp_path, [call("list_folder", path="Documents"), completion("Two files."), completion("ok"), completion("ok")])
    run(agent.reply("what is in my documents folder?"))
    run(agent.reply("and the second one?"))
    assert "read_file" in names(bodies[2])
    run(agent.reply("/reset"))
    run(agent.reply("and the third one?"))
    assert "read_file" not in names(bodies[3])


def test_old_long_messages_are_shortened(tmp_path):
    agent, bodies = full_agent(tmp_path, [])
    for i in range(6):
        agent.memory.add_message("main", "assistant" if i % 2 else "user", f"{i} " + "word " * 600)
    run(agent.reply("hello"))
    sizes = [len(m["content"]) for m in bodies[0]["messages"][1:-1]]
    assert all(s < 600 for s in sizes[:2]) and all(s > 2900 for s in sizes[2:])


# ---------- a slow model ----------

def router(handler, models="big, small"):
    one = ProviderSettings("gemini", "https://gemini.test/v1", "key", models, True)
    return Router({"gemini": one}, ["gemini"], ["gemini"], client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def slow_big(used, seconds=1.0, small=None):
    async def handler(request):
        model = json.loads(request.content)["model"]
        used.append(model)
        if model == "big":
            await asyncio.sleep(seconds)
        return small or completion(f"from {model}") if model == "small" else completion("from big")
    return handler


ASK = [{"role": "user", "content": "hi"}]


def test_when_a_model_is_slow_the_next_one_helps_and_the_slow_one_rests():
    used = []
    r = router(slow_big(used))

    async def talk():
        start = time.monotonic()
        first = await r.chat(ASK, hurry=0.05)
        took = time.monotonic() - start
        return first, took, await r.chat(ASK, hurry=0.05)
    first, took, second = run(talk())
    assert first.content == "from small" and took < 0.8 and second.content == "from small"
    assert used == ["big", "small", "small"]  # it isn't waited for again at once


def test_without_hurry_one_model_is_asked():
    used = []
    assert run(router(slow_big(used, 0.2)).chat(ASK)).content == "from big" and used == ["big"]


def test_the_first_model_still_wins_if_the_helper_fails():
    used = []
    assert run(router(slow_big(used, 0.3, small=httpx.Response(503, text="overloaded"))).chat(ASK, hurry=0.05)).content == "from big"
    assert used == ["big", "small"]


def test_a_model_without_quota_for_today_rests_longer():
    limited = httpx.Response(429, text='{"quotaId": "GenerateRequestsPerDayPerProjectPerModel-FreeTier", "retryDelay": "23s"}')
    r = router(lambda request: limited if json.loads(request.content)["model"] == "big" else completion("hi"))
    run(r.chat(ASK))
    assert r.providers["gemini"][0].cooldown_until - time.monotonic() > 300
