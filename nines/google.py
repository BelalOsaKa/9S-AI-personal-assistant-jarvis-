"""Google Calendar and Gmail, without a Google Cloud project.

Calendar is read through its private iCal link, which can't change anything (events.py can). Gmail is read
(never changed) over IMAP and sends over SMTP, with an app password. Both secrets live in .env.
"""

from __future__ import annotations

import email
import email.policy
import imaplib
import logging
import re
import smtplib
import threading
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from email.header import decode_header, make_header
from email.message import EmailMessage
from email.utils import formataddr, make_msgid, parseaddr, parsedate_to_datetime
from urllib.parse import urlencode, urlparse
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

log = logging.getLogger("nines.google")
TIMEOUT = 25
REMINDER_UID = "9s-reminder-"  # 9S's own reminders in the calendar, so it doesn't warn about them twice


class GoogleError(Exception):
    """Something the owner can understand or fix. Never contains a secret."""


# ---------- Calendar ----------

class Calendar:
    CACHE_SECONDS = 300

    def __init__(self, urls: list[str], tz: ZoneInfo):
        self.urls = urls
        self.tz = tz
        self._cache: dict[str, tuple[float, object]] = {}
        self._lock = threading.Lock()

    def _load(self, url: str):
        import icalendar

        when, calendar = self._cache.get(url, (0.0, None))
        if calendar is not None and time.monotonic() - when < self.CACHE_SECONDS:
            return calendar
        parts = urlparse(url)
        if parts.scheme != "https" or parts.hostname != "calendar.google.com":
            raise GoogleError("GOOGLE_CALENDAR_ICS must be the https://calendar.google.com/... "
                              "'Secret address in iCal format'.")
        # Errors are rewritten, because the originals contain the secret link.
        try:
            resp = httpx.get(url, timeout=TIMEOUT)
        except httpx.HTTPError as exc:
            raise GoogleError(f"couldn't reach Google Calendar ({type(exc).__name__}).") from None
        if resp.status_code != 200:
            raise GoogleError(f"Google Calendar refused the link (HTTP {resp.status_code}). "
                              "Copy the secret address again into .env.")
        try:
            calendar = icalendar.Calendar.from_ical(resp.content)
        except ValueError:
            raise GoogleError("that link didn't return a calendar.") from None
        self._cache[url] = (time.monotonic(), calendar)
        return calendar

    def _sources(self, start: datetime, end: datetime):
        """The calendars to read, each with where it came from."""
        for url in self.urls:
            yield self._load(url), None

    def _note(self, source, component, event: dict) -> None:
        """For calendars that can be changed."""

    def events(self, first: date, days: int = 1, query: str = "") -> list[dict]:
        """Events from the start of `first`, in time order, repeating ones included."""
        import recurring_ical_events

        start = datetime(first.year, first.month, first.day, tzinfo=self.tz)
        end = start + timedelta(days=days)
        found = []
        with self._lock:
            for calendar, source in self._sources(start, end):
                for ev in recurring_ical_events.of(calendar).between(start, end):
                    if str(ev.get("STATUS", "")).upper() == "CANCELLED":
                        continue
                    begin, finish = ev.start, ev.end
                    all_day = not isinstance(begin, datetime)
                    if not all_day:
                        begin, finish = (t.astimezone(self.tz) if t.tzinfo else t.replace(tzinfo=self.tz)
                                         for t in (begin, finish))
                    found.append({"title": str(ev.get("SUMMARY", "")) or "(no title)", "all_day": all_day,
                                  "start": begin, "end": finish, "place": str(ev.get("LOCATION", "")),
                                  "reminder": str(ev.get("UID", "")).startswith(REMINDER_UID)})
                    self._note(source, ev, found[-1])
        words = query.lower().split()
        found = [e for e in found if all(w in f"{e['title']} {e['place']}".lower() for w in words)]
        return sorted(found, key=lambda e: (str(e["start"])[:10], not e["all_day"], str(e["start"])))

    @staticmethod
    def describe(e: dict) -> str:
        when = f"{e['start']:%A %Y-%m-%d}"
        when += " all day" if e["all_day"] else f" {e['start']:%H:%M}-{e['end']:%H:%M}"
        return f"{when} · {e['title'][:150]}" + (f" · at {e['place'][:100]}" if e["place"] else "")


