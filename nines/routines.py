"""Routines: "study mode" opens the right apps, sets the volume and starts a timer, by name or at a set time.

The AI only turns the owner's words into steps once. The steps are checked when they are saved, and running them
later needs no AI. Only harmless things can be a step, because nobody may be there to say yes: nothing is
deleted, moved, sent or typed.
"""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timedelta
from urllib.parse import urlparse

from .computer import MEDIA_KEYS, ComputerError
from .memory import Memory
from .orders import _plain
from .reminders import _DIGITS, is_arabic

KINDS = {
    "open_app": "what = the app's name", "open_website": "what = the address", "open_file": "what = the path",
    "volume": "what = 0-100, mute or unmute", "media": "what = " + ", ".join(MEDIA_KEYS),
    "remind": "what = the text, minutes = how long after the start", "quiet": "no warnings for that many minutes",
    "lock": "lock the screen", "say": "what = a message to show the owner",
    "ask": "what = something to find out then and tell the owner, such as the weather, news, or whether something has "
           "happened, in their words with every condition (\"tell me only if ...\")"}
MAX_STEPS = 12
MAX_ROUTINES = 50
LATE = timedelta(minutes=30)  # if the laptop was asleep at that time
DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
_AR_DAYS = ("الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة", "السبت", "الأحد")
_GO = re.compile(r"^(?:start|run|begin|activate|enable|turn on|switch to|go to|enter|do|launch|open|"
                 r"شغل|شغلي|شغللي|ابدا|ابدئي|فعل|ادخل|ادخلي|اعمل|نفذ|افتح) (?:the |my )?")
_KIND = re.compile(r"^(?:وضع|روتين|مود) (?:ال)?| (?:mode|routine|مود)$")

# "when I say study mode, ..." has to end in a saved routine, whatever the AI says.
_DEFINES = re.compile(r"^(?:when(?:ever)? i say|(?:make|create|add|set up)(?: me)? (?:a |an )?(?:new )?(?:\w+ ){0,3}routine|"
                      r"لما (?:اقول|اقولك|اقوللك)|(?:اعمل|اعملي|ضيف)(?:لي)? روتين)")


def defines_routine(text: str) -> bool:
    return _DEFINES.match(_plain(text)) is not None


def _key(name: str) -> str:
    return _KIND.sub("", _plain(name)).strip()


