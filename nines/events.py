"""Adding, changing and deleting events in the owner's Google Calendar.

Google's older CalDAV address accepts the same app password as Gmail, so this needs no Google Cloud project. It works on the
calendar whose secret link is in .env, if that belongs to GMAIL_ADDRESS (or is shared with it). If Google ever closes this
way in, reading goes on through the secret link and new events become a link that the owner saves.

Google's error texts and addresses never leave this file, because they contain the owner's email address.
"""

from __future__ import annotations

import logging
import re
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote, unquote
from xml.etree import ElementTree
from zoneinfo import ZoneInfo

import httpx
import icalendar

from .google import REMINDER_UID, Calendar, GoogleError

log = logging.getLogger("nines.events")
HOST = "https://www.google.com"
TIMEOUT = httpx.Timeout(20.0, connect=5.0)
REPEATS = {"none": None, "daily": {"freq": "daily"}, "weekly": {"freq": "weekly"}, "monthly": {"freq": "monthly"},
           "yearly": {"freq": "yearly"}}
_QUERY = ('<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><d:getetag/><c:calendar-data/></d:prop>'
          '<c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT"><c:time-range start="{0}" end="{1}"/>'
          '</c:comp-filter></c:comp-filter></c:filter></c:calendar-query>')
_RIGHTS = '<d:propfind xmlns:d="DAV:"><d:prop><d:current-user-privilege-set/></d:prop></d:propfind>'


class Unsure(GoogleError):
    """Google didn't answer in time, so the change may or may not have been made."""


@dataclass
class Entry:
    """One event as Google stores it. A repeating event is one entry, however often it happens."""
    href: str
    etag: str
    calendar: icalendar.Calendar


@dataclass
class Found:
    """An event the AI has seen, and may change by its number."""
    entry: Entry
    occurrence: date | datetime  # which one of a repeating event, by its original start
    event: dict


