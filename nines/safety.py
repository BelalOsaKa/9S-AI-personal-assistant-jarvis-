"""9S's safety layer. These rules are enforced by code, so they hold even if the AI
makes a mistake or a web page tries to trick it.

1. Redactor: passwords, card numbers, codes and keys are removed before text goes to an AI.
2. Approvals: risky actions are only prepared; they run after the owner answers "yes".
3. ActionLog: everything 9S does is written down (/log shows it).
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field

from .memory import Memory, normalize

# ---------- 1. hiding secrets ----------

_KEYS = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\bAIza[\w-]{30,}|\bAQ\.[\w-]{30,}"                      # Google
    r"|\b(?:sk|csk|gsk|nvapi|rk|pk)[-_][\w-]{20,}"             # AI providers, Stripe
    r"|\b(?:ghp|gho|ghs|ghu|github_pat)_\w{20,}|\bxox[abprs]-[\w-]{10,}|\bAKIA[0-9A-Z]{16}\b"
    r"|\b\d{8,10}:[A-Za-z0-9_-]{35}\b"                         # Telegram bot
    r"|\beyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{5,}",                # login token (JWT)
    re.S)
_URL_LOGIN = re.compile(r"(://[^\s/:@]+:)[^\s/@]+(@)")

_PASSWORD = re.compile(
    r"((?:\b(?:pass\s?word|passcode|passphrase|passwd|pwd)\b"
    r"|(?:باسورد|باسوورد|بسورد)|(?:كلمة|كلمه|كلمات)\s+(?:ال)?(?:سر|مرور)|الرقم السري))([^\n]{1,120})", re.I)
_LABELLED = re.compile(r"([^:=]{0,30}?[:=]\s*)(?!//)(\S{4,})(.*)")
_DATE_OR_TIME = re.compile(r"\d{1,4}([-/:.]\d{1,4}){1,2}$")
_CODE_WORDS = (
    r"(?:\b(?:otp|cvv|cvc)\b|\b(?:verification|security|login|confirmation|one[- ]time|2fa)\s+(?:code|password|pin)\b"
    r"|(?:رمز|كود)\s+(?:ال)?(?:تحقق|تفعيل|تأكيد|تاكيد|دخول|امان|أمان))")
_CODE_AFTER = re.compile(rf"({_CODE_WORDS}[^\d\n]{{0,25}})(\d{{3,8}})\b", re.I)
_CODE_BEFORE = re.compile(rf"\b(\d{{4,8}})(\s+(?:is your|هو|هي)\b[^\n]{{0,20}}?(?:code|otp|pin|رمز|كود))", re.I)
_PIN = re.compile(r"(\bpin\b[^\d\n]{0,12})(\d{4,6})\b", re.I)

_CARD = re.compile(r"(?<![\w/=.+-])[2-6٢-٦](?:[ -]?\d){12,18}(?![\w-])")
# Egyptian national ID: century, birth date, then 7 digits.
_NATIONAL_ID = re.compile(r"(?<![\w/=.-])[23٢٣]\d{2}(?:[0٠][1-9١-٩]|[1١][0-2٠-٢])"
                          r"(?:[0٠][1-9١-٩]|[12١٢]\d|[3٣][01٠١])\d{7}(?!\w)")


def _is_card(number: str) -> bool:
    """The checksum every real card number passes (Luhn)."""
    digits = [int(c) for c in number if c.isdigit()][::-1]
    return sum(d if i % 2 == 0 else (d * 2 - 9 if d > 4 else d * 2)
               for i, d in enumerate(digits)) % 10 == 0


def _hide_password(m: re.Match) -> str:
    label, rest = m.groups()

    def hide(word: str) -> str:
        core = word.rstrip(".,;:!?)\"'؟،؛")
        return word if not core or core.startswith("[hidden") else "[hidden password]" + word[len(core):]

    # "password: x" hides x, whatever it is.
    if labelled := _LABELLED.match(rest):
        before, value, after = labelled.groups()
        return label + before + hide(value) + after
    # Otherwise plain words are usually just talk ("my password is wrong"), so hide the first of
    # the next words that has a digit or a symbol ("my password for Facebook is abc123").
    words = re.split(r"(\s+)", rest)
    for i, word in enumerate(words[:13]):
        if (len(word) >= 4 and re.search(r"[\d@#$%^&*_+=~]|!\w", word)
                and not _DATE_OR_TIME.match(word.rstrip(".,!?؟،")) and "://" not in word):
            words[i] = hide(word)
            break
        if re.search(r"[.?؟]$", word):  # the sentence ended
            break
    return label + "".join(words)


class Redactor:
    def __init__(self, secrets: list[str] | None = None):
        # 9S's own keys (from .env) are hidden wherever they appear.
        self._known = sorted({s for s in secrets or [] if len(s) >= 8}, key=len, reverse=True)

    def clean(self, text: str) -> str:
        for secret in self._known:
            text = text.replace(secret, "[hidden key]")
        text = _KEYS.sub("[hidden key]", text)
        text = _URL_LOGIN.sub(r"\1[hidden password]\2", text)
        text = _PASSWORD.sub(_hide_password, text)
        text = _CODE_AFTER.sub(r"\1[hidden code]", text)
        text = _CODE_BEFORE.sub(r"[hidden code]\2", text)
        text = _PIN.sub(r"\1[hidden code]", text)
        text = _NATIONAL_ID.sub("[hidden ID number]", text)
        return _CARD.sub(lambda m: "[hidden card number]" if _is_card(m.group(0)) else m.group(0), text)


# ---------- 2. asking first ----------

# The words of an answer. Several can come together ("yes sir, go ahead and delete it"), but one word that isn't here
# makes the answer unclear ("yes but tomorrow"), and then nothing is done.
_YES = re.compile(r"yes|y|yeah|yep|yup|ya|ok|okay|okey|sure|confirm(?:ed)?|do|go|ahead|proceed|continue|definitely|absolutely|certainly|course|right|fine"
                  r"|correct|approved?|agreed?|aywa|aiwa|aywah|tamam|mashy|mashi|"
                  r"نعم|ا?يوه+|ايوا+|اها+|اه+|موافق|موافقه|ماشي|تمام|اوك|اوكي|اوكيه|اكيد|طبعا|نفذ|نفذها|نفذه|كمل|اتفضل|توكل|اعمل|اعملها|اعمله|اعملهم|عادي")
_NO = re.compile(r"no|n|nope|nah|cancel|stop|dont|don't|not|never|leave|keep|"
                 r"لا|لاء|لاا+|لأ|الغي|الغ|الغاء|الغيه|الغيها|بلاش|كنسل|متنفذش|ماتنفذش|متعملش|متعملهاش|متعملوش|ماتعملش|مش|اوعي|استني|وقف|سيبه|سيبها|سيبهم")
_FILLER = re.compile(r"please|pls|sir|boss|9s|thanks|thank|you|now|it|this|that|them|these|those|both|all|the|and|of|for|me|to|just|i|am|i'm|im|want|mind|yet|"
                     r"يا|من|فضلك|لو|سمحت|شكرا|دلوقتي|دلوقت|حالا|خلاص|بقي|ده|دي|دول|كله|كلهم|كلها|و|باشا|معلم|ريس|حبيبي|برنس|صاحبي|عايز|"
                     r"file|files|folder|email|mail|message|event|reminder|fact|routine|button|الملف|الفولدر|المجلد|الايميل|الرساله|الموعد|الحدث|المعلومه|الروتين|الزرار")
# "Delete it" and "send it" are a yes too, if that is what was asked.
_VERBS = {
    "delete": (re.compile(r"delete|remove|erase|trash|bin|امسح(?:ه|ها|هم)?|احذف(?:ه|ها|هم)?|شيل(?:ه|ها|هم)?"),
               {"delete_file", "delete_calendar_event", "forget", "delete_routine"}),
    "send": (re.compile(r"send|ابعت(?:ه|ها|هم)?|ارسل(?:ه|ها|هم)?"), {"send_email"}),
    "move": (re.compile(r"move|rename|انقل(?:ه|ها|هم)?|سمي(?:ه|ها)?"), {"move_file", "change_calendar_event"}),
    "change": (re.compile(r"change|update|reschedule|غير(?:ه|ها)?|عدل(?:ه|ها)?"), {"change_calendar_event", "update_fact"}),
    "save": (re.compile(r"save|add|remember|احفظ(?:ه|ها)?|ضيف(?:ه|ها)?|سجل(?:ه|ها)?"), {"remember", "add_calendar_event", "save_routine"}),
    "open": (re.compile(r"open|start|run|افتح(?:ه|ها)?|شغل(?:ه|ها)?"), {"open_app", "open_website", "run_routine", "use_window"}),
    "click": (re.compile(r"click|press|دوس|اضغط"), {"click", "press_key"}),
    "power": (re.compile(r"shut|shutdown|down|restart|reboot|sleep|turn|off|اقفل(?:ه)?|اطفي(?:ه)?"), {"computer_power", "close_window"}),
    "close": (re.compile(r"close|اقفل(?:ه|ها)?"), {"close_window"}),
}
_NOT_THIS = re.compile(r"(?:don't|dont|do not|never) \w+(?: \w+)?|(?<!\S)(?:م|ما)(?:تمسح|تحذف|تبعت|ترسل|تنقل|تغير|تحفظ|تقفل|تفتح)\w*ش(?!\S)")
# Words that change what is meant, so they never count as a name from the question.
_TWIST = set("but except only instead if when after before later tomorrow tonight wait first then not بس الا غير لكن لو لما بعد قبل بكره الاول استني".split())
APPROVAL_SECONDS = 30 * 60


def yes_or_no(text: str, waiting: list[Pending] | None = None) -> bool | None:
    """True or False only when the whole message is a clear yes or no to what is |waiting|, else None."""
    said = re.sub(r"[^\w\s']", " ", normalize(text).replace("’", "'")).lower()
    said = " ".join(said.translate(str.maketrans("أإآة", "اااه")).split())
    tools = {p.tool for p in waiting or []}
    no = _NOT_THIS.search(said) is not None
    said = _NOT_THIS.sub(" ", said) if no else said
    words = said.split()
    yes = named = False
    # The names in the question may be in the answer: "yes, delete old notes".
    question = set(re.findall(r"\w+", normalize(waiting[0].description).lower())) - _TWIST \
        if waiting and len(waiting) == 1 and waiting[0].tool != "send_email" else set()  # an email has too many words
    for word in words:
        verb = [able for pattern, able in _VERBS.values() if pattern.fullmatch(word)]
        if _NO.fullmatch(word):
            no = True
        elif verb and tools and all(any(t in able for able in verb) for t in tools):
            named = True
        elif _YES.fullmatch(word):
            yes = True
        elif not (_FILLER.fullmatch(word) or word in question and not word.isdigit()):
            return None
    if no:
        return None if yes or named else False
    if yes:
        return True
    # "delete it", "امسحه"; but "delete" alone may be the start of something else
    return True if named and (len(words) > 1 or re.search("(?:ه|ها|هم)$", words[0])) else None


@dataclass
class Pending:
    """An action that was prepared and waits for the owner's yes."""
    tool: str
    args: dict
    description: str


