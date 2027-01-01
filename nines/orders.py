"""Simple orders for the computer, understood without an AI: "volume down", "وقف الأغنية", "open Spotify".

They are quick, don't use the free AI limits, and can't be misreported. Only a message that is nothing but
such an order counts; everything else goes to the AI.
"""

from __future__ import annotations

import re
from collections.abc import Callable

from .computer import Computer, _words
from .memory import normalize

_PC = r"(?: (?:the|my|this))?(?: (?:computer|laptop|pc|device))"
_PC_AR = r"(?:الجهاز|اللابتوب|اللاب توب|اللاب|الكمبيوتر)"
_SONG = r"(?: (?:the|this))?(?: (?:music|song|video|track))"
_SONG_AR = r"(?:الاغنيه|الاغاني|الموسيقي|المزيكا|الفيديو)"
_ORDERS: list[tuple[str, str, dict]] = [
    (r"(?:turn|bring)(?: the)? (?:volume|sound) down|(?:turn down|lower|reduce)(?: the)? (?:volume|sound)|volume down"
     r"|(?:وطي|قلل|اخفض|هدي|نزل) الصوت", "set_volume", {"change": -20}),
    (r"(?:turn|bring)(?: the)? (?:volume|sound) up|(?:turn up|raise|increase)(?: the)? (?:volume|sound)|volume up"
     r"|(?:علي|ارفع|زود) الصوت", "set_volume", {"change": 20}),
    (r"(?:(?:set|turn|put)(?: the)? )?(?:volume|sound)(?: to| at)? (?P<level>\d{1,3})(?: percent)?"
     r"|(?:خلي|اضبط|ظبط)? ?الصوت (?:علي )?(?P<level2>\d{1,3})(?: في الميه)?", "set_volume", {}),
    (r"mute(?: (?:the )?(?:volume|sound|computer|laptop))?|(?:اكتم|اقفل) الصوت", "set_volume", {"mute": True}),
    (r"unmute(?: (?:the )?(?:volume|sound|computer|laptop))?|(?:افتح|رجع|شغل) الصوت", "set_volume", {"mute": False}),
    (rf"(?:pause|stop|resume|continue)(?:{_SONG})|pause|(?:وقف|كمل) {_SONG_AR}",
     "control_media", {"action": "play_pause"}),
    (r"(?:next|skip)(?: (?:the|this))? (?:song|track|video)|(?:play )?(?:the )?next (?:song|track|video)"
     r"|(?:شغل )?(?:الاغنيه|الفيديو) (?:اللي بعدها|اللي بعده|الجايه|الجاي|التاليه|التالي)",
     "control_media", {"action": "next"}),
    (r"(?:play )?(?:the )?previous (?:song|track|video)|(?:شغل )?(?:الاغنيه|الفيديو) (?:اللي قبلها|اللي قبله|السابقه|السابق)",
     "control_media", {"action": "previous"}),
    (r"(?:take )?(?:a )?screen ?shot|(?:خد|خدلي|اعمل|اعملي) (?:سكرين ?شوت|اسكرين ?شوت|لقطه شاشه)|صور الشاشه",
     "take_screenshot", {}),
    (rf"lock(?: (?:the|my))? screen|lock{_PC}|اقفل الشاشه", "computer_power", {"action": "lock"}),
    (rf"(?:shut ?down|turn off|power off){_PC}|shut{_PC} down|turn{_PC} off|(?:اقفل|اطفي) {_PC_AR}",
     "computer_power", {"action": "shutdown"}),
    (rf"(?:restart|reboot){_PC}|(?:اعد|اعمل) (?:تشغيل|ريستارت) (?:ل)?{_PC_AR}|رستر {_PC_AR}",
     "computer_power", {"action": "restart"}),
    (r"scroll(?: down)?|(?:انزل|نزل|سكرول)(?: (?:ل)?تحت)?", "scroll", {"direction": "down"}),
    (r"scroll up|(?:اطلع|طلع)(?: (?:ل)?فوق)|سكرول (?:ل)?فوق", "scroll", {"direction": "up"}),
    (r"close (?:(?:this|the|that) )?(?:window|app|program)|(?:اقفل|سكر) (?:الشباك|النافذه|البرنامج)(?: ده| دي)?",
     "close_window", {}),
    (rf"put{_PC} to sleep|نيم {_PC_AR}", "computer_power", {"action": "sleep"}),
]
_POLITE = (r"^(?:(?:9 ?s|nine s|hey|ok|okay|please|can you|could you|يا|لو سمحت|من فضلك|ممكن) )+"
           r"|(?: (?:please|now|a bit|a little|for me|لو سمحت|من فضلك|دلوقتي|شويه|خالص))+$")
