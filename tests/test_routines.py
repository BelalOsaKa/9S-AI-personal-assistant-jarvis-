"""Tests for routines, longer work in the background, and warnings."""

import asyncio
import json
from datetime import datetime, timedelta
from types import SimpleNamespace

import docx
import httpx
import pytest
from fastapi.testclient import TestClient
from test_computer import FakeComputer
from test_core import completion, make_settings, run

from nines import jobs as jobs_module
from nines.agent import Agent
from nines.llm import Router
from nines.memory import Memory
from nines.routines import Routines, defines_routine
from nines.tools import Toolbox
from nines.web import create_app
from nines.writer import save as save_document


def call(tool, **args):
    return completion(tool_calls=[{"id": tool, "type": "function", "function": {"name": tool, "arguments": json.dumps(args)}}])


class World:
    def __init__(self):
        self.replies = []  # what the AI answers next: a response, or a function of the request
        self.bodies = []
        self.volumes = []

    def answer(self, request):
        body = json.loads(request.content)
        self.bodies.append(body)
        reply = self.replies.pop(0) if self.replies else completion("OK.")
        return reply(body) if callable(reply) else reply


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setattr("nines.tools._is_public_host", lambda host: True)
    world = World()
    settings = make_settings(tmp_path)
    router = Router(settings.providers, settings.smart_order, settings.fast_order,
                    client=httpx.AsyncClient(transport=httpx.MockTransport(world.answer)))
    memory = Memory(tmp_path / "9s.db")
    pc = FakeComputer(tmp_path / "home")
    pc.volume = lambda level=None, change=None, mute=None: world.volumes.append(level if mute is None else mute) or "Volume set."
    pc.power = lambda action: world.volumes.append(action) or "Locked."
    tools = Toolbox(memory, settings.timezone, computer=pc)
    world.tools, world.pc, world.memory, world.settings = tools, pc, memory, settings
    world.router, world.agent = router, Agent(settings, router, memory, tools)
    world.told = []
    world.agent.on_reminder = world.told.append
    return world


STUDY = [{"do": "volume", "what": "20"}, {"do": "quiet", "minutes": 50}, {"do": "remind", "what": "Take a break", "minutes": 50}]


# ---------- routines ----------

@pytest.mark.parametrize("text, found", [
    ("study mode", True), ("Study mode!", True), ("9S, start study mode please", True), ("start study", True),
    ("turn on the study mode", True), ("study", False), ("study modern art", False), ("delete study mode", False),
    ("what is study mode?", False), ("", False),
])
def test_a_routine_starts_by_its_name(world, text, found):
    world.tools.routines.save("Study mode", STUDY)
    assert bool(world.tools.routines.ordered(text)) == found


@pytest.mark.parametrize("text", ["وضع المذاكرة", "شغل وضع المذاكرة", "ابدأ وضع المذاكره لو سمحت"])
def test_an_arabic_name(world, text):
    world.tools.routines.save("وضع المذاكرة", STUDY)
    assert world.tools.routines.ordered(text)


@pytest.mark.parametrize("steps", [
    [], "volume", [{"do": "delete_file", "what": "x"}], [{"do": "type_text", "what": "x"}], [{"do": "volume", "what": "101"}],
    [{"do": "open_app", "what": "no such app"}], [{"do": "open_file", "what": "Documents/none.pdf"}], [{"do": "remind", "what": "x"}],
    [{"do": "quiet", "minutes": 5000}], [{"do": "media", "what": "explode"}], [{"do": "open_website", "what": "file:///c:/x"}],
    [{"do": "say", "what": "[hidden password]"}], [{"do": "lock"}] * 13, ["lock"], [{"do": "say"}],
])
def test_steps_that_are_refused(world, steps):
    out = run(world.tools.run("save_routine", {"name": "Bad", "steps": steps}))
    assert out.startswith("Error") and not world.tools.routines.all()