@dataclass
class Turn:
    """What has happened while answering one message."""
    channel: str = ""
    arabic: bool = False
    asked: str = ""             # the owner's message itself
    before: str = ""            # their order before it, if 9S asked something about that and this is the answer
    picture: str = ""           # the screen, as a data link for the AI; never saved
    seen: str = ""              # links may only come from here: the owner's messages and tool results
    read_outside: bool = False  # a web page or file was read, which may contain tricks
    read_names: bool = False    # only names in the owner's own files and calendar, which are less likely to
    removed: int = 0            # what went without asking; after a few it asks
    read_screen: bool = False   # the same for text in another program's window
    driving: bool = False       # working in the owner's windows, because they said so
    screen_ok: bool = False     # the owner said yes to that after outside text was read
    steps: list[str] = field(default_factory=list)  # what was done there
    receipts: list[str] = field(default_factory=list)  # shown to the owner, written by code
    pending: list[Pending] = field(default_factory=list)
    groups: set[str] = field(default_factory=set)  # the tools the AI gets, besides the basic ones (choose.py)
    sources: list[tuple[str, str]] = field(default_factory=list)  # title and link of what it remembered
    key: object = field(default_factory=object)  # what was done to files for one message is taken back together


_PROMISE = re.compile(
    r"\b(?:i['’]?ll|i will|i shall|i am going to|i'm going to)(?: \w+){0,3} remind you\b"
    r"|\b(?:i['’]?ve|i have|i)(?: \w+)? (?:set|added|created|scheduled)\b[^.?!\n]{0,40}\breminder"
    r"|\breminder (?:is|has been|was) (?:now )?(?:set|added|created|scheduled)\b"
    r"|(?<!\w)(?:و|ف)?(?:[هحس]|سوف )[اأ]?(?:فكر|ذكر)(?:ك(?:م)?| (?:حضرتك|سيادتك))(?!\w)"
    r"|(?<!\w)(?:اتسجل|سجلت|ضبطت|عملت|ظبطت|أضفت|تم (?:ضبط|تسجيل|إضافة|اضافة|إنشاء))(?: \w+){0,2} (?:ال)?تذكير", re.I)


