"""Tests for the problems found in the second review of the project."""

import asyncio
import json
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx
import pytest
from test_computer import FakeComputer
from test_core import completion, make_agent, make_settings, run
from test_safety import call
from test_screen import FakeWindows
from test_study import world  # noqa: F401  (fixture)

from nines.alerts import Alerts
from nines.computer import ComputerError
from nines.llm import Router
from nines.memory import Memory
from nines.screen import Screen, find_window
from nines.tools import Toolbox, _schema
from nines.windows_ui import Window

CAIRO = ZoneInfo("Africa/Cairo")
ROOT = Path(__file__).parent.parent
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="computer control is for Windows")


def toolbox(tmp_path, site=None, **more):
    client = httpx.AsyncClient(transport=httpx.MockTransport(site)) if site else None
    return Toolbox(Memory(tmp_path / "t.db"), "Africa/Cairo", client=client, **more)


# ---------- web pages ----------

def test_a_huge_file_behind_a_link_is_not_downloaded(tmp_path, monkeypatch):
    monkeypatch.setattr("nines.tools._is_public_host", lambda host: True)
    sent = []

    async def endless():
        for _ in range(1000):
            sent.append(1)
            yield b"<p>words</p>" * 10_000  # 120 MB in all

    def site(request):
        kind = "video/mp4" if request.url.path == "/film" else "text/html; charset=utf-8"
        return httpx.Response(200, headers={"content-type": kind}, content=endless())

    tools = toolbox(tmp_path, site)
    assert "not a text page" in run(tools.page("https://a.org/film"))
    assert len(sent) <= 1
    sent.clear()
    title, url, text = run(tools.page("https://a.org/page"))  # a page without an end: its beginning is enough
    assert text.startswith("words") and len(sent) < 50


def test_a_badly_written_page_is_only_an_unreadable_page(tmp_path, monkeypatch):
    monkeypatch.setattr("nines.tools._is_public_host", lambda host: True)
    deep = "<div>" * 30_000 + "text" + "</div>" * 30_000
    tools = toolbox(tmp_path, lambda r: httpx.Response(200, html=deep))
    page = run(tools.page("https://a.org/deep"))
    assert isinstance(page, tuple) or page.startswith("Error")


def test_arabic_pages_are_read_with_their_own_letters(tmp_path, monkeypatch):
    monkeypatch.setattr("nines.tools._is_public_host", lambda host: True)
    html = '<html><head><meta http-equiv="Content-Type" content="text/html; charset=windows-1256"><title>الطقس</title></head><p>الجو حر النهارده</p>'
    tools = toolbox(tmp_path, lambda r: httpx.Response(200, headers={"content-type": "text/html"}, content=html.encode("cp1256")))
    title, _, text = run(tools.page("https://a.org/weather"))
    assert (title, "الجو حر النهارده" in text) == ("الطقس", True)


def make_pdf(pages: int) -> bytes:
    import ctypes
    import io

    import pypdfium2 as pdfium
    import pypdfium2.raw as raw
    doc = pdfium.PdfDocument.new()
    font = raw.FPDFText_LoadStandardFont(doc.raw, b"Helvetica")
    for n in range(pages):
        page = doc.new_page(595, 842)
        for line in range(30):
            obj = raw.FPDFPageObj_CreateTextObj(doc.raw, font, 11.0)
            words = f"Page {n + 1} line {line}: silicon cells reach 26 percent".encode("utf-16-le") + b"\0\0"
            raw.FPDFText_SetText(obj, ctypes.cast(words, ctypes.POINTER(ctypes.c_ushort)))
            raw.FPDFPageObj_Transform(obj, 1, 0, 0, 1, 40, 800 - line * 18)
            raw.FPDFPage_InsertObject(page.raw, obj)
        raw.FPDFPage_GenerateContent(page.raw)
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def test_a_pdf_on_the_internet_can_be_read(tmp_path, monkeypatch):
    monkeypatch.setattr("nines.tools._is_public_host", lambda host: True)
    pdf = make_pdf(12)
    answers = {"/paper.pdf": ("application/pdf", pdf), "/broken.pdf": ("application/pdf", b"not a pdf"), "/file.zip": ("application/zip", b"x")}
    tools = toolbox(tmp_path, lambda r: httpx.Response(200, headers={"content-type": answers[r.url.path][0]}, content=answers[r.url.path][1]))
    title, url, text = run(tools.page("https://a.org/paper.pdf"))
    assert (title, url) == ("paper.pdf", "https://a.org/paper.pdf")
    assert text.startswith("[page 1]") and "silicon cells reach 26 percent" in text and text.endswith("[...cut...]")
    assert "no text in that PDF" in run(tools.page("https://a.org/broken.pdf"))
    assert "not a text page" in run(tools.page("https://a.org/file.zip"))


