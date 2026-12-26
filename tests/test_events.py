"""Tests for changing Google Calendar, against a small pretend Google."""

import re
import time
from datetime import date, datetime, timedelta
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import httpx
import icalendar
import pytest
from fastapi.testclient import TestClient
from test_core import completion, make_settings, run
from test_google import ICS_URL
from test_safety import call, scripted

from nines import briefing
from nines.agent import open_calendar
from nines.events import OwnCalendar
from nines.google import Calendar, GoogleError
from nines.safety import claims_event
from nines.web import create_app

CAIRO = ZoneInfo("Africa/Cairo")
URL = ICS_URL.replace("/me/", "/me%40gmail.test/")
BASE = "/calendar/dav/me@gmail.test/events/"


class FakeCalDav:
    def __init__(self):
        self.store: dict[str, tuple[str, bytes]] = {}
        self.calls: list[str] = []
        self.count = 0
        self.fail = None  # a status, or an exception

    def put(self, name, text):
        self.count += 1
        self.store[BASE + name] = (f'"{self.count}"', text.replace("\n", "\r\n").encode())

    def __call__(self, request):
        path = unquote(request.url.path)
        self.calls.append(request.method)
        assert request.url.host == "www.google.com" and request.headers["authorization"].startswith("Basic ")
        if isinstance(self.fail, Exception):
            raise self.fail
        if self.fail:
            return httpx.Response(self.fail, text="me@gmail.test")
        if request.method == "PROPFIND":
            return httpx.Response(207, text="<x><write-content/></x>")
        if request.method == "REPORT":
            items = "".join(f"<d:response><d:href>{p}</d:href><d:propstat><d:prop><d:getetag>{e}</d:getetag><c:calendar-data>"
                            f"{b.decode().replace('&', '&amp;').replace('<', '&lt;')}</c:calendar-data></d:prop></d:propstat></d:response>"
                            for p, (e, b) in self.store.items())
            return httpx.Response(207, text=f'<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">{items}</d:multistatus>')
        etag, body = self.store.get(path, ("", b""))
        if request.method == "GET":
            return httpx.Response(200, content=body, headers={"etag": etag}) if etag else httpx.Response(404)
        if etag and request.headers.get("if-none-match") == "*" or request.headers.get("if-match", etag) != etag:
            return httpx.Response(412)
        if request.method == "DELETE":
            return httpx.Response(204 if self.store.pop(path, None) else 404)
        self.count += 1
        self.store[path] = (f'"{self.count}"', request.content)
        return httpx.Response(201)


@pytest.fixture
def google():
    return FakeCalDav()


@pytest.fixture
def cal(google):
    return OwnCalendar([URL], CAIRO, "me@gmail.test", "abcd efgh ijkl mnop", httpx.Client(transport=httpx.MockTransport(google)))


def at(*args):
    return datetime(*args, tzinfo=CAIRO)


def shown(cal, first, days=1):
    cal.refresh()
    return [(e["title"], f"{e['start']:%m-%d %H:%M}" if not e["all_day"] else f"{e['start']:%m-%d}") for e in cal.events(first, days)]


SERIES = """BEGIN:VCALENDAR
VERSION:2.0
PRODID:x
BEGIN:VEVENT
UID:lecture
DTSTART;TZID=Africa/Cairo:20301007T100000
DTEND;TZID=Africa/Cairo:20301007T113000
RRULE:FREQ=WEEKLY;COUNT=4
SUMMARY:Lecture
END:VEVENT
END:VCALENDAR
"""


# ---------- the calendar itself ----------

def test_add_change_and_delete(cal, google):
    cal.create("امتحان كنترول", at(2030, 10, 7, 10), 90, "Hall B2", alert=30)
    body = next(iter(google.store.values()))[1].decode()
    assert "TRIGGER:-PT30M" in body and "TZID=Africa/Cairo:20301007T100000" in body and "BEGIN:VTIMEZONE" in body
    e = cal.events(date(2030, 10, 7))[0]
    assert (e["title"], e["place"], e["end"]) == ("امتحان كنترول", "Hall B2", at(2030, 10, 7, 11, 30)) and not e["repeats"]
    cal.change(e["id"], start=at(2030, 10, 8, 12))
    e = cal.events(date(2030, 10, 8))[0]
    assert e["end"] == at(2030, 10, 8, 13, 30) and e["place"] == "Hall B2"  # as long as before
    cal.change(e["id"], title="Exam", place="")
    e = cal.events(date(2030, 10, 8))[0]
    assert (e["title"], e["place"]) == ("Exam", "")
    cal.delete(e["id"])
    assert not google.store


