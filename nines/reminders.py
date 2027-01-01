"""Reminders: saved in 9s.db, so they survive a restart.

When one is due it appears in the chat (the web app picks it up there) and goes to the
outbox, which the Telegram bot empties. If Telegram can't be reached, it tries again later.
Reminders only go off while 9S is running; ones missed meanwhile arrive when it starts.
"""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from .memory import Memory

REPEATS = {"": 0, "daily": 1, "weekly": 7}
LATE_SECONDS = 5 * 60
MAX_ACTIVE = 200
_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩", "0123456789")
AR_DAYS = ("الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد")


_MEETS = (r"(?:appointment|interview|meeting|exam|midterm|quiz|flight|train|class|lecture|viva|defen[cs]e)",
          r"(?:ميعاد|موعد|مقابل[ةه]|انترفيو|[اإ]متحان|كويز|اجتماع|ميتنج|طيار[ةه]|رحل[ةه]|محاضر[ةه]|سكشن|مناقش[ةه])")
# The owner tells about an appointment, and doesn't say at what time 9S has to speak up.
_APPOINTMENT = re.compile(
    rf"\b(?:i have|i['’]ve got|i got|we have|there['’]?s|there is|my|remind me (?:of|about)(?: the| an?)?)(?: [\w-]+){{0,4}}? {_MEETS[0]}\b"
    r"|\b(?:i have|i['’]ve got)(?: [\w-]+){0,3}? (?:doctor|dentist)\b"
    rf"|(?<!\w)(?:عندي|عندنا|ورايا|ورانا|معايا|فيه|ليا)(?: \w+){{0,3}}? (?:ال)?{_MEETS[1]}|(?:فكر|ذكر)ني ب(?:ال)?{_MEETS[1]}|(?<!\w)عندي (?:ال)?دكتور", re.I)
_SAID_WHEN = re.compile(r"\b(?:before|earlier|ahead|remind me (?:\w+ )?(?:at|in|to)|wake me)\b|قبل|(?:فكر|ذكر|نبه|صح)\w* (?:\w+ )?(?:الساع[ةه]|بعد|على الساع[ةه])", re.I)
_HOUR_WORDS = ("twelve|اتناشر|إتناشر", "one|واحد[ةه]", "two|[اإ]?تنين|اثنين", "three|تلات[ةه]|ثلاث[ةه]", "four|[اأ]ربع[ةه]", "five|خمس[ةه]", "six|ست[ةه]", "seven|سبع[ةه]",
               "eight|تماني[ةه]|ثماني[ةه]", "nine|تسع[ةه]", "ten|عشر[ةه]", "eleven|حداشر|[اإ]حداشر")