def promises_reminder(answer: str) -> bool:
    """True if the AI says it will remind the owner. Small models sometimes say so without doing it."""
    return _PROMISE.search(re.sub("[\u064B-\u0652\u0640]", "", answer)) is not None


_OFFER = re.compile(
    r"\b(?:if you(?: would|['’]d)? (?:wish|like|prefer|want)|should you (?:wish|like|prefer|want|need)|would you like|shall i|may i|might i)\b"
    r"|(?<!\w)(?:لو|إذا|اذا) (?:حضرتك )?(?:ت?حب|حابب|عايز|محتاج)|(?<!\w)تحب(?!\w)", re.I)


def without_offers(answer: str) -> str:
    """The answer without sentences such as "Should you wish, I shall remind you": an offer isn't a promise."""
    return " ".join(part for part in re.split(r"(?<=[.?!؟\n])", answer) if not _OFFER.search(part))


_EVENT = re.compile(
    r"\b(?:added|created|scheduled|moved|rescheduled|deleted|removed|put)\b[^.?!\n]{0,60}\b(?:calendar|event|appointment)\b"
    r"|\b(?:event|appointment)\b[^.?!\n]{0,40}\b(?:is|has been|was) (?:now )?(?:added|created|scheduled|moved|deleted|removed)\b"
    r"|(?<!\w)(?:و|ف)?(?:ضفت|أضفت|اضفت|ضفته|ضفتها|اتضاف|اتضافت|سجلت|حطيت|حطيته|مسحت|حذفت|نقلت|عدلت|غيرت|تم(?: \w+)?)"
    r"[^.؟?!\n]{0,40}(?:كالندر|كاليندر|(?:ال|لل)تقويم|تقويمك)", re.I)