_OPEN = re.compile(r"(?:open|launch|start|افتح|افتحلي|شغل|شغلي) (?:(?:app|برنامج|تطبيق) )?(.+)")

_CLICK = re.compile(r"(?:click|press|tap)(?: on)?(?: the)? (.+?)(?: (?:button|link|tab))?"
                    r"|(?:دوس|اضغط|انقر|كليك)(?: علي)?(?: (?:زر|زرار))? (.+)")

# Said right after 9S changed a file. Then no AI is needed to know what is meant.
_IT = r"(?:it|that|this|them|those|everything|the (?:file|files|folder|last (?:one|thing|change|order)))"
_UNDO = re.compile(
    rf"(?:(?:no|oh|wait|sorry|actually|stop) )*(?:undo(?: {_IT})?|(?:put|bring|take|move|get|give) (?:{_IT} back|back {_IT})|(?:restore|revert) {_IT})"
    r"(?: (?:where it was|where they were|to where it was|in its place|again|as it was))?"
    r"|(?:(?:لا|لاء|استني|معلش) )*(?:رجع(?:ه|ها|هم|هولي|هالي|همولي)?|تراجع|(?:الغي|الغيلي) اللي عملته)(?: (?:الملف|الملفات|الفولدر|كل حاجه|اللي عملته|ده|دي|دول))?"
    r"(?: (?:تاني|مكانه|مكانها|مكانهم|زي ما كان|زي ما كانت|زي ما كانوا|زي الاول|لمكانه|لمكانها|لمكانهم))*")
# Nothing on this computer can do it. Trying all kinds of tools first only costs time.
_BEYOND = re.compile(r"(?:call|phone|ring|dial) (?!it\b|this\b|that\b|them\b|the (?:file|folder)\b)\w|(?:اتصل|كلم|رن)(?:لي)? (?:ب|علي|ل|بابا|ماما|ا)|اطلبلي (?:اكل|بيتزا|اوبر|تاكسي)")

# The owner's own words that let 9S work in their windows. Text on a page can never start that.
_MAY_DRIVE = re.compile(
    r"\b(?:click|double click|press|tap|type|write|fill|scroll|close|select|choose|pick|check|uncheck|tick|switch|turn (?:on|off)"
    r"|enable|disable|change|set|go (?:to|back)|paste|copy|play|search|find|draw|save|sort|zoom|use|using|open|put|add|remove|delete|start|stop|(?:on|control) (?:my|the|this) "
    r"(?:screen|computer|laptop|app|window)"
    r"|دوس|اضغط|انقر|كليك|اكتب|اكتبلي|املا|انزل|نزل|اطلع|سكرول|اقفل|سكر|اختار|اختر|حدد|فعل|عطل|شغل|شغلي|غير|خلي|روح|ارجع|الصق|انسخ"
    r"|لون|ارسم|احفظ|كبر|صغر|استخدم|بال?برنامج|افتح|افتحلي|حط|ضيف|شيل|احسب|دور|ابحث|اعمل)\b")
_NEEDS_SCREEN = re.compile(r"(?:click|double click|press|tap|scroll|دوس|اضغط|انقر|كليك|سكرول)\b")

# Orders for the AI: if one of these starts a message and no tool was used, nothing happened.
_WANTS_ACTION = re.compile(
    r"(?:open|launch|start|close|play|pause|mute|unmute|lock|restart|reboot|shut ?down|turn (?:off|on|up|down)|delete|remove"
    r"|click|double click|press|tap|type|scroll|move|rename|undo|restore|take a screen ?shot|create a folder|make a folder"
    r"|افتح(?:لي)?|شغل(?:ي|لي)?|اقفل|وقف|وطي|علي الصوت|ارفع|اكتم|امسح|احذف|انقل|سمي|غير اسم|خد سكرين|صور الشاشه"
    r"|دوس|اضغط|انقر|كليك|سكرول|اعمل(?:ي|لي)? فولدر|اطفي|دور علي|رجع(?:ه|ها|هم|لي)|استرجع"
    r"|تفتح(?:لي)?|تشغل(?:ي|لي)?|تقفل(?:لي)?|تمسح(?:لي)?|تنقل(?:لي)?|توطي|تعلي الصوت)(?: |$)")
