"""Tests for Calendar, Gmail, the briefing and the Telegram owner. Nothing here uses the internet:
Gmail is a tiny local server that speaks IMAP, and sending is captured."""

import imaplib
import json
import re
import socketserver
import threading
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


# ---------- telegram owner ----------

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
