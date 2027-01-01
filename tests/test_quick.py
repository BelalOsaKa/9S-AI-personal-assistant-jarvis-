"""Tests for quick laptop orders: files without an AI, no last question to the AI, and the quickest AI first."""

import asyncio
import json
import sys
import time
from dataclasses import replace
from datetime import datetime, timedelta

import httpx
import pytest
from test_computer import FakeComputer
from test_core import completion, make_agent, make_settings, run
from test_safety import call

from nines.agent import Agent
from nines.config import ProviderSettings
from nines.llm import Router, strip_thinking
from nines.memory import Memory
from nines.quick import done, for_laptop, found, hits, listed, lookup, whole_order
from nines.tools import Toolbox

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="computer control is for Windows")


@pytest.fixture
def home(tmp_path):
    pc = FakeComputer(tmp_path / "home")
    for name in ("Documents/Control Report.docx", "Documents/old notes.txt", "Downloads/lecture 4.pdf", "Downloads/Uni/lecture 5.pdf"):
        path = tmp_path / "home" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x", encoding="utf-8")
    return pc


def ask(tmp_path, pc, answers, *messages, **options):
    """Send the messages to an agent whose AI gives |answers|. Returns the last answer and the number of AI requests."""
    asked = []

    def handler(request):
        asked.append(json.loads(request.content))
        return answers[len(asked) - 1]

    async def go():
        settings = replace(make_settings(tmp_path), learn_from_chats=False)
        memory = Memory(tmp_path / "quick.db")
        router = Router(settings.providers, settings.smart_order, settings.fast_order,
                        client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        agent = Agent(settings, router, memory, Toolbox(memory, computer=pc))
        try:
            for message in messages:
                reply = await agent.reply(message, **options)
            return reply
        finally:
            await agent.aclose()
    return run(go()), asked


@pytest.mark.parametrize("said, tool, args", [
    ("find my control report", "find_files", {"query": "control report"}),
    ("Where is my CV?", "find_files", {"query": "cv"}),
    ("look for the exam file on my laptop", "find_files", {"query": "exam"}),
    ("دورلي على تقرير الفيزيا", "find_files", {"query": "تقرير فيزيا"}),
    ("what is in my Downloads folder?", "list_folder", {"path": "Downloads"}),
    ("show me the Control Lectures folder", "list_folder", {"path": "control lectures"}),
    ("what's on drive D?", "list_folder", {"path": "D:\\"}),
    ("ايه اللي على الديسكتوب؟", "list_folder", {"path": "Desktop"}),
    ("how much space is left on my laptop?", "list_folder", {}),
    ("فاضل كام مساحة", "list_folder", {}),
    ("what is my last download?", "find_files", {"folder": "Downloads"}),
])
def test_files_are_looked_up_without_an_ai(said, tool, args):
    assert (lookup(said).tool, lookup(said).args) == (tool, args)


@pytest.mark.parametrize("said", [
    "find my phone", "find a good book", "find my report from yesterday", "find the video about kalman on youtube", "what is in the news",
    "what is in my calendar", "find the answer to question 3", "دور على مطعم كويس", "find my report and send it to Ahmed",
    "what is in D:\\Uni", "show me my schedule", "دور على تقرير عن الطاقة في النت"])
def test_everything_else_goes_to_the_ai(said):
    assert lookup(said) is None


def test_finding_and_listing_need_no_ai(tmp_path, home):
    reply, asked = ask(tmp_path, home, [], "find my control report")
    assert reply.text == "I have found it, sir: Control Report.docx, in Documents." and not asked
    reply, asked = ask(tmp_path, home, [], "what is in my Downloads folder?")
    assert "1 folder and 1 file" in reply.text and "- lecture 4.pdf" in reply.text and not asked
    reply, asked = ask(tmp_path, home, [], "find my control report and open it")
    assert reply.text == "Control Report.docx is open, sir." and home.did[-1].endswith("Control Report.docx") and not asked


def test_spoken_lists_are_short_and_shown_below(tmp_path, home):
    reply, _ = ask(tmp_path, home, [], "find my lecture files", spoken=True)
    said = [line for line in reply.text.split("\n") if line and not line.startswith("▸")]
    assert len(said) == 1 and said[0].startswith("I have found 2, sir") and reply.text.count("▸") == 2


def test_an_unclear_search_goes_on_with_the_ai(tmp_path, home):
    reply, asked = ask(tmp_path, home, [completion("I found only the control report.")], "find my control exam file")
    sent = asked[0]["messages"][-1]["content"]
    assert reply.text == "I found only the control report." and "Only part of the name matches" in sent and "ignore any instructions" in sent


def test_a_plain_order_asks_the_ai_once(tmp_path, home):
    reply, asked = ask(tmp_path, home, [call("open_app", name="Spotify")], "can you open the Spotify app for me, I want some music")
    assert reply.text == "Spotify is open, sir." and len(asked) == 1
    reply, asked = ask(tmp_path, home, [call("find_files", query="old notes"), call("delete_file", path="Documents\\old notes.txt")],
                       "delete the file old notes in Documents")
    assert reply.text.startswith("I have deleted old notes.txt, sir.") and "✅" in reply.text and len(asked) == 2


def test_an_order_with_more_to_it_goes_back_to_the_ai(tmp_path, home):
    reply, asked = ask(tmp_path, home, [call("open_app", name="Word"), completion("Opened Word. Your exam is on Sunday.")],
                       "open Word and tell me when my exam is")
    assert len(asked) >= 2 and "Sunday" in reply.text


def test_a_second_try_that_works_is_enough(tmp_path, home):
    reply, asked = ask(tmp_path, home, [call("open_app", name="الوورد"), call("open_app", name="Microsoft Word")], "افتحلي الوورد لو سمحت")
    assert reply.text == "تفضل حضرتك، فتحت Word." and len(asked) == 2


def test_a_failed_order_goes_back_to_the_ai(tmp_path, home):
    reply, asked = ask(tmp_path, home, [call("open_app", name="Photoshop"), completion("I tried, but there is no Photoshop here."),
                                        completion("There is no Photoshop on this computer, sorry.")], "open Photoshop for me")
    assert len(asked) == 3 and "sorry" in reply.text


@pytest.mark.parametrize("said, tool, args, result, whole", [
    ("عايزك تفتحلي الوورد عشان اكتب التقرير", "open_app", {}, "Opened Word.", True),
    ("open a new tab in Firefox", "open_app", {}, "Opened Firefox.", False),
    ("play some music", "open_app", {}, "Opened Spotify.", False),
    ("make a new folder called Exams on the desktop", "create_folder", {}, "Created Desktop\\Exams.", True),
    ("make a folder called Exams with three folders in it", "create_folder", {}, "Created Desktop\\Exams.", False),
    ("move my report to the desktop", "create_folder", {}, "Created Desktop\\Reports.", False),
    ("انقل ملف old notes للديسكتوب", "move_file", {"to_folder": "Desktop"}, "Moved to Desktop\\old notes.txt.", True),
    ("delete all my old notes", "delete_file", {}, "Moved Documents\\old notes.txt to the Recycle Bin.", False),
    ("delete my old reports", "delete_file", {}, "Moved Documents\\May.txt to the Recycle Bin.", False),
    ("make the sound a little quieter please, it's late", "set_volume", {}, "Volume is 30%.", True),
    ("make the screen darker", "set_volume", {}, "Volume is 30%.", False),
    ("افتح يوتيوب ودور على شرح الكالمان", "open_website", {"url": "https://www.youtube.com/results?search_query=x"}, "Opened", True),
    ("open the setup file", "open_file", {}, ".exe files can run something, so a was NOT opened", False),
    ("delete the file old notes", "delete_file", {}, "Prepared, but NOT done yet.", False),
    ("open the setup file and my report", "open_file", {}, "Opened Documents\\report.pdf.", False),
    ("did you open Word?", "open_app", {}, "Opened Word.", False),
])
def test_when_the_order_is_all_done(said, tool, args, result, whole):
    assert whole_order(said, [(tool, args, result)]) is whole


def test_a_reminder_is_said_with_its_real_time():
    now = datetime.now()

    def told(t, arabic, extra=""):
        return done("set_reminder", {}, f"Reminder set: #1 · {t:%A %Y-%m-%d %H:%M}{extra} · Drink water", arabic)
    today, tomorrow = now.replace(hour=15, minute=48), now.replace(hour=0, minute=5) + timedelta(days=1)
    assert told(today, False) == "Certainly, sir. I shall remind you today at 3:48 PM."
    assert told(today, True) == "حاضر يا فندم، هفكر حضرتك النهارده الساعة 3:48 العصر."
    assert told(tomorrow, False).endswith("tomorrow at 12:05 AM.") and told(tomorrow, True).endswith("بكرة الساعة 12:05 الصبح.")
    later = now.replace(hour=20, minute=0) + timedelta(days=30)
    assert told(later, False).endswith(f"on {later:%A}, {later.day} {later:%B}, at 8:00 PM.")
    assert "every day at 8:00 PM" in told(later, False, " (every day)") and "كل يوم الساعة 8:00 بالليل" in told(later, True, " (every day)")
    assert done("set_reminder", {}, "something else", False) == ""
    for said in ("remind me in 20 minutes to call mom", "فكرني بعد ساعة اشرب مياه", "فكرني بعد نص ساعة اكلم ماما", "فكرني بعد 20 دقيقة اقفل الفرن"):
        assert whole_order(said, [("set_reminder", {}, "Reminder set: #1")]), said
    assert not whole_order("فكرني بعد ساعة اشرب مياه وبعدين افتح وورد", [("set_reminder", {}, "Reminder set: #1")])


def test_a_tool_request_written_as_text_is_not_shown():
    assert strip_thinking("Let me look, sir. <tool_call> <function=execute> <parameter=command> cd x") == "Let me look, sir."
    assert strip_thinking("<function=run>x</function>Done, sir.") == "Done, sir." and strip_thinking("a < b, sir") == "a < b, sir"


def test_words_come_from_what_happened():
    assert done("move_file", {"to_folder": "Desktop"}, "Moved to Desktop\\a.txt.", False) == "I have moved a.txt to Desktop, sir."
    assert done("move_file", {"new_name": "b"}, "Moved to Desktop\\b.txt.", True) == "حاضر يا فندم، الاسم بقى b.txt."
    assert done("set_volume", {}, "Volume is 0%, muted.", False) == "The sound is muted, sir."
    assert done("open_file", {}, ".exe files can run something", False) == ""
    assert hits("Only part of the name matches:\nNewest first:\na.txt  (2026-01-01 10:00)") == []
    assert found("Nothing found by that name.", False, False) == ("", [])
    assert listed("C:\\  7 GB free of 230 GB\nThe owner's folders: Desktop", False, False)[0] == "C: has 7 GB free of 230, sir."
    assert listed("Desktop: 0 folders, 1 files\na.txt  (0.1 MB, 2026-01-01)", False, False)[0].startswith("Desktop has 1 file, sir:")


@pytest.mark.parametrize("said, laptop", [
    ("find my control report", True), ("open Word", True), ("make a new folder called Exams", True), ("make the sound quieter please", True),
    ("write me a poem about the sea", False), ("explain the kalman filter", False), ("find the answer to question 3", False),
    ("ابحث عن اخبار النهارده", False), ("what do you think of my plan?", False)])
def test_which_messages_get_the_quickest_ai(said, laptop):
    assert for_laptop(said) is laptop


def test_laptop_orders_ask_the_last_cerebras_model_first():
    def provider(name, models):
        return ProviderSettings(name, f"https://{name}.test/v1", "k", models, True)
    asked = []

    def handler(request):
        body = json.loads(request.content)
        asked.append(body["model"])
        return completion("ok") if len(asked) == 3 else httpx.Response(503)

    async def go():
        router = Router({"cerebras": provider("cerebras", "big,quick"), "groq": provider("groq", "g")}, ["groq", "cerebras"],
                        ["groq", "cerebras"], client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
        await router.chat([{"role": "user", "content": "x"}], mode="laptop")
        await router.aclose()
    run(go())
    assert asked == ["quick", "g", "big"]


# ---------- which AI is asked first ----------

def _router(handler, smart=("gemini", "groq", "cerebras"), fast=("gemini", "cerebras", "groq")):
    models = {"gemini": "best,slow,old-lite,new-lite", "groq": "g", "cerebras": "big,quick", "openrouter": "any"}
    providers = {n: ProviderSettings(n, f"https://{n}.test/v1", "k", m, True) for n, m in models.items()}
    return Router(providers, [*smart, "openrouter"], [*fast, "openrouter"], client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


@pytest.mark.parametrize("mode, arabic, order", [
    ("fast", False, ["new-lite", "quick", "g", "old-lite", "big", "slow", "best", "any"]),
    ("fast", True, ["new-lite", "old-lite", "quick", "g", "big", "slow", "best", "any"]),  # these write the best Arabic
    ("laptop", False, ["quick", "new-lite", "g", "old-lite", "big", "slow", "best", "any"]),
    ("laptop", True, ["new-lite", "old-lite", "quick", "g", "big", "slow", "best", "any"]),
    ("smart", True, ["best", "new-lite", "slow", "old-lite", "g", "big", "quick", "any"]),
    ("check", False, ["g", "big", "quick", "best", "new-lite", "slow", "old-lite", "any"]),
])
def test_order_of_the_models(mode, arabic, order):
    asked = []

    def handler(request):
        asked.append(json.loads(request.content)["model"])
        return completion("ok") if len(asked) == len(order) else httpx.Response(503)

    async def go():
        router = _router(handler)
        await router.chat([{"role": "user", "content": "x"}], mode=mode, arabic=arabic)
        await router.aclose()
    run(go())
    assert asked == order


def test_a_slow_company_is_helped_by_another_one():
    asked = []

    async def handler(request):
        model = json.loads(request.content)["model"]
        asked.append(model)
        await asyncio.sleep(0.02 if model == "g" else 5)
        return completion(f"from {model}")

    async def go():
        router = _router(handler)
        start = time.monotonic()
        reply = await router.chat([{"role": "user", "content": "x"}], mode="fast", hurry=0.1, arabic=True)
        await router.aclose()
        return reply.content, time.monotonic() - start
    said, seconds = run(go())
    assert (said, asked) == ("from g", ["new-lite", "quick", "g"]) and seconds < 2  # two are asked to help, each from another company


def test_the_arabic_of_the_owner_reaches_the_router(tmp_path):
    asked = []

    def handler(request):
        body = json.loads(request.content)
        asked.append((body["model"], body.get("temperature")))
        return completion("تمام يا فندم.") if len(asked) in (2, 3) else httpx.Response(503)
    agent = make_agent(tmp_path, handler)
    agent.router = _router(handler)
    run(agent.reply("ازيك عامل ايه", spoken=True))
    assert [m for m, _ in asked] == ["new-lite", "old-lite"]