# Also orders that may need no tool, such as "write me a poem". They only count if the answer says that something was done.
_ANY_ORDER = re.compile(
    r"(?:write|create|make|add|put|send|remind|set|save|copy|paste|turn|show me|bring|switch|go to|find|search|look for|order|cancel|change"
    r"|اكتب(?:لي)?|ضيف(?:لي)?|حط(?:لي)?|ابعت(?:لي)?|فكرني|اعمل(?:ي|لي)?|احفظ|انسخ|وريني|هات(?:لي)?|روح|ابحث|دور(?:لي)?|الغي|غير|خلي|رتب|نظم|جهز(?:لي)?"
    r"|تكتب(?:لي)?|تضيف(?:لي)?|تحط(?:لي)?|تبعت(?:لي)?|تفكرني|تعمل(?:ي|لي)?|تدور(?:لي)?|تجيب(?:لي)?)(?: |$)")
_ASKED_NICELY = re.compile(
    r"^(?:(?:i|we) (?:want|need|d like|would like) (?:you )?to|would you(?: mind)?|could you|can you|let s|go ahead and|just|now|then|and|also|sir"
    r"|انا|عايزك|عاوزك|عايز|عاوز|محتاجك|محتاج|اريدك ان|اريد ان|ياريت|يا ريت|ينفع|تقدر|ممكن|بقولك|بص|طب|طيب|كده|دلوقتي|بعد كده|وبعدين|و|لو سمحت|من فضلك|معلش) ")
_SAYS_DONE = re.compile(
    r"\b(?:done|opened|added|sent|saved|created|moved|deleted|removed|changed|scheduled|copied|turned (?:on|off)|right away|at once|on it|i (?:will|ll|shall) (?:do|see to)|(?:is|are) (?:now )?(?:open|ready|in place|closed|muted|running|playing)|(?:been )?(?:taken care of|seen to|attended to)|consider it|as you wish|very good sir)\b"
    r"|(?<!\w)(?:تم|حاضر|تحت امر|من عيني|خلصت|فتحت|ضفت|بعت|حفظت|عملت|نقلت|مسحت|غيرت|شغلت|قفلت|كتبت|اتعمل|اتبعت|اتحفظ|ه?(?:فتح|ضيف|بعت|عمل)لك)\w*")
ACTIONS = {"undo", "open_app", "open_website", "set_volume", "control_media", "take_screenshot", "computer_power", "open_file",
           "create_folder", "move_file", "delete_file", "click", "type_text", "press_key", "scroll", "close_window",
           "use_window", "run_routine", "save_routine", "start_job", "write_document", "study_topic"}


def _plain(text: str) -> str:
    text = normalize(text).lower().translate(str.maketrans("أإآىة٠١٢٣٤٥٦٧٨٩", "ااايه0123456789"))
    text = " ".join(re.sub(r"[^\w\s]", " ", text).split())
    return re.sub(_POLITE, "", text)


def simple_order(text: str, computer: Computer, on_screen: Callable[[str], bool] | None = None,
                 can_undo: bool = False) -> tuple[str, dict] | None:
    """The tool and arguments, if the whole message is one simple order. |on_screen| tells if there is exactly
    one thing with that name to click on. |can_undo|: the last thing that 9S did was a change to a file."""
    said = _plain(text)
    if can_undo and _UNDO.fullmatch(said):
        return "undo", {}
    for pattern, tool, args in _ORDERS:
        if m := re.fullmatch(pattern, said):
            level = next((v for k, v in m.groupdict().items() if v), None)
            if level is not None:
                return (tool, {"level": int(level)}) if int(level) <= 100 else None
            return None if tool in ("scroll", "close_window") and not on_screen else (tool, dict(args))
    if m := _OPEN.fullmatch(said):
        for app in computer.apps:  # only the exact name; the AI handles the rest
            if _words(app.name) == _words(m[1]):
                return "open_app", {"name": app.name}
    if on_screen and (m := _CLICK.fullmatch(said)):
        name = m[1] or m[2]
        if on_screen(name):
            return "click", {"name": name}
    return None