class Routines:
    def __init__(self, memory: Memory, tz):
        self.memory = memory
        self.tz = tz
        with memory.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS routines (id INTEGER PRIMARY KEY, name TEXT NOT NULL, steps TEXT NOT NULL, "
                       "at TEXT NOT NULL DEFAULT '', days TEXT NOT NULL DEFAULT '', enabled INTEGER NOT NULL DEFAULT 1, "
                       "last_day TEXT NOT NULL DEFAULT '', created REAL NOT NULL)")

    # ---- saving ----
    def check(self, steps, computer) -> list[dict]:
        """The steps in a form that can be run. Raises ValueError with a message the AI can act on."""
        if not isinstance(steps, list) or not steps:
            raise ValueError("give at least one step.")
        if len(steps) > MAX_STEPS:
            raise ValueError(f"at most {MAX_STEPS} steps.")
        return [self._check(s, computer) for s in steps]

    @staticmethod
    def _check(step, computer) -> dict:
        kind = step.get("do") if isinstance(step, dict) else None
        if kind not in KINDS:
            raise ValueError(f"a step can only be one of: {', '.join(KINDS)}. For anything else, tell the owner it can't be in a routine.")
        what = " ".join(str(step.get("what") or "").split())[:400]
        if "[hidden" in what:
            raise ValueError("a step has something hidden for safety in it.")
        if kind in ("open_app", "open_file", "volume", "media", "lock") and not computer:
            raise ValueError("9S can't control this computer.")
        if kind in ("remind", "quiet"):
            try:
                minutes = float(str(step.get("minutes") or what).translate(_DIGITS))
            except ValueError:
                minutes = 0
            if not 1 <= minutes <= 1440:
                raise ValueError(f"'{kind}' needs minutes, 1 to 1440.")
            if kind == "remind" and not what:
                raise ValueError("'remind' needs what to remind about.")
            return {"do": kind, "minutes": round(minutes), **({"what": what} if kind == "remind" else {})}
        if kind == "lock":
            return {"do": kind}
        if not what:
            raise ValueError(f"'{kind}' needs 'what'.")
        try:
            if kind == "open_app":
                what = computer.find_app(what).name
            elif kind == "open_file":
                what = computer.short(computer.resolve(what, change=False))
        except ComputerError as exc:
            raise ValueError(str(exc)) from None
        if kind == "open_website":
            what = what if "://" in what else "https://" + what
            if urlparse(what).scheme not in ("http", "https") or "." not in (urlparse(what).hostname or ""):
                raise ValueError(f"'{what}' isn't a web address.")
        if kind == "volume":
            what = what.lower().translate(_DIGITS).strip(" %")
            if what not in ("mute", "unmute") and not (what.isdigit() and int(what) <= 100):
                raise ValueError("the volume must be 0-100, mute or unmute.")
        if kind == "media" and what not in MEDIA_KEYS:
            raise ValueError(f"media can be: {', '.join(MEDIA_KEYS)}.")
        return {"do": kind, "what": what}

    def save(self, name: str, steps: list[dict], at: str = "", days=None) -> dict:
        """Steps must come from check(). A routine with the same name is replaced."""
        name = " ".join(str(name or "").split())[:60]
        if not _key(name) or "[hidden" in name:
            raise ValueError("give the routine a name.")
        at = str(at or "").strip().translate(_DIGITS)
        if at:
            try:
                at = f"{datetime.strptime(at, '%H:%M'):%H:%M}"
            except ValueError:
                raise ValueError("give the time as HH:MM, 24-hour.") from None
        chosen = {str(d).lower()[:3] for d in days or []}
        if chosen - set(DAYS):
            raise ValueError(f"days are: {', '.join(DAYS)}.")
        kept = ",".join(d for d in DAYS if d in chosen) if at and len(chosen) < 7 else ""
        # If its time today has already passed, the first run is tomorrow.
        now = datetime.now(self.tz)
        last = f"{now:%Y-%m-%d}" if at and f"{now:%H:%M}" >= at else ""
        old = next((r for r in self.all() if _key(r["name"]) == _key(name)), None)
        if not old and len(self.all()) >= MAX_ROUTINES:
            raise ValueError(f"there are already {MAX_ROUTINES} routines.")
        values = (name, json.dumps(steps, ensure_ascii=False), at, kept, last)
        with self.memory.transaction() as db:
            if old:
                db.execute("UPDATE routines SET name=?, steps=?, at=?, days=?, last_day=?, enabled=1 WHERE id=?", (*values, old["id"]))
                rid = old["id"]
            else:
                rid = db.execute("INSERT INTO routines(name, steps, at, days, last_day, created) VALUES (?,?,?,?,?,?)",
                                 (*values, time.time())).lastrowid
        return self.get(rid)

    # ---- finding ----
    def all(self) -> list[dict]:
        with self.memory.transaction() as db:
            rows = db.execute("SELECT * FROM routines ORDER BY id").fetchall()
        return [{**dict(r), "steps": json.loads(r["steps"]), "enabled": bool(r["enabled"])} for r in rows]

    def get(self, routine_id: int) -> dict | None:
        return next((r for r in self.all() if r["id"] == routine_id), None)

    def find(self, name: str) -> dict | None:
        return next((r for r in self.all() if _key(r["name"]) == _key(name)), None)

    def ordered(self, text: str) -> dict | None:
        """The routine, if the message is nothing but its name, or "start" and its name."""
        said = _plain(text)
        if len(said) > 90:
            return None
        for r in self.all():
            whole = _plain(r["name"])
            if said == whole or _GO.sub("", said, count=1) in (whole, _key(whole)) and said != _key(whole) \
                    or _KIND.search(said) and _key(said) == _key(whole):
                return r
        return None

    def delete(self, routine_id: int) -> bool:
        with self.memory.transaction() as db:
            return db.execute("DELETE FROM routines WHERE id=?", (routine_id,)).rowcount > 0

    def enable(self, routine_id: int, on: bool) -> bool:
        with self.memory.transaction() as db:
            return db.execute("UPDATE routines SET enabled=? WHERE id=?", (on, routine_id)).rowcount > 0

    def due(self, now: datetime | None = None) -> list[dict]:
        """Routines whose time has come. They are marked first, so a crash can't run one twice."""
        now = now or datetime.now(self.tz)
        today, found = f"{now:%Y-%m-%d}", []
        for r in self.all():
            if not r["at"] or not r["enabled"] or r["last_day"] == today or r["days"] and DAYS[now.weekday()] not in r["days"].split(","):
                continue
            hour, minute = map(int, r["at"].split(":"))
            start = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if start <= now < start + LATE:
                with self.memory.transaction() as db:
                    if db.execute("UPDATE routines SET last_day=? WHERE id=? AND last_day<>?", (today, r["id"], today)).rowcount:
                        found.append(r)
        return found

    # ---- in words ----
    @staticmethod
    def step_words(s: dict, arabic: bool) -> str:
        what, minutes = s.get("what", ""), s.get("minutes")
        ar, en = {
            "open_app": (f"فتح {what}", f"open {what}"), "open_website": (f"فتح {what}", f"open {what}"),
            "open_file": (f"فتح {what}", f"open {what}"),
            "volume": (("كتم الصوت" if what == "mute" else "تشغيل الصوت" if what == "unmute" else f"الصوت {what}%"),
                       (what if what in ("mute", "unmute") else f"volume {what}%")),
            "media": ({"play_pause": "تشغيل أو وقف الموسيقى"}.get(what, f"موسيقى: {what}"),
                      {"play_pause": "play or pause the music"}.get(what, f"media: {what}")),
            "remind": (f"تذكير بعد {minutes} دقيقة: {what}", f"remind after {minutes} min: {what}"),
            "quiet": (f"من غير تنبيهات {minutes} دقيقة", f"no warnings for {minutes} min"),
            "lock": ("قفل الشاشة", "lock the screen"), "say": (f"رسالة: {what}", f"message: {what}"),
            "ask": (f"أعرف وأقولك: {what}", f"find out: {what}")}[s["do"]]
        return ar if arabic else en

    def describe(self, r: dict, arabic: bool | None = None) -> str:
        arabic = is_arabic(r["name"]) if arabic is None else arabic
        steps = (" ← " if arabic else " → ").join(self.step_words(s, arabic) for s in r["steps"])
        return f"{r['name']}{self.when(r, arabic)}: {steps}"

    @staticmethod
    def when(r: dict, arabic: bool) -> str:
        if not r["at"]:
            return ""
        chosen = [DAYS.index(d) for d in r["days"].split(",") if d]
        if arabic:
            return f" ({'كل يوم' if not chosen else '، '.join(_AR_DAYS[d] for d in chosen)} الساعة {r['at']})"
        return f" ({'every day' if not chosen else ', '.join(DAYS[d].capitalize() for d in chosen)} at {r['at']})"

    @staticmethod
    def call(s: dict) -> tuple[str, dict] | None:
        """The tool that does this step. None for those that the agent does itself."""
        what = s.get("what", "")
        return {"open_app": ("open_app", {"name": what}), "open_website": ("open_website", {"url": what}),
                "open_file": ("open_file", {"path": what}),
                "volume": ("set_volume", {"mute": what == "mute"} if what in ("mute", "unmute") else {"level": int(what or 0) if what.isdigit() else 0}),
                "media": ("control_media", {"action": what}),
                "remind": ("set_reminder", {"text": what, "in_minutes": s.get("minutes")}),
                "lock": ("computer_power", {"action": "lock"})}.get(s["do"])