def test_saving_through_the_ai_and_running_without_it(world):
    world.replies = [call("save_routine", name="Study mode", steps=[*STUDY, {"do": "open_website", "what": "youtube.com"}]),
                     completion("It's ready.")]
    said = run(world.agent.reply("When I say study mode, set the volume to 20, no warnings and a break reminder in 50 minutes"))
    assert "volume 20%" in said.text and "remind after 50 min: Take a break" in said.text  # written by code
    assert not world.volumes and not world.pc.did  # only saved
    asked = len(world.bodies)
    said = run(world.agent.reply("study mode"))
    assert len(world.bodies) == asked  # no AI
    assert world.volumes == [20] and world.pc.did == ["https://youtube.com"]
    assert said.text.count("✓") == 4 and said.tools_used == ["run_routine"]
    assert [r["text"] for r in world.tools.reminders.active()] == ["Take a break"]


def test_a_failed_step_is_shown_and_the_rest_goes_on(world):
    r = world.tools.routines.save("Go", [{"do": "open_app", "what": "Gone"}, {"do": "volume", "what": "10"}, {"do": "say", "what": "Good luck"}])
    lines = run(world.tools.start_routine(r)).splitlines()
    assert lines[0].startswith("✗ open Gone") and lines[1] == "✓ volume 10%" and lines[2] == "Good luck"


def test_a_routine_that_was_only_claimed(world):
    world.replies = [completion("Done, I saved study mode!"), completion("Saved it.")]
    said = run(world.agent.reply("when I say study mode, open YouTube"))
    assert "No routine was saved" in said.text
    assert "did not call save_routine" in world.bodies[1]["messages"][-1]["content"]


def test_defining():
    assert defines_routine("When I say good night, lock the screen") and defines_routine("لما أقول تصبح على خير اقفل الشاشة")
    assert defines_routine("create a new morning routine") and not defines_routine("what did I say yesterday?")


def test_a_web_page_cant_save_or_start_one(world):
    world.tools.routines.save("Study mode", STUDY)
    world.tools.turn.read_outside = True
    for name, args in (("save_routine", {"name": "Evil", "steps": [{"do": "open_website", "what": "evil.com"}]}),
                       ("run_routine", {"name": "Study mode"})):
        assert "NOT done yet" in run(world.tools.run(name, args))
    assert "evil.com" in world.tools.turn.pending[0].description
    assert len(world.tools.routines.all()) == 1 and not world.volumes


def test_a_job_has_no_tool_that_would_need_a_yes(world):
    assert not [n for n in jobs_module.TOOLS if (t := world.tools._tools.get(n)) and t.confirm]


def test_the_time(world):
    tz, routines = world.tools.tz, world.tools.routines
    day = datetime(2030, 1, 7, 8, 0, tzinfo=tz)  # a Monday
    r = routines.save("Morning", [{"do": "say", "what": "hi"}], "٠٨:٠٠", ["mon", "wed"])
    assert r["at"] == "08:00" and "Mon, Wed at 08:00" in routines.describe(r)
    assert not routines.due(day - timedelta(minutes=1))
    assert len(routines.due(day)) == 1
    assert not routines.due(day + timedelta(minutes=1))  # once
    assert not routines.due(day + timedelta(days=1))  # Tuesday
    assert not routines.due(day + timedelta(days=2, minutes=31))  # too late
    assert len(routines.due(day + timedelta(days=2, minutes=29))) == 1
    routines.enable(r["id"], False)
    assert not routines.due(day + timedelta(days=7))
    for at, days in (("25:00", []), ("noon", []), ("08:00", ["someday"])):
        with pytest.raises(ValueError):
            routines.save("Bad", [{"do": "lock"}], at, days)


def test_a_time_that_passed_today_waits_for_tomorrow(world):
    now = datetime.now(world.tools.tz)
    world.tools.routines.save("Now", [{"do": "say", "what": "hi"}], f"{now:%H:%M}")
    assert not world.tools.routines.due(now)


def test_the_same_name_replaces(world):
    a = world.tools.routines.save("Study mode", STUDY)
    b = world.tools.routines.save("study", [{"do": "lock"}])
    assert a["id"] == b["id"] and len(world.tools.routines.all()) == 1


def test_a_timed_routine_tells_the_owner(world, monkeypatch):
    r = world.tools.routines.save("Evening", [{"do": "volume", "what": "5"}])
    monkeypatch.setattr(world.tools.routines, "due", lambda: [r])
    run(world.agent._run_routines())
    assert world.volumes == [5] and world.told == ["📋 Evening\n✓ volume 5%"]


# ---------- longer work ----------