def before_appointment(said: str, text: str, when: str, now: datetime) -> tuple[str, str, str]:
    """A reminder is no use when the appointment has started. So: the reminder's text and its time an hour earlier, and the
    appointment's own time, which is empty if |said|, the owner's message, isn't about one or says when to remind."""
    try:
        start = datetime.strptime(when.strip().replace("T", " ")[:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return text, when, ""
    said = said.translate(_DIGITS)
    hour = start.hour % 12
    early = start - timedelta(hours=1)
    if not _APPOINTMENT.search(said) or _SAID_WHEN.search(said) or early < now.replace(tzinfo=None) + timedelta(minutes=5) or \
            not re.search(rf"(?<!\d)(?:{hour or 12}|{start.hour})(?!\d)|(?<!\w)(?:{_HOUR_WORDS[hour]})(?!\w)", said, re.I):  # the AI did it already
        return text, when, ""
    return text if re.search(r"\d", text) else f"{text} ({start:%H:%M})", f"{early:%Y-%m-%d %H:%M}", f"{start:%H:%M}"


def is_arabic(text: str) -> bool:
    return re.search(r"[ؠ-ي]", text) is not None


class Reminders:
    def __init__(self, memory: Memory, tz: ZoneInfo):
        self.memory = memory
        self.tz = tz
        with memory.transaction() as db:
            # status: active, done or cancelled
            db.execute("CREATE TABLE IF NOT EXISTS reminders (id INTEGER PRIMARY KEY, text TEXT NOT NULL, "
                       "due REAL NOT NULL, repeat TEXT NOT NULL DEFAULT '', "
                       "status TEXT NOT NULL DEFAULT 'active', created REAL NOT NULL)")
            if "event" not in {r["name"] for r in db.execute("PRAGMA table_info(reminders)")}:
                # its name in Google Calendar, if it is there too
                db.execute("ALTER TABLE reminders ADD COLUMN event TEXT NOT NULL DEFAULT ''")
            db.execute("CREATE TABLE IF NOT EXISTS outbox "
                       "(id INTEGER PRIMARY KEY, text TEXT NOT NULL, created REAL NOT NULL)")

    def when(self, due: float, arabic: bool = False) -> str:
        t = datetime.fromtimestamp(due, self.tz)
        day = AR_DAYS[t.weekday()] if arabic else t.strftime("%A")
        return f"{day} {t:%Y-%m-%d %H:%M}"

    def describe(self, r: dict, arabic: bool = False) -> str:
        repeat = {"daily": " (كل يوم)" if arabic else " (every day)",
                  "weekly": " (كل أسبوع)" if arabic else " (every week)"}.get(r["repeat"], "")
        return f"#{r['id']} · {self.when(r['due'], arabic)}{repeat} · {r['text']}"

    def add(self, text: str, when: str = "", in_minutes: float | None = None, repeat: str = "") -> dict:
        """Raises ValueError with a message the AI can act on."""
        text = " ".join(str(text or "").split())[:500]
        repeat = str(repeat or "").lower()
        repeat = "" if repeat in ("none", "once") else repeat
        now = time.time()
        if not text:
            raise ValueError("say what the reminder is about.")
        if repeat not in REPEATS:
            raise ValueError("repeat must be none, daily or weekly.")
        if in_minutes:
            due = now + float(in_minutes) * 60
        else:
            try:
                t = datetime.fromisoformat(str(when).strip().translate(_DIGITS))
            except ValueError:
                raise ValueError("give the time as 'YYYY-MM-DD HH:MM', or use in_minutes.") from None
            due = (t if t.tzinfo else t.replace(tzinfo=self.tz)).timestamp()
        if due < now - 60:
            raise ValueError(f"that time is in the past. Now it is {self.when(now)}.")
        if due > now + 5 * 366 * 86400:
            raise ValueError("that is more than 5 years away.")
        with self.memory.transaction() as db:
            same = db.execute("SELECT * FROM reminders WHERE status='active' AND text=? AND repeat=? "
                              "AND abs(due-?)<60", (text, repeat, due)).fetchone()
            if same:  # the AI sometimes calls a tool twice
                return dict(same)
            if db.execute("SELECT count(*) FROM reminders WHERE status='active'").fetchone()[0] >= MAX_ACTIVE:
                raise ValueError(f"there are already {MAX_ACTIVE} active reminders.")
            cur = db.execute("INSERT INTO reminders(text, due, repeat, created) VALUES (?,?,?,?)",
                             (text, due, repeat, now))
            return {"id": cur.lastrowid, "text": text, "due": due, "repeat": repeat, "event": ""}

    def active(self) -> list[dict]:
        with self.memory.transaction() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM reminders WHERE status='active' ORDER BY due").fetchall()]

    def in_calendar(self, reminder_id: int, event: str) -> None:
        with self.memory.transaction() as db:
            db.execute("UPDATE reminders SET event=? WHERE id=?", (event, reminder_id))

    def cancel(self, reminder_id: int) -> dict | None:
        with self.memory.transaction() as db:
            row = db.execute("SELECT * FROM reminders WHERE id=? AND status='active'",
                             (reminder_id,)).fetchone()
            if row:
                db.execute("UPDATE reminders SET status='cancelled' WHERE id=?", (reminder_id,))
        return dict(row) if row else None

    def left_in_calendar(self) -> list[dict]:
        """Cancelled reminders that are still in Google Calendar, so the phone would ring."""
        with self.memory.transaction() as db:
            return [dict(r) for r in db.execute(
                "SELECT * FROM reminders WHERE status='cancelled' AND event!=''").fetchall()]

    def _next(self, due: float, repeat: str, now: float) -> float:
        # Adding days to a local time keeps the clock time when daylight saving changes.
        t = datetime.fromtimestamp(due, self.tz)
        while t.timestamp() <= now:
            t += timedelta(days=REPEATS[repeat])
        return t.timestamp()

    def fire_due(self, conversation: str, to_outbox: bool, now: float | None = None) -> list[str]:
        """Deliver everything that is due. Saving the message and marking the reminder happen
        together, so a crash can't lose one or send it twice."""
        now = now or time.time()
        sent = []
        with self.memory.transaction() as db:
            due = db.execute("SELECT * FROM reminders WHERE status='active' AND due<=? ORDER BY due",
                             (now,)).fetchall()
            for r in due:
                arabic = is_arabic(r["text"])
                text = f"🔔 {'تذكير' if arabic else 'Reminder'}: {r['text']}"
                if now - r["due"] > LATE_SECONDS:
                    was = self.when(r["due"], arabic)
                    text += (f"\n(كان ميعاده {was}، بس 9S ماكانش شغال)" if arabic
                             else f"\n(It was due {was}, but 9S wasn't running.)")
                if r["repeat"]:
                    db.execute("UPDATE reminders SET due=? WHERE id=?",
                               (self._next(r["due"], r["repeat"], now), r["id"]))
                else:
                    db.execute("UPDATE reminders SET status='done' WHERE id=?", (r["id"],))
                self._deliver(db, conversation, text, to_outbox, now)
                sent.append(text)
        return sent

    @staticmethod
    def _deliver(db, conversation: str, text: str, to_outbox: bool, now: float) -> None:
        db.execute("INSERT INTO messages(conversation, channel, role, content, created) "
                   "VALUES (?,'reminder','assistant',?,?)", (conversation, text, now))
        if to_outbox:
            db.execute("INSERT INTO outbox(text, created) VALUES (?,?)", (text, now))

    def deliver(self, conversation: str, text: str, to_outbox: bool) -> None:
        """Send the owner a message they didn't ask for just now, e.g. the morning briefing."""
        with self.memory.transaction() as db:
            self._deliver(db, conversation, text, to_outbox, time.time())

    def outbox(self) -> list[dict]:
        with self.memory.transaction() as db:
            return [dict(r) for r in db.execute("SELECT * FROM outbox ORDER BY id").fetchall()]

    def outbox_sent(self, item_id: int) -> None:
        with self.memory.transaction() as db:
            db.execute("DELETE FROM outbox WHERE id=?", (item_id,))