def may_drive(text: str) -> bool:
    """The owner's message may be an order to work in their windows, so the AI is allowed to."""
    return _MAY_DRIVE.search(_plain(text)) is not None


def needs_screen(text: str) -> bool:
    """It surely is, so the AI gets to see the window at once."""
    return _NEEDS_SCREEN.match(_plain(text)) is not None


def _order(text: str) -> str:
    """Without "I want you to" and the like."""
    said = _plain(text)
    while (shorter := _ASKED_NICELY.sub("", said)) != said:
        said = shorter
    return said


def beyond(text: str) -> bool:
    """An order that no tool can carry out, such as a phone call."""
    return _BEYOND.match(_order(text)) is not None


def wants_action(text: str) -> bool:
    return _WANTS_ACTION.match(_order(text)) is not None


def is_order(text: str) -> bool:
    return wants_action(text) or _ANY_ORDER.match(_order(text)) is not None


def says_done(answer: str) -> bool:
    return _SAYS_DONE.search(_plain(answer)) is not None


# What the owner has to say for a tool to work without asking them again. Their own words only.
_REMOVE = r"\b(?:delete|remove|erase|trash|get rid of|clean (?:up|out)|clear)\b|(?<!\w)(?:و|ف)?(?:ت|ن)?(?:امسح|مسح|احذف|حذف|شيل)(?:ل[يه]|ه|ها|هم)?(?!\w)"
_CANCEL = _REMOVE + r"|\b(?:cancel|drop)\b|(?<!\w)(?:و|ف)?(?:ت|ن)?(?:الغي|لغي|كنسل)(?:ه|ها|هم)?(?!\w)"
_OPENING = r"\b(?:open|launch|start|run|go to|play|show|put on|watch|listen|use|search)\b|(?<!\w)(?:و|ف)?ت?(?:افتح|فتح|شغل|روح|ادخل|وريني|هات|استخدم|دور|ابحث)(?:لي|ي|ه|ها)?(?!\w)"
_ORDERED = {tool: re.compile(words) for tool, words in {
    "delete_file": _REMOVE,
    "move_file": r"\b(?:move|rename|put|sort|organi[sz]e|tidy|arrange|archive|transfer|call it|name it|change the name|undo|restore|revert|back)\b"
                 r"|(?<!\w)(?:و|ف)?(?:ت|ن)?(?:انقل|نقل|سمي|غير|حط|رتب|نظم|ودي|رجع|استرجع)(?:لي|ه|ها|هم)?(?!\w)",
    "change_calendar_event": r"\b(?:move|change|reschedule|postpone|delay|shift|rename|update|edit|make|push|bring|extend|shorten)\b"
                             r"|(?<!\w)(?:و|ف)?(?:ت|ن)?(?:انقل|نقل|غير|عدل|اجل|اخر|قدم|خلي|زود|طول|قصر)(?:لي|ه|ها|هم)?(?!\w)",
    "delete_calendar_event": _CANCEL,
    "forget": _REMOVE + r"|\bforget\b|(?<!\w)(?:و|ف)?ت?(?:انسي|انسا|نسي)(?:ه|ها)?(?!\w)",
    "delete_routine": _CANCEL,
    "computer_power": r"(?<!my )(?<!your )(?<!of )\b(?:sleep|hibernate|lock)\b|(?<!\w)(?:نيم|تنيم|سكون|سليب|اقفل|تقفل)(?!\w)",
    "add_calendar_event": r"\b(?:add|put|schedule|create|book|save|set|make|note)\b|(?<!\w)(?:و|ف)?ت?(?:ضيف|حط|سجل|اعمل|عمل|احجز|احفظ)(?:لي|ه|ها|هم)?(?!\w)",
    "study_topic": r"\b(?:study|learn|read about)\b|(?<!\w)(?:و|ف)?ت?(?:ذاكر|ادرس|درس|اتعلم|تعلم)(?!\w)",
    "open_app": _OPENING, "run_routine": _OPENING,
    "connect_folder": r"\b(?:connect|add|use|read|learn|study|index|include|link|folder|lectures?|files|notes)\b"
                      r"|(?<!\w)(?:و|ف)?(?:ت|ن)?(?:وصل|ضيف|اقرا|قرا|ذاكر|ادرس|استخدم|اربط|ربط)(?:لي|ه|ها|هم)?(?!\w)|فولدر|محاضر|ملفات",
    "disconnect_folder": _CANCEL + r"|\b(?:disconnect|stop|forget|unlink)\b|(?<!\w)(?:افصل|فصل|بطل|انسي|وقف)(?!\w)",
}.items()}
# "Don't delete it", "should I delete it?", "how do I delete it?" are no orders.
_NO_ORDER = re.compile(r"\b(?:don t|dont|do not|never|without|instead of|(?:should|shall|did|do|can|could|if|when|why|how) (?:i|we|you ever)|how to) (?:\w+ ){0,2}?\w+"
                       r"|\b(?:هل|ازاي|ليه|لو) \w+")


