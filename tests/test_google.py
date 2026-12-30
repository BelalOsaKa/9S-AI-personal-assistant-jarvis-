"""Tests for Calendar, Gmail, the briefing and the Telegram owner. Nothing here uses the internet:
Gmail is a tiny local server that speaks IMAP, and sending is captured."""

import asyncio
import imaplib
import json
import re
import socketserver
import threading
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

import httpx
import pytest
from test_core import completion, make_settings, run
from test_safety import call, scripted

from nines import briefing, google
from nines.agent import Agent
from nines.google import Calendar, Gmail, GoogleError, add_event_link, clean_email
from nines.memory import Memory
from nines.telegram_bot import TelegramBot

CAIRO = ZoneInfo("Africa/Cairo")
ICS_URL = "https://calendar.google.com/calendar/ical/me/private-abc123secret/basic.ics"
ICS = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:test
BEGIN:VEVENT
UID:1
DTSTART;TZID=Africa/Cairo:20301007T100000
DTEND;TZID=Africa/Cairo:20301007T113000
RRULE:FREQ=WEEKLY;COUNT=10
EXDATE;TZID=Africa/Cairo:20301014T100000
SUMMARY:محاضرة ديناميكا
LOCATION:Hall B2
END:VEVENT
BEGIN:VEVENT
UID:2
DTSTART:20301007T060000Z
DTEND:20301007T070000Z
SUMMARY:Gym
END:VEVENT
BEGIN:VEVENT
UID:3
DTSTART;VALUE=DATE:20301007
DTEND;VALUE=DATE:20301008
SUMMARY:Holiday
END:VEVENT
BEGIN:VEVENT
UID:4
DTSTART:20301007T080000Z
DTEND:20301007T090000Z
STATUS:CANCELLED
SUMMARY:Cancelled thing
END:VEVENT
END:VCALENDAR
""".replace("\n", "\r\n")

MAILS = {
    "11": "From: =?utf-8?b?2KPYrdmF2K8=?= <ahmed@uni.test>\r\nTo: me@gmail.test\r\nSubject: Lab report\r\n"
          "Date: Mon, 07 Oct 2030 08:00:00 +0000\r\nMessage-ID: <abc@uni.test>\r\n"
          "Content-Type: text/plain; charset=utf-8\r\n\r\nPlease send the report by Thursday.\r\n",
    "12": "From: Bank <no-reply@bank.test>\r\nSubject: Your verification code\r\n"
          "Date: Mon, 07 Oct 2030 09:00:00 +0000\r\nContent-Type: text/html; charset=utf-8\r\n\r\n"
          "<style>x{}</style><p>Use 482 913 or G-552211</p>"
          "<a href='#'>https://bank.test/reset?token=SECRETTOKEN</a>\r\n",
}


class FakeGmail(socketserver.StreamRequestHandler):
    """Just enough IMAP for what google.py uses. Records the searches."""
    searches: list = []
    commands: list = []

    def handle(self):
        self.say("* OK hi")
        while line := self.rfile.readline().decode().strip():
            tag, rest = line.split(" ", 1)
            self.commands.append(rest)
            if rest.startswith("CAPABILITY"):
                self.say("* CAPABILITY IMAP4rev1")
            elif rest.startswith("LOGIN") and "apppassword" not in rest:
                self.say(f"{tag} NO [AUTHENTICATIONFAILED] Invalid credentials")
                continue
            elif rest.startswith("LIST"):  # Arabic Gmail: the folder has another name
                self.say('* LIST (\\HasNoChildren) "/" "INBOX"')
                self.say('* LIST (\\All \\HasNoChildren) "/" "[Gmail]/&BicGRA- &BicGRA-"')
            elif rest.startswith("EXAMINE"):
                self.say("* 2 EXISTS")
            elif m := re.search(r"X-GM-RAW \{(\d+)\}$", rest):
                self.say("+ go")
                self.searches.append(self.rfile.read(int(m.group(1))).decode())
                self.rfile.readline()
                self.say("* SEARCH 11 12")
            elif m := re.match(r"UID FETCH (\d+) ", rest):
                raw = MAILS.get(m.group(1), "").encode()
                if raw:
                    self.wfile.write(f"* 1 FETCH (UID {m.group(1)} BODY[]<0> {{{len(raw)}}}\r\n".encode() + raw + b")\r\n")
            elif rest.startswith("LOGOUT"):
                self.say("* BYE")
                self.say(f"{tag} OK")
                return
            self.say(f"{tag} OK done")

    def say(self, text):
        self.wfile.write(text.encode() + b"\r\n")


@pytest.fixture
def gmail(monkeypatch):
    FakeGmail.searches, FakeGmail.commands = [], []
    server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), FakeGmail)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(Gmail, "_connect", lambda self: imaplib.IMAP4("127.0.0.1", server.server_address[1]))
    yield Gmail("me@gmail.test", "appp assw ord", CAIRO, "Owner")
    server.shutdown()


@pytest.fixture
def sent(monkeypatch):
    box = []

    class FakeSMTP:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def login(self, user, password): assert password == "apppassword"
        def send_message(self, msg): box.append(msg)

    monkeypatch.setattr(google.smtplib, "SMTP_SSL", FakeSMTP)
    return box


@pytest.fixture
def calendar(monkeypatch):
    monkeypatch.setattr(google.httpx, "get", lambda url, **k: httpx.Response(200, content=ICS.encode()))
    return Calendar([ICS_URL], CAIRO)


# ---------- calendar ----------

def test_calendar_repeats_time_zones_and_order(calendar):
    lines = [calendar.describe(e) for e in calendar.events(date(2030, 10, 7))]
    assert lines == ["Monday 2030-10-07 all day · Holiday",
                     "Monday 2030-10-07 09:00-10:00 · Gym",  # 06:00 UTC is 09:00 in Cairo
                     "Monday 2030-10-07 10:00-11:30 · محاضرة ديناميكا · at Hall B2"]
    assert calendar.events(date(2030, 10, 14)) == []  # that week was skipped
    assert len(calendar.events(date(2030, 10, 7), 30, "ديناميكا")) == 4


def test_calendar_errors_never_show_the_secret_link(monkeypatch):
    def offline(url, **k):
        raise httpx.ConnectError(f"cannot connect to {url}")

    for get in (offline, lambda url, **k: httpx.Response(404), lambda url, **k: httpx.Response(200, text="hello")):
        monkeypatch.setattr(google.httpx, "get", get)
        with pytest.raises(GoogleError) as err:
            Calendar([ICS_URL], CAIRO).events(date(2030, 1, 1))
        assert "abc123secret" not in str(err.value)
    with pytest.raises(GoogleError):  # only Google's own address is opened
        Calendar(["https://evil.test/basic.ics"], CAIRO).events(date(2030, 1, 1))


def test_new_event_is_a_link_for_the_owner(tmp_path):
    agent, _ = scripted(tmp_path, [call("add_calendar_event", title="Dentist", start="2030-01-05 17:00"),
                                   completion("Here it is.")])
    text = run(agent.reply("add dentist on 5 Jan 2030 at 5 pm")).text
    assert "press Save" in text and "dates=20300105T170000%2F20300105T180000" in text
    assert "ctz=Africa%2FCairo" in add_event_link("x", datetime(2030, 1, 1), 5, "", "Africa/Cairo")


# ---------- reading mail ----------

def test_search_and_read_mail(gmail):
    mails = gmail.search("from:أحمد is:unread", 8)
    assert FakeGmail.searches == ["from:أحمد is:unread"]
    assert [m.id for m in mails] == ["12", "11"]  # newest first
    assert mails[1].sender == "أحمد" and mails[1].address == "ahmed@uni.test"
    assert mails[1].date == "Monday 2030-10-07 11:00" and "by Thursday" in mails[1].text
    assert gmail.read("11").subject == "Lab report"
    assert any("All" not in c and c.startswith("EXAMINE") for c in FakeGmail.commands)  # read-only
    assert not any(c.startswith(("SELECT", "STORE")) for c in FakeGmail.commands)
    with pytest.raises(GoogleError):
        gmail.read("99")
    with pytest.raises(GoogleError):
        gmail.read("1 (FLAGS)")


def test_login_mails_cannot_leak_codes_or_links(gmail):
    mail = gmail.read("12")
    assert "482" not in mail.text and "552211" not in mail.text and "SECRETTOKEN" not in mail.text
    assert "[link to bank.test]" in mail.text
    assert clean_email("Exam", "Room 1204 on 2030-10-07")[1] == "Room 1204 on 2030-10-07"


def test_wrong_password_gives_a_useful_message(gmail):
    gmail.password = "wrong-secret"
    with pytest.raises(GoogleError) as err:
        gmail.search()
    assert "app password" in str(err.value) and "wrong-secret" not in str(err.value)


# ---------- sending mail ----------

def connect(agent, gmail):
    agent.tools.gmail = gmail
    agent.tools._register_defaults()


def test_settings_switch_the_tools_on(tmp_path):
    def tools(**kw):
        agent = Agent.create(make_settings(tmp_path, docs_semantic=False, **kw))
        return {s["function"]["name"] for s in agent.tools.schemas}

    assert not {"calendar_events", "check_email", "send_email"} & tools()
    assert {"calendar_events", "check_email", "send_email"} <= tools(
        calendar_urls=[ICS_URL], gmail_address="me@gmail.test", gmail_password="x" * 16)


def test_email_is_shown_in_full_and_sent_only_after_yes(tmp_path, gmail, sent):
    agent, _ = scripted(tmp_path, [])
    connect(agent, gmail)
    replies = [call("check_email"), call("send_email", subject="Re: Lab report", body="Hi,\nI'll send it Thursday.",
                                         reply_to_id="11"), completion("Ready.")]
    agent.router.client = httpx.AsyncClient(transport=httpx.MockTransport(lambda r: replies.pop(0)))
    text = run(agent.reply("tell Ahmed I'll send the report on Thursday")).text
    for line in ("▸ ❓ Send an email to ahmed@uni.test", "▸ Hi,", "▸ I'll send it Thursday.", "Not done yet"):
        assert line in text
    assert not sent
    assert run(agent.reply("yes")).text == "✅ Done: Send an email to ahmed@uni.test"
    assert len(sent) == 1
    msg = sent[0]
    assert msg["To"] == "ahmed@uni.test" and msg["In-Reply-To"] == "<abc@uni.test>"
    assert msg.get_content() == "Hi,\nI'll send it Thursday.\n"


@pytest.mark.parametrize("args, problem", [
    ({"to": "ahmed@example.com"}, "never mentioned"),      # invented
    ({"to": "mum"}, "real email address"),
    ({"to": "a@x.test, b@x.test"}, "real email address"),
    ({"to": "boss@work.test", "body": "pw is [hidden password]"}, "hidden"),
    ({"reply_to_id": "999"}, "unknown"),
])
def test_bad_emails_are_not_even_offered(tmp_path, gmail, sent, args, problem):
    agent, _ = scripted(tmp_path, [])
    connect(agent, gmail)
    agent.tools.turn.seen = "write to boss@work.test"
    result = run(agent.tools.run("send_email", json.dumps({"subject": "Hi", "body": "Hello", **args})))
    assert result.startswith("Error") and problem in result and not agent.tools.turn.pending


# ---------- briefing ----------

def test_briefing_time_is_once_a_day(tmp_path):
    mem, other = Memory(tmp_path / "m.db"), Memory(tmp_path / "m.db")

    def at(day, hour, minute=0):
        return datetime(2030, 10, day, hour, minute, tzinfo=CAIRO)

    assert not briefing.is_time(mem, at(7, 7, 59), "08:00")
    assert briefing.is_time(mem, at(7, 8, 1), "08:00")
    assert not briefing.is_time(other, at(7, 8, 1), "08:00")  # a second running copy
    assert not briefing.is_time(mem, at(8, 13), "08:00")  # too late to be a morning briefing
    assert briefing.is_time(mem, at(9, 10), "08:00")
    assert not briefing.is_time(mem, at(10, 9), "") and not briefing.is_time(mem, at(10, 9), "25:99")


def test_briefing_gets_no_tools_and_survives_failures(tmp_path, gmail, calendar):
    agent, requests = scripted(tmp_path, [completion("Good morning!"), *[httpx.Response(500, text="down")] * 2])
    agent.tools.gmail, agent.tools.calendar = gmail, calendar
    now = datetime(2030, 10, 7, 8, tzinfo=CAIRO)
    assert run(briefing.write(agent.router, agent.tools, now, False)) == "☀️ Good morning!"
    assert "tools" not in json.loads(requests[0])
    assert all(x in requests[0] for x in ("Gym", "Lab report")) and "SECRETTOKEN" not in requests[0]
    gmail.password = "wrong-secret"
    for p in agent.router.providers.values():
        p[0].cooldown_until = 0
    plain = run(briefing.write(agent.router, agent.tools, now, False))  # no AI, no Gmail
    assert "Gym" in plain and "refused the login" in plain


def test_an_email_written_wrongly_does_not_hide_the_others(gmail, monkeypatch):
    bad = ("From: =?utf-8?b?2KPYrdmF2K8=?= <a@uni.test>\r\nSubject: =?utf-8?b?abc?= hello\r\nMIME-Version: 1.0\r\n"
           "Content-Type: multipart/mixed; boundary=x\r\n\r\n--x\r\nContent-Type: text/plain\r\n\r\nHi\r\n"
           "--x\r\nContent-Type: application/pdf; name=\"=?utf-8?b?abc?=\"\r\n\r\n\r\n--x--\r\n")
    monkeypatch.setitem(MAILS, "12", bad)
    broken, good = gmail.search()
    assert good.subject == "Lab report" and "hello" in broken.subject and broken.text == "Hi" and len(broken.files) == 1
    monkeypatch.setattr("nines.google._body", lambda msg: 1 / 0)  # something nobody thought of
    assert ["can't be read" in m.subject for m in gmail.search()] == [True, True]


def test_the_briefing_waits_for_the_internet(tmp_path, gmail, calendar):
    def no_net(request):
        raise httpx.ConnectError("x")
    agent, requests = scripted(tmp_path, [completion("Good morning!")])
    working, agent.router.client = agent.router.client, httpx.AsyncClient(transport=httpx.MockTransport(no_net))
    agent.tools.gmail, agent.tools.calendar = gmail, calendar
    now = datetime(2030, 10, 7, 8, tzinfo=CAIRO)
    write = lambda **kw: run(briefing.write(agent.router, agent.tools, now, False, **kw))  # noqa: E731
    with pytest.raises(briefing.NotYet) as later:
        write(wait_for_net=True)
    assert later.value.offline
    said = write()  # the last chance, or when the owner asks for it
    assert "no internet" in said and "couldn't read it" not in said and "no reminders" in said
    agent.router.client, gmail.password = working, "wrong-secret"
    with pytest.raises(briefing.NotYet) as later:
        write(wait_for_net=True, wait_for_all=True)
    assert not later.value.offline


def test_a_briefing_that_failed_is_tried_again_that_day(tmp_path, monkeypatch, gmail, calendar):
    agent, _ = scripted(tmp_path, [], briefing_time="08:00")
    agent.tools.gmail, agent.tools.calendar = gmail, calendar
    told, asked = [], []

    async def write(*args, wait_for_net, wait_for_all):
        asked.append((wait_for_net, wait_for_all))
        if len(asked) <= 5:
            raise briefing.NotYet(offline=len(asked) <= 2)
        return "Good morning"
    clock = iter([datetime(2030, 10, 7, 8, m, tzinfo=CAIRO) for m in range(0, 60, 3)])
    monkeypatch.setattr("nines.agent.datetime", type("Clock", (), {"now": staticmethod(lambda tz=None: next(clock))}))
    monkeypatch.setattr(briefing, "write", write)
    monkeypatch.setattr(briefing, "TRY_AGAIN_SECONDS", 0)
    agent.on_reminder = told.append

    async def wait():
        task = asyncio.create_task(agent._watch_briefing())
        for _ in range(100):
            await asyncio.sleep(0.01)
            if told:
                break
        task.cancel()
    run(wait())
    assert told == ["Good morning"] and asked[:5] == [(True, True)] * 5 and asked[5] == (True, False)  # not for ever
    monkeypatch.setattr(briefing, "TRY_AGAIN_SECONDS", 180)
    assert briefing.last_chance(datetime(2030, 10, 7, 11, 58, tzinfo=CAIRO), "08:00")
    assert not briefing.last_chance(datetime(2030, 10, 7, 11, 40, tzinfo=CAIRO), "08:00")


# ---------- telegram owner ----------

def old_orders(tmp_path, texts, replies=()):
    agent, requests = scripted(tmp_path, list(replies))
    bot, sent = TelegramBot(agent, "token", "7"), []

    async def fake_call(method, **params):
        if method == "sendMessage":
            sent.append(params["text"])
    bot.call = fake_call

    def message(text, hours=0.0, user=7):
        return {"date": int(time.time() - hours * 3600), "chat": {"id": user, "type": "private"}, "from": {"id": user}, "text": text}
    run(bot.handle_all([message(t, hours=20) for t in texts]))
    return bot, sent, requests, message


def test_old_orders_from_telegram_wait_for_a_yes(tmp_path):
    bot, sent, requests, message = old_orders(tmp_path, ["volume 100", "call Ali"], [completion("a"), completion("b"), completion("c")])
    assert len(sent) == 1 and "volume 100" in sent[0] and "Shall I do it now?" in sent[0] and not requests
    run(bot.handle_all([message("yes, do it")]))
    assert sent[1:] == ["a", "b"] and "volume 100" in requests[0] and "call Ali" in requests[1]
    run(bot.handle_all([message("yes")]))  # only once
    assert sent[3:] == ["c"]


@pytest.mark.parametrize("said, answer", [("no", "I shall leave it"), ("what time is it?", "five")])
def test_old_orders_are_dropped_without_a_yes(tmp_path, said, answer):
    bot, sent, requests, message = old_orders(tmp_path, ["volume 100"], [completion("five")])
    run(bot.handle_all([message(said)]))
    assert answer in sent[1] and not any("volume 100" in r for r in requests) and bot.old == []


def test_new_and_foreign_messages_are_as_before(tmp_path):
    bot, sent, requests, message = old_orders(tmp_path, [], [completion("hello")])
    run(bot.handle_all([message("volume 100", hours=20, user=5), message("volume 90", hours=20), message("hi", hours=0.05)]))
    assert sent[0] == "hello" and len(sent) == 2 and "volume 90" in sent[1] and "volume 100" not in sent[1]


def test_the_bot_goes_on_when_the_menu_cannot_be_set(tmp_path, monkeypatch):
    agent, _ = scripted(tmp_path, [])
    bot, asked = TelegramBot(agent, "token", "7"), []

    async def fake_call(method, **params):
        asked.append(method)
        if method == "setMyCommands":
            raise httpx.ConnectError("x")
        if method == "getUpdates":
            raise asyncio.CancelledError
        return {}
    bot.call = fake_call
    with pytest.raises(asyncio.CancelledError):
        run(bot._listen())
    assert asked == ["getMe", "setMyCommands", "getUpdates"]


def test_telegram_username_links_to_one_account(tmp_path):
    agent, _ = scripted(tmp_path, [completion("hello"), completion("again")])
    bot = TelegramBot(agent, "token", "@MyName")
    sent = []

    async def fake_call(method, **params):
        if method == "sendMessage":
            sent.append(params)

    bot.call = fake_call

    def message(user_id, username, kind="private"):
        run(bot.handle({"chat": {"id": user_id, "type": kind}, "text": "hi",
                        "from": {"id": user_id, "username": username}}))

    message(5, "stranger")
    message(7, "myname", "group")
    assert sent == [] and bot.owner_id == ""
    message(7, "myname")
    assert sent[0]["text"] == "hello" and bot.owner_id == "7"
    message(8, "MyName")  # someone who took over the username later
    assert len(sent) == 1
    message(7, "new_name")  # the owner, after changing theirs
    assert len(sent) == 2


# ---------- the connection check ----------

def test_the_check_shows_no_secrets(tmp_path):
    from types import SimpleNamespace

    from test_core import make_settings

    from nines.check import check_google
    from nines.google import GoogleError
    logins = []

    def check(calendar_urls=(), gmail_address="", gmail_password="", fail=None):
        def answer(*_):
            if fail:
                raise fail
            return ["private title"] * 3

        def gmail(address, password, tz):
            logins.append(password)
            return SimpleNamespace(search=answer)
        settings = make_settings(tmp_path, calendar_urls=list(calendar_urls), gmail_address=gmail_address, gmail_password=gmail_password)
        return check_google(settings, lambda urls, tz: SimpleNamespace(events=answer), gmail, lambda *a: SimpleNamespace(check=lambda: None))
    link, mail = "https://calendar.google.com/calendar/ical/me/private-abc/basic.ics", {"gmail_address": "me@gmail.com"}
    assert [line[:4] for line in check()] == ["[--]", "[--]"]
    assert "GMAIL_APP_PASSWORD is empty" in check(**mail)[1]
    out = check([link], gmail_password="abcd efgh ijkl mnop", **mail)
    assert "3 events" in out[0] and "3 unread" in out[1] and "private" not in "".join(out)
    assert "can add, change and delete" in out[2]
    logins.clear()
    assert "isn't an app password" in check(gmail_password="hunter22!", **mail)[1] and not logins
    assert "public address" in check([link.replace("private-abc", "public")])[0]
    assert "refused" in check([link], fail=GoogleError("refused"))[0]
    assert "abc" not in check([link], fail=ValueError(link))[0]