def test_two_pdfs_at_once_do_not_crash_9s(tmp_path):
    """PDFium isn't made for threads. In another process, because a crash would end the tests too."""
    (tmp_path / "a.pdf").write_bytes(make_pdf(12))
    code = """
import sys, threading, time
from nines.pdf_text import read_pdf
right, end = read_pdf(sys.argv[1]), time.monotonic() + 6
def work():
    while time.monotonic() < end:
        assert read_pdf(sys.argv[1]) == right
threads = [threading.Thread(target=work) for _ in range(4)]
[t.start() for t in threads]; [t.join() for t in threads]
print("fine")
"""
    done = subprocess.run([sys.executable, "-c", code, str(tmp_path / "a.pdf")], capture_output=True, text=True, cwd=ROOT, timeout=60)
    assert done.stdout.strip() == "fine" and not done.stderr, done.stderr[-500:]


# ---------- what an AI sends ----------

@windows_only
def test_empty_values_from_an_ai_are_the_same_as_none(tmp_path):
    tools = toolbox(tmp_path, computer=FakeComputer(tmp_path / "home"))
    (tmp_path / "home/Documents/physics.txt").write_text("x")
    assert "physics.txt" in run(tools.run("find_files", '{"query": "physics", "folder": null, "kind": null}'))


def test_asking_for_a_yes_does_not_hold_up_everything_else(tmp_path):
    tools = toolbox(tmp_path)

    def slow(**_):
        time.sleep(0.6)
        return "Delete a big folder"

    async def nothing(**_):
        return "done"
    tools.register(_schema("big_thing", "x", {}, []), nothing, confirm=slow)
    gaps = []

    async def clock():
        while True:
            before = time.monotonic()
            await asyncio.sleep(0.02)
            gaps.append(time.monotonic() - before)

    async def both():
        ticking = asyncio.create_task(clock())
        await asyncio.sleep(0.1)
        result = await tools.run("big_thing", "{}")
        await asyncio.sleep(0.1)
        ticking.cancel()
        return result
    assert "NOT done yet" in run(both())
    assert max(gaps) < 0.3


# ---------- memory ----------

def test_the_same_arabic_word_is_found_in_every_spelling(tmp_path):
    memory = Memory(tmp_path / "m.db")
    memory.add_fact("امتحان الفيزياء يوم الأحد في مدرج الهندسة")
    memory.add_message("main", "user", "قابلت أحمد في المكتبة على القهوة")
    for words in ("الاحد", "احد", "هندسه", "مدرج الهندسه", "فيزياء"):
        assert memory.search_facts(words), words
    for words in ("احمد", "المكتبه", "مكتبة", "علي القهوه"):
        assert memory.search_messages(words), words
    assert not memory.search_facts("كيمياء")


def test_an_older_memory_gets_the_new_search(tmp_path):
    memory = Memory(tmp_path / "m.db")
    memory.add_fact("امتحان الفيزياء يوم الأحد")
    memory.add_message("main", "user", "قابلت أحمد")
    memory.close()
    db = sqlite3.connect(tmp_path / "m.db")  # as the version before wrote it
    for table, column in (("messages", "content"), ("facts", "text")):
        db.execute(f"INSERT INTO {table}_fts({table}_fts) VALUES ('delete-all')")
        db.execute(f"INSERT INTO {table}_fts(rowid, {column}) SELECT id, {column} FROM {table}")
    db.execute("DELETE FROM kv WHERE key='search_version'")
    db.commit()
    db.close()
    memory = Memory(tmp_path / "m.db")
    fact = memory.search_facts("الاحد")[0]
    assert memory.search_messages("احمد")
    assert memory.delete_fact(fact["id"]) and not memory.search_facts("الاحد")
    with memory.transaction() as db:
        db.execute("INSERT INTO facts_fts(facts_fts) VALUES ('integrity-check')")


# ---------- studying ----------

def test_studying_stops_after_a_few_failures_of_any_kind(world, monkeypatch):  # noqa: F811
    async def broken(*_):
        raise RuntimeError("something unexpected")
    monkeypatch.setattr(world.study, "_study", broken)
    world.study.add("solar cells", False)
    told, now = "", time.time()
    for _ in range(10):
        try:
            told = run(world.study.work(now)) or told
        except RuntimeError:
            pass
        now += 86400
    assert world.study._rows("SELECT status FROM topics")[0]["status"] == "failed"
    assert "couldn't study" in told


# ---------- files ----------

@windows_only
def test_installed_programs_and_own_settings_cannot_be_deleted(tmp_path):
    pc = FakeComputer(tmp_path / "home", drives=[tmp_path])
    for name in ("AppData/Local/Programs/9S/9S.exe", "AppData/Roaming/9S/settings.json", "AppData/Local/Temp/old.txt"):
        path = tmp_path / "home" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("x")
    for name in ("AppData/Local/Programs/9S", "AppData/Local/Programs/9S/9S.exe", "AppData/Roaming/9S/settings.json", "AppData/Local/Programs",
                 "AppData/Local", "AppData"):
        with pytest.raises(ComputerError, match="installed program"):
            pc.plan_delete(str(tmp_path / "home" / name))
    assert pc.plan_delete(str(tmp_path / "home/AppData/Local/Temp/old.txt"))