def add_event_link(title: str, start: datetime, minutes: int, place: str, tz: str) -> str:
    """A link that opens Google Calendar with the event filled in. The owner presses Save."""
    end = start + timedelta(minutes=minutes)
    return "https://calendar.google.com/calendar/render?" + urlencode({
        "action": "TEMPLATE", "text": title, "location": place, "ctz": tz,
        "dates": f"{start:%Y%m%dT%H%M%S}/{end:%Y%m%dT%H%M%S}"})


# ---------- Gmail ----------

_LOGIN_MAIL = re.compile(
    r"verif|\botp\b|one[- ]time|passcode|(?:security|login|sign[- ]?in|access|confirmation|reset) code"
    r"|(?:رمز|كود)\s+(?:ال)?(?:تحقق|تفعيل|تأكيد|تاكيد|دخول|أمان|امان)", re.I)
_LINK = re.compile(r"(?:https?://|www\.)[^\s<>\"')\]]+", re.I)


def clean_email(subject: str, text: str) -> tuple[str, str]:
    """Remove what could open an account: links (password resets, tricks) keep only their site
    name, and login codes are hidden. The owner can open the mail itself to see them."""
    def site(m: re.Match) -> str:
        url = m.group(0) if "//" in m.group(0) else "https://" + m.group(0)
        try:
            return f"[link to {urlparse(url).hostname or 'a site'}]"
        except ValueError:
            return "[link]"

    secret = _LOGIN_MAIL.search(subject + "\n" + text) is not None
    out = []
    for part in (subject, text):
        part = _LINK.sub(site, part)
        if secret:
            part = re.sub(r"\b(?:[A-Z]{1,3}-)?\d{3,4}[ -]?\d{1,4}\b", "[hidden code]", part)
        out.append(part)
    return out[0], out[1]


def _words(raw) -> str:
    """A subject, name or file name in readable form. Some senders write it wrongly; then it stays as it came."""
    try:
        return " ".join(str(make_header(decode_header(str(raw)))).split())
    except Exception:  # the parser has many ways to give up, and one email must not hide the others
        return " ".join(str(raw).split())


def _header(msg, name: str) -> str:
    return _words(msg.get(name, ""))


def _body(msg) -> str:
    """The readable text. Tolerates messages that were cut off because they are long."""
    for kind in ("plain", "html"):
        for part in msg.walk():
            if part.get_content_type() != f"text/{kind}" or part.get_filename():
                continue
            data = part.get_payload(decode=True) or b""
            try:
                text = data.decode(part.get_content_charset() or "utf-8", "replace")
            except LookupError:  # unknown character set
                text = data.decode("utf-8", "replace")
            if kind == "html":
                soup = BeautifulSoup(text, "html.parser")
                for tag in soup(["script", "style", "head"]):
                    tag.decompose()
                text = soup.get_text("\n")
            text = "\n".join(" ".join(line.split()) for line in text.splitlines() if line.strip())
            if text:
                return text
    return ""


@dataclass
class Mail:
    id: str
    sender: str
    address: str
    subject: str
    date: str
    text: str
    files: list[str]
    message_id: str
    references: str