_NOT_DONE = re.compile(r"\b(?:not|nothing|n['’]t|can['’]?t|couldn['’]?t|could be|should|if|want)\b|(?<!\w)(?:مش|لم|ما|لو|عايز)(?!\w)", re.I)


_CHANGE_EVENT = re.compile(
    r"\b(?:add|put|move|delete|remove|cancel|change|reschedule|schedule|postpone|rename)\b"
    r"|(?<!\w)(?:و|ف)?(?:ضيف|ضيفلي|أضف|اضف|حط|حطلي|سجل|سجلي|انقل|أنقل|امسح|احذف|الغي|إلغي|غير|غيرلي|عدل|أجل|اجل)(?!\w)", re.I)


def wants_event_change(text: str) -> bool:
    return _CHANGE_EVENT.search(text) is not None


def claims_event(answer: str) -> bool:
    """True if the AI says that it changed the calendar."""
    text = re.sub("[\u064B-\u0652\u0640]", "", answer)
    return any(_EVENT.search(part) and not _NOT_DONE.search(part) and not part.rstrip().endswith(("?", "؟"))
               for part in re.split(r"(?<=[.?!؟\n])", text))


_CANT = re.compile(
    r"\b(?:i|i['’]m) (?:can['’]?t|cannot|am not able|not able|am unable|unable|am afraid (?:i (?:can['’]?t|cannot)|that is beyond)|don['’]?t have (?:access|a tool|the tools?|the ability|any way))\b"
    r"|\b(?:no|without) access to your\b"
    r"|(?<!\w)(?:مش (?:هقدر|قادر|بقدر|ممكن)|ماقدرش|مقدرش|ما أقدرش|مبقدرش|معنديش|ماعنديش|لا (?:أستطيع|استطيع|يمكنني|أملك|املك)|ليس لدي)(?!\w)", re.I)


def says_it_cant(answer: str) -> bool:
    """True if the AI says that it isn't able to do something. Then it may only be missing the tool."""
    return _CANT.search(re.sub("[\u064B-\u0652\u0640]", "", answer)) is not None


def link_was_seen(url: str, seen: str) -> bool:
    """True if this exact link is in text the owner or a tool gave. Stops a malicious page
    from making 9S open an address with the owner's private data written into it."""
    key = re.sub(r"^(https?://)?(www\.)?", "", url.strip(), flags=re.I).split("#")[0].rstrip("/").lower()
    return bool(key) and re.search(
        rf"(?<![\w-])(?<!(?<!www)\.){re.escape(key)}/?(?![\w/?=&%-]|\.\w)", seen.lower()) is not None


# ---------- 3. the log ----------

class ActionLog:
    KEEP = 2000

    def __init__(self, memory: Memory, redactor: Redactor):
        self.memory = memory
        self.redactor = redactor
        with memory.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS actions (id INTEGER PRIMARY KEY, created REAL NOT NULL, "
                       "channel TEXT NOT NULL, tool TEXT NOT NULL, args TEXT NOT NULL, "
                       "status TEXT NOT NULL, result TEXT NOT NULL)")

    def add(self, channel: str, tool: str, args: dict, status: str, result: str = "") -> None:
        shown = json.dumps(args, ensure_ascii=False)
        with self.memory.transaction() as db:
            cur = db.execute(
                "INSERT INTO actions(created, channel, tool, args, status, result) VALUES (?,?,?,?,?,?)",
                (time.time(), channel, tool, self.redactor.clean(shown)[:300], status,
                 self.redactor.clean(result)[:200]))
            db.execute("DELETE FROM actions WHERE id <= ?", (cur.lastrowid - self.KEEP,))

    def recent(self, limit: int = 15) -> list[dict]:
        with self.memory.transaction() as db:
            rows = db.execute("SELECT * FROM actions ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in reversed(rows)]