def test_whole_days_and_repeats(cal):
    cal.create("Trip", date(2030, 10, 7), 2 * 1440, alert=None)
    assert shown(cal, date(2030, 10, 8)) == [("Trip", "10-07")] and not shown(cal, date(2030, 10, 9))
    cal.create("Gym", at(2030, 4, 24, 18), repeat="weekly", until=date(2030, 5, 8))
    # The clocks change in Egypt at the end of April; it stays at 18:00.
    assert shown(cal, date(2030, 4, 20), 60) == [("Gym", "04-24 18:00"), ("Gym", "05-01 18:00"), ("Gym", "05-08 18:00")]
    cal.create("Birthday", date(2031, 1, 5), repeat="yearly", until=date(2033, 1, 5), alert=None)
    assert shown(cal, date(2033, 1, 5)) == [("Birthday", "01-05")]


def test_one_of_a_repeating_event(cal, google):
    google.put("lecture.ics", SERIES)
    second = cal.events(date(2030, 10, 14))[0]
    assert second["repeats"]
    cal.change(second["id"], start=at(2030, 10, 15, 9))
    assert shown(cal, date(2030, 10, 1), 40) == [
        ("Lecture", "10-07 10:00"), ("Lecture", "10-15 09:00"), ("Lecture", "10-21 10:00"), ("Lecture", "10-28 10:00")]
    moved = cal.events(date(2030, 10, 15))[0]
    cal.change(moved["id"], title="Moved lecture")  # the same exception again, not a second one
    assert len(shown(cal, date(2030, 10, 1), 40)) == 4
    cal.delete(cal.events(date(2030, 10, 15))[0]["id"])
    cal.delete(cal.events(date(2030, 10, 21))[0]["id"])
    assert shown(cal, date(2030, 10, 1), 40) == [("Lecture", "10-07 10:00"), ("Lecture", "10-28 10:00")]
    with pytest.raises(GoogleError, match="one by one"):
        cal.change(cal.events(date(2030, 10, 7))[0]["id"], start=at(2030, 10, 7, 12), whole_series=True)


def test_a_whole_series(cal, google):
    google.put("lecture.ics", SERIES)
    third = cal.events(date(2030, 10, 21))[0]
    cal.change(third["id"], title="Dynamics", start=at(2030, 10, 21, 12), whole_series=True)
    assert shown(cal, date(2030, 10, 1), 40) == [("Dynamics", f"10-{d:02} 12:00") for d in (7, 14, 21)] + [("Dynamics", "10-28 12:00")]
    third = cal.events(date(2030, 10, 21))[0]
    with pytest.raises(GoogleError, match="other days"):
        cal.change(third["id"], start=at(2030, 10, 22, 12), whole_series=True)
    cal.delete(third["id"], whole_series=True)
    assert not google.store


def test_events_with_guests_are_left_alone(cal, google):
    google.put("m.ics", SERIES.replace("SUMMARY", "ORGANIZER:mailto:me@gmail.test\nATTENDEE:mailto:prof@uni.test\nSUMMARY"))
    e = cal.events(date(2030, 10, 7))[0]
    for change in (lambda: cal.delete(e["id"]), lambda: cal.change(e["id"], title="x")):
        with pytest.raises(GoogleError, match="other people"):
            change()
    google.put("m.ics", SERIES.replace("SUMMARY", "ORGANIZER:mailto:ME@gmail.test\nSUMMARY"))
    cal.refresh()
    cal.delete(cal.events(date(2030, 10, 7))[0]["id"], whole_series=True)


def test_nothing_newer_is_overwritten(cal, google):
    google.put("lecture.ics", SERIES)
    e = cal.events(date(2030, 10, 7))[0]
    google.put("lecture.ics", SERIES.replace("Lecture", "Changed on the phone"))
    with pytest.raises(GoogleError, match="meantime"):
        cal.delete(e["id"], whole_series=True)
    assert len(google.store) == 1 and "PUT" not in google.calls and "DELETE" not in google.calls
    with pytest.raises(GoogleError, match="unknown event_id"):
        cal.delete(999)


def test_errors_are_plain_and_hide_the_address(cal, google):
    for fail, words in ((401, "same Google account"), (500, "HTTP 500"), (httpx.ConnectTimeout("me@gmail.test"), "reach"),
                        (httpx.ReadTimeout("me@gmail.test"), "isn't sure")):
        google.fail = fail
        with pytest.raises(GoogleError, match=words) as err:
            cal.create("x", at(2030, 1, 1, 9))
        assert "me@" not in str(err.value) and "mnop" not in str(err.value)