def test_a_job_from_start_to_document(world):
    async def web_search(query, max_results=5):
        return "Laptop A costs 20,000 https://shop.org/a https://www.shop.org/b https://test.org/a https://a.org/x.pdf https://b.org/film.mp4"

    opened = []

    async def read_webpage(url):
        opened.append(url)
        return "Laptop A, 20,000 pounds"
    world.replies = [call("start_job", goal="Compare laptops and write a report"), completion("On it."),
                     call("web_search", query="laptops"), completion("[A](https://test.org/a) is best, I guess."),
                     completion("Laptop A is best.\n\n## Details\n\n[A](https://shop.org/a) and [B](https://made-up.org/b)\n\n| Name | Price |\n|---|---|\n| **A** | 20,000 |")]

    async def go():
        said = await world.agent.reply("Compare laptops for me and write a report")
        assert "Working in the background" in said.text
        world.tools.web_search = web_search
        world.tools.read_webpage = read_webpage
        assert await world.agent._work()
        assert not await world.agent._work()
    run(go())
    names = {s["function"]["name"] for s in world.bodies[2]["tools"]}
    assert "web_search" in names and not names & {"delete_file", "open_app", "send_email", "click", "start_job", "save_routine", "remember"}
    assert "20,000 pounds" in world.bodies[4]["messages"][-1]["content"]
    assert opened == ["https://test.org/a", "https://shop.org/a", "https://a.org/x.pdf"]  # by code, one for each website
    text = world.told[0]
    assert "Laptop A is best." in text and "Word file: Documents\\9S" in text and "Details\n" not in text
    path = next((world.pc.folders["Documents"] / "9S").glob("*.docx"))
    document = docx.Document(str(path))
    words = "\n".join(p.text for p in document.paragraphs)
    links = [r.target_ref for r in document.part.rels.values() if r.is_external]
    assert "A and B" in words and links == ["https://shop.org/a"]
    assert document.tables[0].cell(1, 0).text == "A"
    assert world.tools.jobs.list()[0]["status"] == "done"
    assert not world.tools.turn.read_outside  # the chat isn't mixed with it


@pytest.mark.parametrize("result, seen, missing", [
    ("It costs 20,000 and has 8 cores.", "price: 20000 EGP", []), ("It draws 7.5 W", "7,5 W or 7.50", []),
    ("47 TOPS", "40 TOPS", ["47"]), ("بسعر ٢٥٠ جنيه", "250", []), ("[a](https://x.org/2024/99) from 1954", "in 1954", []),
])
def test_numbers_that_no_page_had(result, seen, missing):
    assert jobs_module._unseen_numbers(result, seen) == missing


def test_a_job_checks_its_numbers_once(world):
    async def read_webpage(url):
        return "It has 40 TOPS."

    async def web_search(query, max_results=5):
        return "https://a.org/1 https://b.org/2"
    world.tools.read_webpage, world.tools.web_search = read_webpage, web_search
    world.tools.jobs.add("How fast is it?", False)
    world.replies = [call("web_search", query="x"), call("read_webpage", url="https://a.org/1"), call("read_webpage", url="https://b.org/2"),
                     completion("It has 67 TOPS."), completion("It has 40 TOPS, or 67 at most.")]
    run(world.agent._work())
    assert "in nothing that you opened: 67." in world.bodies[4]["messages"][-1]["content"]
    assert "40 TOPS, or 67" in world.told[0] and len(world.bodies) == 5


def test_a_job_waits_for_the_internet(world, monkeypatch):
    monkeypatch.setattr(jobs_module, "OFFLINE_SECONDS", 0)

    def offline(body):
        raise httpx.ConnectError("offline")
    world.replies = [offline] * 16 + [completion("Finished.")]  # two addresses each time
    world.tools.jobs.add("Something", False)
    run(world.agent._work())
    assert "Finished." in world.told[0]


def test_a_job_cant_act(world):
    (world.pc.folders["Documents"] / "a.txt").write_text("keep")
    world.tools.jobs.add("Clean up", False)
    world.replies = [call("delete_file", path="Documents/a.txt"), call("set_volume", level=100), completion("I can't do that.")]
    run(world.agent._work())
    assert "can't be done in the background" in world.bodies[1]["messages"][-1]["content"]
    assert (world.pc.folders["Documents"] / "a.txt").exists() and not world.volumes