class OwnCalendar(Calendar):
    """The owner's calendar, which 9S can also change."""

    def __init__(self, urls: list[str], tz: ZoneInfo, address: str, password: str, client: httpx.Client | None = None):
        super().__init__(urls, tz)
        self._lock = threading.RLock()
        self.address = address
        self._auth = (address, password.replace(" ", ""))
        self._client = client or httpx.Client(timeout=TIMEOUT)
        self.name = calendar_id(urls[0])
        self._base = f"/calendar/dav/{quote(self.name, safe='')}/events/"
        self._entries: dict[tuple, tuple[float, list[Entry]]] = {}
        self._numbers: dict[tuple, int] = {}
        self.known: dict[int, Found] = {}

    # ---- talking to Google ----
    def _send(self, method: str, path: str, body: str | bytes = "", **headers) -> httpx.Response:
        if not path.startswith("/calendar/dav/"):
            raise GoogleError("Google gave an address that isn't a calendar.")
        try:
            resp = self._client.request(method, HOST + path, content=body, auth=self._auth, follow_redirects=False,
                                        headers={k.replace("_", "-"): v for k, v in headers.items()})
        except (httpx.ConnectError, httpx.ConnectTimeout):
            raise GoogleError("couldn't reach Google Calendar.") from None
        except httpx.HTTPError:
            if method in ("PUT", "DELETE"):
                raise Unsure("Google didn't answer in time, so it isn't sure whether the calendar was changed. "
                             "Look with calendar_events before trying again.") from None
            raise GoogleError("Google Calendar didn't answer.") from None
        if resp.status_code in (401, 403) or (resp.status_code == 404 and path == self._base):
            raise GoogleError("Google doesn't let 9S change this calendar. The link in GOOGLE_CALENDAR_ICS and GMAIL_ADDRESS "
                              "must belong to the same Google account.")
        return resp

    def check(self) -> None:
        """Raises GoogleError if events can't be added. Changes nothing."""
        resp = self._send("PROPFIND", self._base, _RIGHTS, Depth="0", Content_Type="application/xml")
        if resp.status_code != 207 or "write-content" not in resp.text:
            raise GoogleError("Google lets 9S read this calendar but not change it.")

    def refresh(self) -> None:
        with self._lock:
            self._entries.clear()
            self._cache.clear()

    def _load_entries(self, start: datetime, end: datetime) -> list[Entry]:
        when, entries = self._entries.get((start, end), (0.0, None))
        if entries is not None and time.monotonic() - when < self.CACHE_SECONDS:
            return entries
        resp = self._send("REPORT", self._base, _QUERY.format(*(f"{t.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}" for t in (start, end))),
                          Depth="1", Content_Type="application/xml")
        if resp.status_code != 207:
            raise GoogleError(f"Google Calendar couldn't be read (HTTP {resp.status_code}).")
        entries = []
        try:
            for item in ElementTree.fromstring(resp.content).iter("{DAV:}response"):
                data = item.findtext(".//{urn:ietf:params:xml:ns:caldav}calendar-data")
                if data and data.strip():
                    entries.append(Entry(item.findtext("{DAV:}href", ""), item.findtext(".//{DAV:}getetag", ""),
                                         icalendar.Calendar.from_ical(data.strip())))
        except (ElementTree.ParseError, ValueError):
            raise GoogleError("Google Calendar sent something 9S can't read.") from None
        if len(self._entries) > 20:
            self._entries.clear()
        self._entries[start, end] = (time.monotonic(), entries)
        return entries

    # ---- reading ----
    def _sources(self, start: datetime, end: datetime):
        try:
            entries = self._load_entries(start, end)
        except GoogleError as exc:
            log.warning("reading the calendar through its link instead: %s", exc)
            yield from super()._sources(start, end)
            return
        for entry in entries:
            yield entry.calendar, entry
        for url in self.urls:
            if calendar_id(url) != self.name:
                yield self._load(url), None

    def _note(self, entry: Entry | None, component, event: dict) -> None:
        if entry is None:
            return
        original = component.get("RECURRENCE-ID")
        occurrence = original.dt if original is not None else component.start
        key = (entry.href, str(occurrence))
        event["id"] = self._numbers.setdefault(key, len(self._numbers) + 1)
        event["repeats"] = any("RRULE" in c or "RDATE" in c for c in entry.calendar.walk("VEVENT"))
        self.known[event["id"]] = Found(entry, occurrence, event)

    def find(self, event_id) -> Found:
        try:
            return self.known[int(event_id)]
        except (KeyError, ValueError, TypeError):
            raise GoogleError("unknown event_id. Call calendar_events first and use its id.") from None

    # ---- changing ----
    def create(self, title: str, start: date | datetime, minutes: int = 60, place: str = "", repeat: str = "none",
               until: date | None = None, alert: int | None = 15, reminder: bool = False) -> str:
        """Returns the new event's own name, for `remove`."""
        name = (REMINDER_UID if reminder else "9s-event-") + uuid.uuid4().hex
        event = icalendar.Event()
        event.add("uid", name)
        event.add("summary", title)
        self._time(event, start, minutes)
        if place:
            event.add("location", place)
        if rule := REPEATS[repeat]:
            if until:  # must be of the same kind as the start
                last = until if not isinstance(start, datetime) else \
                    datetime(until.year, until.month, until.day, 23, 59, tzinfo=self.tz).astimezone(timezone.utc)
                rule = {**rule, "until": last}
            event.add("rrule", rule)
        if alert is not None:
            alarm = icalendar.Alarm()
            alarm.add("action", "DISPLAY")
            alarm.add("description", title)
            alarm["TRIGGER"] = icalendar.vText(f"-PT{alert}M")  # the library writes 0 as P0D, which not every program reads
            event.add_component(alarm)
        calendar = icalendar.Calendar()
        calendar.add("prodid", "-//9S//EN")
        calendar.add("version", "2.0")
        calendar.add_component(event)
        self._put(self._base + name + ".ics", calendar, If_None_Match="*")
        return name

    def remove(self, name: str) -> None:
        """Delete something 9S itself added. It doesn't matter if the owner already did."""
        resp = self._send("DELETE", self._base + quote(name, safe="") + ".ics")
        self.refresh()
        if resp.status_code not in (200, 204, 404, 410):
            raise GoogleError(f"Google Calendar refused (HTTP {resp.status_code}).")

    def change(self, event_id, title: str = "", start: date | datetime | None = None, minutes: int | None = None,
               place: str | None = None, whole_series: bool = False) -> None:
        found = self.find(event_id)
        entry = self._current(found)
        if found.event["repeats"] and not whole_series:
            target = self._one(entry.calendar, found.occurrence)
        else:
            target = self._main(entry.calendar)
        old = found.event
        if start is not None or minutes is not None:
            begin = start if start is not None else old["start"]
            length = minutes if minutes is not None else int((old["end"] - old["start"]).total_seconds() // 60)
            if found.event["repeats"] and whole_series:
                self._move_series(entry.calendar, target, old["start"], begin, length)
            else:
                self._time(target, begin, length)
        for key, value in (("summary", title or None), ("location", place)):
            if value is not None:
                for component in entry.calendar.walk("VEVENT") if whole_series else [target]:
                    component.pop(key, None)
                    if value:
                        component.add(key, value)
        self._stamp(target)
        self._put(entry.href, entry.calendar, If_Match=entry.etag)

    def delete(self, event_id, whole_series: bool = False) -> None:
        found = self.find(event_id)
        entry = self._current(found)
        if found.event["repeats"] and not whole_series:
            main = self._main(entry.calendar)
            entry.calendar.subcomponents = [c for c in entry.calendar.subcomponents if not self._is(c, found.occurrence)]
            main.add("exdate", self._like(main, found.occurrence))
            self._stamp(main)
            self._put(entry.href, entry.calendar, If_Match=entry.etag)
            return
        self._done(self._send("DELETE", entry.href, If_Match=entry.etag))

    def check_change(self, event_id) -> Found:
        """The event, if 9S may change it. Google would write to the guests, so those are left to the owner."""
        found = self.find(event_id)
        people = []
        for c in found.entry.calendar.walk("VEVENT"):
            guests = c.get("ATTENDEE", [])
            people += guests if isinstance(guests, list) else [guests]
            people += [c["ORGANIZER"]] if "ORGANIZER" in c else []
        mine = {self.address.lower(), self.name.lower()}
        if any(re.sub("^mailto:", "", str(p), flags=re.I).lower() not in mine for p in people):
            raise GoogleError("other people are in that event, and Google would write to them. The owner has to change it "
                              "in Google Calendar.")
        return found

    # ---- the parts of an event ----
    def _current(self, found: Found) -> Entry:
        """Read it again, so nothing that changed since the owner saw it is overwritten."""
        self.check_change(found.event["id"])
        resp = self._send("GET", found.entry.href)
        if resp.status_code in (404, 410):
            raise GoogleError("that event isn't in the calendar any more.")
        etag = resp.headers.get("etag", found.entry.etag)
        if resp.status_code != 200 or etag.removeprefix("W/") != found.entry.etag.removeprefix("W/"):
            self.refresh()
            raise GoogleError("that event has changed in the meantime. Look at it again with calendar_events.")
        return Entry(found.entry.href, etag, icalendar.Calendar.from_ical(resp.content))

    @staticmethod
    def _main(calendar: icalendar.Calendar):
        events = calendar.walk("VEVENT")
        return next((c for c in events if "RECURRENCE-ID" not in c), events[0])

    @staticmethod
    def _is(component, occurrence) -> bool:
        original = component.get("RECURRENCE-ID")
        return original is not None and _moment(original.dt) == _moment(occurrence)

    @staticmethod
    def _like(main, moment):
        """The same moment, written the way this event writes its start."""
        start = main["DTSTART"].dt
        if not isinstance(start, datetime):
            return moment.date() if isinstance(moment, datetime) else moment
        return moment.astimezone(start.tzinfo) if start.tzinfo else moment.replace(tzinfo=None)

    def _one(self, calendar: icalendar.Calendar, occurrence):
        """One occurrence of a repeating event, as an exception that can be changed alone."""
        for c in calendar.walk("VEVENT"):
            if self._is(c, occurrence):
                return c
        main = self._main(calendar)
        one = icalendar.Event.from_ical(main.to_ical())
        for key in ("RRULE", "RDATE", "EXDATE", "EXRULE"):
            one.pop(key, None)
        length = main.end - main.start
        for key, value in (("DTSTART", self._like(main, occurrence)), ("DTEND", self._like(main, occurrence) + length)):
            one.pop(key, None)
            one.add(key, value)
        one.pop("DURATION", None)
        one.add("recurrence-id", self._like(main, occurrence))
        calendar.add_component(one)
        return one

    def _move_series(self, calendar, main, old, new, minutes: int) -> None:
        if isinstance(old, datetime) != isinstance(new, datetime) or \
                (isinstance(old, datetime) and old.date() != new.date()) or (not isinstance(old, datetime) and old != new):
            raise GoogleError("a whole series can only move to another time of the day. For other days, delete it and add it again.")
        if any("RECURRENCE-ID" in c or "EXDATE" in c for c in calendar.walk("VEVENT")) and old != new:
            raise GoogleError("some of these events were moved or deleted one by one, so the whole series can't move at once. "
                              "Delete it and add it again, or change them one by one.")
        first = main.start
        if isinstance(first, datetime):
            first = first.astimezone(self.tz) if first.tzinfo else first.replace(tzinfo=self.tz)
            first = first.replace(hour=new.hour, minute=new.minute, second=0)
        self._time(main, first, minutes)

    def _time(self, event, start: date | datetime, minutes: int) -> None:
        for key in ("DTSTART", "DTEND", "DURATION"):
            event.pop(key, None)
        if isinstance(start, datetime):
            start = start.astimezone(self.tz) if start.tzinfo else start.replace(tzinfo=self.tz)
            # Through UTC, so it lasts as long as it should on the night the clocks change.
            end = (start.astimezone(timezone.utc) + timedelta(minutes=minutes)).astimezone(self.tz)
        else:
            end = start + timedelta(days=max(1, minutes // 1440))
        event.add("dtstart", start)
        event.add("dtend", end)

    @staticmethod
    def _stamp(event) -> None:
        number = int(event.pop("SEQUENCE", 0)) + 1
        event.add("sequence", number)

    def _put(self, path: str, calendar: icalendar.Calendar, **headers) -> None:
        now = datetime.now(timezone.utc)
        for event in calendar.walk("VEVENT"):
            event.pop("DTSTAMP", None)
            event.add("dtstamp", now)
        calendar.add_missing_timezones()
        self._done(self._send("PUT", path, calendar.to_ical(), Content_Type="text/calendar; charset=utf-8", **headers))

    def _done(self, resp: httpx.Response) -> None:
        self.refresh()
        if resp.status_code in (404, 409, 410, 412):
            raise GoogleError("that event has changed in the meantime. Look at it again with calendar_events.")
        if resp.status_code not in (200, 201, 204):
            raise GoogleError(f"Google Calendar refused the change (HTTP {resp.status_code}). Nothing was changed.")


def calendar_id(url: str) -> str:
    m = re.search(r"/ical/([^/]+)/", url)
    return unquote(m[1]).lower() if m else ""


def _moment(t: date | datetime):
    return t.astimezone(timezone.utc) if isinstance(t, datetime) and t.tzinfo else t