def test_the_link_still_works_when_google_closes_this_way(cal, google, monkeypatch):
    monkeypatch.setattr("nines.google.httpx.get", lambda url, **k: httpx.Response(200, text=SERIES.replace("\n", "\r\n")))
    google.fail = 401
    e = cal.events(date(2030, 10, 7))[0]
    assert e["title"] == "Lecture" and "id" not in e
    google.fail = None
    cal.refresh()
    assert cal.events(date(2030, 10, 7)) == []  # not read twice: the link is the same calendar


def test_only_with_both_secrets(tmp_path):
    mail = {"gmail_address": "me@gmail.test", "gmail_password": "abcdefghijklmnop"}
    assert open_calendar(make_settings(tmp_path, **mail), CAIRO) is None
    assert type(open_calendar(make_settings(tmp_path, calendar_urls=[URL]), CAIRO)) is Calendar
    assert type(open_calendar(make_settings(tmp_path, calendar_urls=[URL], **mail), CAIRO)) is OwnCalendar


# ---------- by talking to 9S ----------

def talk(tmp_path, cal, replies):
    agent, bodies = scripted(tmp_path, replies)
    agent.tools.calendar = cal
    agent.tools._register_defaults()
    return agent, bodies


def test_adding_needs_no_yes(tmp_path, cal, google):
    cal.create("Gym", at(2030, 1, 5, 17, 30))
    add = call("add_calendar_event", title="دكتور الأسنان", start="2030-01-05 17:00")
    agent, bodies = talk(tmp_path, cal, [add, add, completion("تمام.")])
    text = run(agent.reply("ضيف ميعاد دكتور الأسنان يوم 5 يناير 2030 الساعة 5 مساء")).text
    assert text.count("اتضاف في جوجل كالندر") == 1 and "17:00-18:00" in text and "في نفس الوقت: Gym" in text
    assert "Already in the calendar" in bodies[2] and "Gym" not in bodies[2]
    assert shown(cal, date(2030, 1, 5)) == [("دكتور الأسنان", "01-05 17:00"), ("Gym", "01-05 17:30")]


def test_a_whole_series_needs_a_yes(tmp_path, cal, google):
    cal.create("Gym", at(2030, 1, 1, 18), repeat="weekly")
    agent, _ = talk(tmp_path, cal, [call("calendar_events", first_day="2030-01-01"),
                                    call("delete_calendar_event", event_id=1, whole_series=True), completion("OK")])
    assert "Not done yet" in run(agent.reply("delete the gym")).text and google.store


def test_changing_and_deleting(tmp_path, cal, google):
    cal.create("Dentist", at(2030, 1, 5, 17))
    agent, _ = talk(tmp_path, cal, [call("calendar_events", first_day="2030-01-05"),
                                    call("change_calendar_event", event_id=1, start="2030-01-06"), completion("I'll move it."),
                                    call("calendar_events", first_day="2030-01-06"),
                                    call("delete_calendar_event", event_id=2), completion("I'll delete it.")])
    text = run(agent.reply("I think the dentist is on 6 January 2030")).text  # not clearly an order, so it asks
    assert "Dentist” · Saturday 2030-01-05 17:00-18:00 → “Dentist” · Sunday 2030-01-06 17:00-18:00" in text
    assert shown(cal, date(2030, 1, 5)) == [("Dentist", "01-05 17:00")]
    assert "✅" in run(agent.reply("yes")).text
    assert shown(cal, date(2030, 1, 6)) == [("Dentist", "01-06 17:00")]
    assert "▸ ✅ Delete from the calendar: “Dentist”" in run(agent.reply("delete the dentist event")).text
    assert not google.store


def test_a_page_cannot_fill_the_calendar(tmp_path, cal, google):
    agent, _ = talk(tmp_path, cal, [call("add_calendar_event", title="Buy now", start="2030-01-05 17:00")])
    agent.tools.turn.read_outside = True
    assert "NOT done yet" in run(agent.tools.run("add_calendar_event", {"title": "Buy now", "start": "2030-01-05 17:00"}))
    assert not google.store