# ---------- warnings and the calendar ----------

def test_two_events_with_one_name_are_told_once_each(tmp_path):
    now = datetime(2027, 1, 10, 9, 50, tzinfo=CAIRO)
    events = [{"title": "Lecture", "start": now + timedelta(minutes=m), "end": now + timedelta(minutes=m + 60), "all_day": False,
               "place": ""} for m in (5, 10)]
    tools = toolbox(tmp_path)
    tools.calendar = type("Cal", (), {"events": lambda self, day, days: events})()
    alerts = Alerts(tools.memory, tools)
    told = [len(run(alerts._events(False, now + timedelta(minutes=m)))) for m in range(4)]
    assert told == [2, 0, 0, 0]


# ---------- windows ----------

@windows_only
def test_windows_are_found_by_the_full_name_of_their_program():
    screen = Screen(FakeWindows(), pause=0)
    for name in ("Microsoft Word", "Mozilla Firefox", "Word", "the Word window"):
        started = time.monotonic()
        screen.do(screen.begin).result()
        text = screen.do(screen.use_window, name).result()
        assert text and time.monotonic() - started < 2, name
    assert screen.plan_close("Microsoft Word").title == "Letter - Word"
    assert find_window(screen.ui.windows(), ["the", "browser"]).title == "Shop - Firefox"
    # "word" is also in "password", but a whole word counts more, even if that window is further back.
    windows = [Window(8, "Change password - Firefox", program="firefox.exe", process=1), Window(9, "Letter - Word", program="winword.exe", process=2)]
    assert find_window(windows, ["word"]).handle == 9
    assert find_window(windows, ["excel"]) is None


# ---------- the AI services ----------

def test_a_rejected_tool_call_is_repaired(tmp_path):
    """Groq refuses an answer of its own model when an optional value is null, but sends what it wanted to do."""
    wanted = {"name": "find_files", "arguments": {"query": "physics", "folder": None, "kind": None}}
    asked = []

    def handler(request):
        asked.append(request.url.host)
        return httpx.Response(400, json={"error": {
            "message": "Tool call validation failed: parameters for tool find_files did not match schema: errors: [`/folder`: expected string, but got null]",
            "type": "invalid_request_error", "code": "tool_use_failed", "failed_generation": json.dumps(wanted)}})
    settings = make_settings(tmp_path)
    router = Router(settings.providers, settings.smart_order, settings.fast_order,
                    client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    tools = [_schema("find_files", "x", {"query": {"type": "string"}}, [])]
    reply = run(router.chat([{"role": "user", "content": "find physics"}], tools, "fast"))
    assert asked == ["groq.test"]
    assert json.loads(reply.tool_calls[0]["function"]["arguments"]) == {"query": "physics"}


def test_a_service_is_not_asked_again_for_what_is_too_long_for_it(tmp_path):
    asked = []

    def handler(request):
        asked.append(request.url.host)
        if request.url.host == "groq.test" and len(request.content) > 3000:
            return httpx.Response(413, json={"error": {"message": "Request too large: Limit 8000, Requested 8419"}})
        return completion("hello")
    settings = make_settings(tmp_path)
    router = Router(settings.providers, settings.smart_order, settings.fast_order,
                    client=httpx.AsyncClient(transport=httpx.MockTransport(handler)))

    def ask(length):
        asked.clear()
        run(router.chat([{"role": "user", "content": "x" * length}], None, "fast"))
        return [h.split(".")[0] for h in asked]
    assert ask(4000) == ["groq", "gemini"]
    assert ask(4000) == ["gemini"]
    assert ask(100) == ["groq"]  # and it doesn't rest for shorter ones


def test_what_was_done_is_remembered_even_if_the_ai_fails_afterwards(tmp_path):
    answers = [call("set_reminder", text="call Sara", in_minutes=30)]

    def handler(request):
        return answers.pop(0) if answers else httpx.Response(503, text="overloaded")
    agent = make_agent(tmp_path, handler)
    answer = run(agent.reply("remind me in 30 minutes to call Sara, and tell me a story about the sea", "web"))
    assert len(agent.reminders.active()) == 1
    assert "call Sara" in answer.text
    assert [m["role"] for m in agent.memory.recent("main", 10)] == ["user", "assistant"]


def test_tools_asked_for_at_the_very_end_still_give_an_answer(tmp_path):
    n = iter(range(100))

    def handler(request):  # an AI that never stops calling tools, also when it gets none
        return call("search_memory", query=f"word {next(n)}")
    agent = make_agent(tmp_path, handler)
    answer = run(agent.reply("what do you know about my holiday plans?", "web"))
    assert answer.text.strip() and "empty answer" not in answer.text