def ordered(tool: str, text: str) -> bool:
    """The owner told 9S to do what |tool| does, so a second question would only annoy them."""
    words = _ORDERED.get(tool)
    return words is not None and words.search(_NO_ORDER.sub(" ", _plain(text))) is not None


# Questions about what is on the screen. A picture of it goes to the AI, so only the owner's own words count.
_LOOK = re.compile(
    r"\b(?:on|at|from|in|read|see|check|describe|explain|translate|summari[sz]e) (?:my|the|this) screen\b"
    r"(?! ?(?:shot|saver|protector|time|size|brightness|resolution))"
    r"|\b(?:ايه|شايف|شايفه|شوف|بص|بصلي|اقرا|اقرالي|اشرح|اشرحلي|ترجم|ترجملي|لخص|لخصلي|حل|مكتوب|قولي|ظاهر|ساعدني)\b"
    r".*(?:\b(?:ال|عال|لل)?شاشه\b|\bشاشتي\b|\bاللي قدامي\b)")
_NOT_LOOK = re.compile(r"\b(?:phone|mobile|tv|television|موبايل|الموبايل|موبايلي|تليفون|التليفون|تلفزيون|التلفزيون)\b")
_MAY_LOOK = re.compile(r"\b(?:screen|this|that|these|here|see|look|(?:ال|عال|لل)?شاشه|شاشتي|قدامي|ده|دي|دول|هنا|شايف|شوف|بص)\b")


def wants_look(text: str) -> bool:
    """The message is clearly about the owner's screen."""
    said = _plain(text)
    return bool(_LOOK.search(said)) and not _NOT_LOOK.search(said) and not _WANTS_ACTION.match(said)


def may_look(text: str) -> bool:
    """The message may be about the screen ("what does this error mean?"), so the AI is allowed to look."""
    return bool(_MAY_LOOK.search(_plain(text)))


def answer(tool: str, args: dict, result: str, arabic: bool) -> str:
    """What to say after a simple order."""
    if result.startswith("Error"):
        return ("⚠️ بعتذر لحضرتك، معرفتش أعملها: " if arabic else "⚠️ I'm afraid that didn't work, sir: ") + result.removeprefix("Error: ")
    if result.startswith("Prepared"):
        return "حاضر يا فندم، بس محتاج موافقة حضرتك الأول." if arabic else "Certainly, sir. I only need your approval first."
    if tool == "set_volume":
        level = re.search(r"\d+", result)
        if args.get("mute"):
            return "كتمت الصوت يا فندم." if arabic else "The sound is muted, sir."
        return f"الصوت دلوقتي {level[0]}% يا فندم." if arabic else f"The volume is now {level[0]}%, sir."
    if tool == "open_app":
        return f"تفضل حضرتك، فتحت {args['name']}." if arabic else f"{args['name']} is open, sir."
    if tool == "undo":
        back = result.count("is there again")
        if not back:
            return "شلت الفولدر الجديد يا فندم." if arabic else "The new folder is gone again, sir."
        if back > 1:
            return "رجّعت كل حاجة مكانها يا فندم." if arabic else "Everything is back where it was, sir."
        return "رجّعته مكانه يا فندم." if arabic else "It is back where it was, sir."
    if tool == "take_screenshot":
        return "أخدت صورة للشاشة يا فندم، وحضرتك هتلاقيها في الصور." if arabic else "The screenshot is in your Pictures, sir."
    return "تحت أمرك يا فندم." if arabic else "Very good, sir."