class Gmail:
    def __init__(self, address: str, password: str, tz: ZoneInfo, name: str = ""):
        self.address = address
        self.password = password.replace(" ", "")  # Google shows it in groups of four
        self.tz = tz
        self.name = name
        self.known: dict[str, Mail] = {}  # mails seen since 9S started, for replies

    def _connect(self) -> imaplib.IMAP4:
        return imaplib.IMAP4_SSL("imap.gmail.com", timeout=TIMEOUT)

    def _open(self) -> imaplib.IMAP4:
        try:
            box = self._connect()
        except OSError as exc:
            raise GoogleError(f"couldn't reach Gmail ({type(exc).__name__}).") from None
        try:
            box.login(self.address, self.password)
        except imaplib.IMAP4.error:
            box.shutdown()
            raise GoogleError("Gmail refused the login. Check GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env. "
                              "It must be an app password, not the normal one, and school accounts "
                              "often block them.") from None
        # "All Mail" has another name in every language, so find it by its mark.
        folder = "INBOX"
        for line in box.list()[1] or []:
            m = re.match(rb'\(([^)]*)\) (?:"[^"]*"|NIL) (.+)$', line or b"")
            if m and b"\\All" in m.group(1):
                folder = m.group(2).decode()
        if box.select(folder, readonly=True)[0] != "OK":  # read-only: mails stay unread
            raise GoogleError("couldn't open the mailbox.")
        return box

    def _fetch(self, box: imaplib.IMAP4, uid: str, size: int) -> Mail | None:
        data = box.uid("FETCH", uid, f"(BODY.PEEK[]<0.{size}>)")[1]
        raw = next((d[1] for d in data or [] if isinstance(d, tuple)), None)
        if raw is None:
            return None
        try:
            mail = self._read(uid, raw)
        except Exception as exc:
            log.warning("an email couldn't be read: %s", type(exc).__name__)
            mail = Mail(uid, "unknown sender", "", "(this email is written wrongly and can't be read)", "unknown date", "", [], "", "")
        self.known[uid] = mail
        return mail

    def _read(self, uid: str, raw: bytes) -> Mail:
        msg = email.message_from_bytes(raw, policy=email.policy.compat32)
        name, address = parseaddr(_header(msg, "From"))
        # A mail can ask for replies to go elsewhere; that address is the one used and shown.
        address = parseaddr(_header(msg, "Reply-To"))[1] or address
        try:
            when = parsedate_to_datetime(msg.get("Date", "")).astimezone(self.tz).strftime("%A %Y-%m-%d %H:%M")
        except (ValueError, TypeError):
            when = "unknown date"
        subject, text = clean_email(_header(msg, "Subject") or "(no subject)", _body(msg))
        files = [_words(f) for p in msg.walk() if (f := p.get_filename())]
        return Mail(uid, name or address, address, subject, when, text, files,
                    " ".join(str(msg.get("Message-ID", "")).split()), " ".join(str(msg.get("References", "")).split()))

    def search(self, query: str = "in:inbox", limit: int = 8) -> list[Mail]:
        """Newest first. The query works like the search box in Gmail."""
        box = self._open()
        try:
            box.literal = (" ".join(query.split()) or "in:inbox").encode()
            status, data = box.uid("SEARCH", "CHARSET", "UTF-8", "X-GM-RAW")
            if status != "OK":
                raise GoogleError("Gmail didn't understand that search.")
            uids = (data[0] or b"").decode().split()[-limit:][::-1]
            return [m for uid in uids if (m := self._fetch(box, uid, 30_000))]
        except (imaplib.IMAP4.error, OSError) as exc:
            raise GoogleError(f"reading Gmail failed ({type(exc).__name__}).") from None
        finally:
            self._close(box)

    def read(self, uid: str) -> Mail:
        if not uid.isdigit():
            raise GoogleError("that is not an email id. Use check_email first.")
        box = self._open()
        try:
            mail = self._fetch(box, uid, 400_000)
        except (imaplib.IMAP4.error, OSError) as exc:
            raise GoogleError(f"reading Gmail failed ({type(exc).__name__}).") from None
        finally:
            self._close(box)
        if not mail:
            raise GoogleError("no email with that id. Use check_email first.")
        return mail

    @staticmethod
    def _close(box: imaplib.IMAP4) -> None:
        try:
            box.logout()
        except (imaplib.IMAP4.error, OSError):
            pass

    def send(self, to: str, subject: str, body: str, reply_to: Mail | None = None) -> None:
        msg = EmailMessage()
        msg["From"] = formataddr((self.name, self.address))
        msg["To"] = to
        msg["Subject"] = " ".join(subject.split())
        msg["Message-ID"] = make_msgid(domain=self.address.split("@")[-1])  # not this computer's name
        if reply_to and reply_to.message_id:
            msg["In-Reply-To"] = reply_to.message_id
            msg["References"] = f"{reply_to.references} {reply_to.message_id}".strip()
        msg.set_content(body)
        try:
            with smtplib.SMTP_SSL("smtp.gmail.com", 465, local_hostname="localhost", timeout=TIMEOUT) as server:
                server.login(self.address, self.password)
                server.send_message(msg)
        except smtplib.SMTPAuthenticationError:
            raise GoogleError("Gmail refused the login, so nothing was sent.") from None
        except smtplib.SMTPRecipientsRefused:
            raise GoogleError("Gmail refused that address, so nothing was sent.") from None
        except (smtplib.SMTPException, OSError) as exc:
            raise GoogleError(f"sending failed ({type(exc).__name__}). "
                              "Check your Sent folder before trying again.") from None