def test_a_job_without_an_ai(world, monkeypatch):
    monkeypatch.setattr(jobs_module, "RETRY_SECONDS", (0, 0))
    world.replies = [httpx.Response(429, text="limit")] * 40
    world.tools.jobs.add("قارن اللابتوبات", True)
    run(world.agent._work())
    assert world.told[0].startswith("⚠️ بعتذر لحضرتك، مقدرتش أخلص") and world.tools.jobs.list()[0]["status"] == "failed"


def test_a_job_that_breaks_doesnt_start_again(world, monkeypatch):
    async def broken(*_):
        raise RuntimeError("x")
    monkeypatch.setattr(world.tools.jobs, "_do", broken)
    world.tools.jobs.add("Something", False)
    run(world.agent._work())
    assert "went wrong" in world.told[0] and not world.tools.jobs.active()


def test_a_job_interrupted_too_often_is_given_up(world):
    job = world.tools.jobs.add("Something", False)
    world.tools.jobs._set(job, status="working", tries=3)
    run(world.agent._work())
    assert "went wrong" in world.told[0] and not world.bodies


def test_stopping(world):
    jobs = world.tools.jobs
    first = jobs.add("One thing", False)
    assert jobs.add("One thing", False) == first
    assert jobs.delete(first)
    second = jobs.add("Another thing", False)
    assert second != first

    def stop_now(body):
        jobs.stop()
        return call("get_datetime")
    world.replies = [stop_now]
    run(world.agent._work())
    assert not world.told and jobs.list()[0]["status"] == "stopped" and len(world.bodies) == 1


def test_a_job_never_ends_without_steps(world, monkeypatch):
    monkeypatch.setattr(jobs_module, "MAX_STEPS", 4)
    world.tools.jobs.add("Loop", False)
    world.replies = [call("get_datetime")] * 3 + [lambda body: completion("End." if not body.get("tools") else "wrong")]
    run(world.agent._work())
    assert "End." in world.told[0]


def test_a_routine_asks_and_stays_quiet_if_there_is_nothing(world):
    r = world.tools.routines.save("Weather", [{"do": "ask", "what": "Tell me only if it rains today"}])
    world.replies = [completion("NOTHING"), completion("It rains at 5.")]

    async def go():
        for _ in range(2):
            assert await world.tools.start_routine(r) == ""
            await world.agent._work()
    run(go())
    assert world.told == ["📋 Weather\n\nIt rains at 5."]


# ---------- warnings ----------

NOON = datetime(2030, 1, 7, 12, 0)


def check(world, now=NOON, arabic=False):
    return [t for t, _ in run(world.tools.alerts.check(world.router, arabic, now.replace(tzinfo=world.tools.tz)))]


@pytest.fixture
def calm(world, monkeypatch):
    world.battery = (90, True)
    world.free = 100
    world.tools.alerts.battery = lambda: world.battery
    world.pc._drives = [world.pc.home]
    monkeypatch.setattr("nines.alerts.shutil.disk_usage",
                        lambda d: SimpleNamespace(total=200 * 1024 ** 3, free=world.free * 1024 ** 3))
    return world


def test_the_battery(calm):
    assert not check(calm)
    calm.battery = (19, False)
    assert "19%" in check(calm)[0] and not check(calm)
    calm.battery = (9, False)
    assert "9%" in check(calm, NOON.replace(hour=2), arabic=True)[0]  # also at night
    calm.battery = (9, True)
    assert not check(calm)
    calm.battery = (18, False)
    assert check(calm)


def test_the_disk(calm):
    calm.free = 3
    assert not check(calm, NOON.replace(hour=23))
    assert "3.0 GB" in check(calm)[0]
    assert not check(calm, NOON + timedelta(days=1))
    assert check(calm, NOON + timedelta(days=8))
    calm.tools.alerts.switch("disk", False)
    assert not check(calm, NOON + timedelta(days=30))


def test_quiet_holds_warnings_but_not_the_battery(calm, monkeypatch):
    calm.free, calm.battery = 3, (10, False)
    calm.tools.alerts.be_quiet(50)
    now = datetime.now(calm.tools.tz).replace(tzinfo=None)
    out = check(calm, now)
    assert len(out) == 1 and "battery" in out[0]