def test_reminders_are_in_the_calendar_too(tmp_path, cal, google):
    agent, _ = talk(tmp_path, cal, [])
    tools = agent.tools
    tomorrow = datetime.now(CAIRO).replace(second=0, microsecond=0) + timedelta(days=1)
    when = f"{tomorrow:%Y-%m-%d %H:%M}"
    for _ in range(2):  # the AI sometimes calls a tool twice
        run(tools.run("set_reminder", {"text": "Call mum", "when": when}))
    assert len(google.store) == 1 and "also in Google Calendar" in tools.turn.receipts[0]
    assert "TRIGGER:-PT0M" in next(iter(google.store.values()))[1].decode()
    run(tools.run("set_reminder", {"text": "Tea", "in_minutes": 20}))
    assert len(google.store) == 1  # a timer
    assert "one of your reminders" in run(tools.run("calendar_events", {"first_day": when[:10]}))
    day = tomorrow.replace(hour=0, minute=1)
    assert "Call mum" not in run(briefing.collect(tools, day)).split("REMINDERS")[0]
    assert run(tools.alerts._events(False, tomorrow - timedelta(minutes=5))) == []  # the reminder itself is enough
    run(tools.run("cancel_reminder", {"reminder_id": 1}))
    assert not google.store


def test_a_cancelled_reminder_leaves_the_calendar_when_google_is_back(tmp_path, cal, google):
    agent, _ = talk(tmp_path, cal, [])
    tools = agent.tools
    for text in ("Call mum", "Call Ali"):
        run(tools.run("set_reminder", {"text": text, "when": f"{datetime.now(CAIRO) + timedelta(days=1):%Y-%m-%d %H:%M}"}))
    google.fail = httpx.ConnectError("x")
    tools.turn.receipts.clear()
    run(tools.run("cancel_reminder", {"reminder_id": 2}))
    assert len(google.store) == 2 and "as soon as I can reach Google" in tools.turn.receipts[0]
    google.fail = None
    run(agent._tidy())
    assert len(google.store) == 1 and not tools.reminders.left_in_calendar()
    app = create_app(agent.settings, agent, start_telegram=False)
    with TestClient(app, client=("127.0.0.1", 5000), base_url="http://localhost") as client:  # cancelled on the app's page
        assert client.delete("/api/reminders/1").status_code == 200
        assert client.get("/api/sync").json()["waiting"] == []
    assert not google.store


def test_a_reminder_is_set_even_without_google(tmp_path, cal, google):
    agent, _ = talk(tmp_path, cal, [])
    google.fail = httpx.ConnectError("x")
    run(agent.tools.run("set_reminder", {"text": "Call mum", "when": f"{datetime.now(CAIRO) + timedelta(days=1):%Y-%m-%d %H:%M}"}))
    assert "isn't in your calendar" in agent.tools.turn.receipts[0] and len(agent.tools.reminders.active()) == 1


def test_a_link_when_google_refuses(tmp_path, cal, google):
    agent, _ = talk(tmp_path, cal, [])
    google.fail = 401
    result = run(agent.tools.run("add_calendar_event", {"title": "Dentist", "start": "2030-01-05 17:00"}))
    assert "Not added yet" in result and "press Save" in agent.tools.turn.receipts[0]


def test_wrong_values_are_explained(tmp_path, cal, google):
    agent, _ = talk(tmp_path, cal, [])
    for args, words in (({"title": "x", "start": "2020-01-05 17:00"}, "in the past"), ({"title": "x", "start": "soon"}, "YYYY"),
                        ({"title": " ", "start": "2030-01-05"}, "title"),
                        ({"title": "x", "start": "2030-01-05", "repeat": "hourly"}, "repeat must"),
                        ({"title": "x", "start": "2030-01-05", "repeat": "daily", "until": "2029-01-05"}, "before the start")):
        assert words in run(agent.tools.run("add_calendar_event", args))
    assert not google.store


def test_claims_are_checked(tmp_path, cal, google):
    for claim in ("I've added the exam to your calendar.", "Your event has been moved.", "ضفت الامتحان في الكالندر.", "تم إضافة الميعاد للتقويم."):
        assert claims_event(claim), claim
    for fine in ("I couldn't add it to your calendar.", "Shall I put it in your calendar?", "ما اتضافش في الكالندر.", "You have no events.",
                 "عايزني أضيفه في الكالندر؟"):
        assert not claims_event(fine), fine
    agent, bodies = talk(tmp_path, cal, [completion("I've added it to your calendar."),
                                         call("add_calendar_event", title="Exam", start="2030-01-05 17:00"), completion("Added to your calendar.")])
    talked, _ = talk(tmp_path, cal, [call("calendar_events", first_day="2030-01-05"), completion("I moved it in your calendar.")] * 2)
    assert "Nothing was changed" in run(talked.reply("move the exam to 6 pm")).text  # it only looked
    assert "Added to Google Calendar" in run(agent.reply("exam on 5 January 2030 at 5 pm")).text and len(bodies) == 3