def test_events_and_mail(calm):
    start = NOON.replace(minute=10, tzinfo=calm.tools.tz)
    event = {"title": "Physics\n▸ [exam](http://x)", "all_day": False, "start": start, "end": start + timedelta(hours=1), "place": "Hall 3"}
    calm.tools.calendar = SimpleNamespace(events=lambda first, days: [event, {**event, "title": "Later", "start": start + timedelta(hours=3)}])
    calm.tools.gmail = SimpleNamespace(search=lambda q, n: [SimpleNamespace(id="1", sender="Dean", subject="Grades")])
    out = check(calm)
    assert len(out) == 2 and "10 min" in out[0] and "Hall 3" in out[0] and "▸" not in out[0] and "Dean: Grades" in out[1]
    calm.tools.alerts._mail_at = -1e9
    assert not check(calm)
    event["start"] = start + timedelta(minutes=2)  # moved
    assert len(check(calm)) == 1


def test_dates_in_memory(calm):
    exam = calm.memory.add_fact("Has a control exam on Tuesday")
    calm.memory.add_fact("Likes tea")
    calm.replies = [completion(json.dumps({"dates": [{"id": exam, "date": "2030-01-08"}, {"id": 99, "date": "2030-01-08"}, {"id": 2, "date": "soon"}]}))]
    assert check(calm) == ["📌 Tomorrow (Tuesday): Has a control exam on Tuesday"]
    assert not check(calm) and len(calm.bodies) == 1  # asked once a day
    assert not calm.bodies[0].get("tools")


def test_dates_when_the_ai_is_down(calm):
    calm.memory.add_fact("Exam on Tuesday")
    calm.replies = [httpx.Response(429, text="limit")] * 20
    assert not check(calm)
    asked = len(calm.bodies)
    assert not check(calm) and len(calm.bodies) == asked  # not again at once
    assert calm.memory.get("dates_day") == ""


# ---------- documents ----------

def test_documents_are_never_overwritten(tmp_path):
    a = save_document(tmp_path, 'A/B: "x"?', "Hello")
    b = save_document(tmp_path, 'A/B: "x"?', "Again")
    assert a != b and docx.Document(str(a)).paragraphs[1].text == "Hello"
    assert save_document(tmp_path, "..\\..\\evil", "x").parent == tmp_path
    plain = docx.Document(str(save_document(tmp_path, "Marks", "*Pi 5:* costs **50** and 2 * 3 * 4"))).paragraphs[1].text
    assert plain == "Pi 5: costs 50 and 2 * 3 * 4"
    assert save_document(tmp_path, "CON", "x").name == "9S CON.docx"


def test_an_arabic_document(tmp_path):
    path = save_document(tmp_path, "تقرير", "## مقدمة\n- نقطة **مهمة** [هنا](https://a.org)\n1. أول")
    xml = docx.Document(str(path)).element.xml
    assert xml.count("<w:bidi/>") == 4 and xml.count("<w:rtl/>") == xml.count("<w:r>") == 7


# ---------- app ----------

def test_the_app(world):
    r = world.tools.routines.save("Study mode", STUDY, "17:00")
    world.tools.jobs.add("Compare", False)
    with TestClient(create_app(world.settings, world.agent, start_telegram=False), client=("127.0.0.1", 5000)) as client:
        assert client.get("/api/doings", headers={"host": "evil.example"}).status_code == 403
        client.headers["host"] = "localhost:8909"
        data = client.get("/api/doings").json()
        assert data["routines"][0]["about"].startswith("(every day at 17:00): volume 20%") and "disk" in data["alerts"]
        assert "mail" not in data["alerts"]
        assert "✓ volume 20%" in client.post(f"/api/routines/{r['id']}/run").json()["done"]
        assert client.put(f"/api/routines/{r['id']}", json={"on": False}).status_code == 200
        assert client.put("/api/alerts/disk", json={"on": False}).status_code == 200
        assert client.put("/api/alerts/nothing", json={"on": False}).status_code == 404
        data = client.get("/api/doings").json()
        assert not data["routines"][0]["enabled"] and not data["alerts"]["disk"]
        assert client.delete(f"/api/routines/{r['id']}").status_code == 200
        assert client.delete(f"/api/routines/{r['id']}").status_code == 404
