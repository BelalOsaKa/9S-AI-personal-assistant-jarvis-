"""Simple orders for the computer, understood without an AI: "volume down", "وقف الأغنية", "open Spotify".

They are quick, don't use the free AI limits, and can't be misreported. Only a message that is nothing but
such an order counts; everything else goes to the AI.
"""

from __future__ import annotations

import re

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
    (rf"put{_PC} to sleep|نيم {_PC_AR}", "computer_power", {"action": "sleep"}),
]
_POLITE = (r"^(?:(?:9 ?s|nine s|hey|ok|okay|please|can you|could you|يا|لو سمحت|من فضلك|ممكن) )+"
           r"|(?: (?:please|now|a bit|a little|for me|لو سمحت|من فضلك|دلوقتي|شويه|خالص))+$")
_OPEN = re.compile(r"(?:open|launch|start|افتح|افتحلي|شغل|شغلي) (?:(?:app|برنامج|تطبيق) )?(.+)")

# Orders for the AI: if one of these starts a message and no tool was used, nothing happened.
_WANTS_ACTION = re.compile(
    r"(?:open|launch|start|close|play|pause|mute|unmute|lock|restart|reboot|shut ?down|turn (?:off|on|up|down)|delete|remove"
    r"|move|rename|take a screen ?shot|create a folder|make a folder"
    r"|افتح(?:لي)?|شغل(?:ي|لي)?|اقفل|وقف|وطي|علي الصوت|ارفع|اكتم|امسح|احذف|انقل|سمي|غير اسم|خد سكرين|صور الشاشه"
    r"|اعمل(?:ي|لي)? فولدر|اطفي|دور علي)(?: |$)")
ACTIONS = {"open_app", "open_website", "set_volume", "control_media", "take_screenshot", "computer_power", "open_file",
           "create_folder", "move_file", "delete_file"}


def _plain(text: str) -> str:
    text = normalize(text).lower().translate(str.maketrans("أإآىة٠١٢٣٤٥٦٧٨٩", "ااايه0123456789"))
    text = " ".join(re.sub(r"[^\w\s]", " ", text).split())
    return re.sub(_POLITE, "", text)


def simple_order(text: str, computer: Computer) -> tuple[str, dict] | None:
    """The tool and arguments, if the whole message is one simple order."""
    said = _plain(text)
    for pattern, tool, args in _ORDERS:
        if m := re.fullmatch(pattern, said):
            level = next((v for k, v in m.groupdict().items() if v), None)
            if level is not None:
                return (tool, {"level": int(level)}) if int(level) <= 100 else None
            return tool, dict(args)
    if m := _OPEN.fullmatch(said):
        for app in computer.apps:  # only the exact name; the AI handles the rest
            if _words(app.name) == _words(m[1]):
                return "open_app", {"name": app.name}
    return None


def wants_action(text: str) -> bool:
    return _WANTS_ACTION.match(_plain(text)) is not None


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
        return ("⚠️ معرفتش أعملها: " if arabic else "⚠️ That didn't work: ") + result.removeprefix("Error: ")
    if result.startswith("Prepared"):
        return "ماشي، بس محتاج موافقتك الأول." if arabic else "Sure, but I need your OK first."
    if tool == "set_volume":
        level = re.search(r"\d+", result)
        if args.get("mute"):
            return "كتمت الصوت." if arabic else "Muted."
        return f"الصوت دلوقتي {level[0]}%." if arabic else f"The volume is now {level[0]}%."
    if tool == "open_app":
        return f"فتحت {args['name']}." if arabic else f"Opened {args['name']}."
    if tool == "take_screenshot":
        return "أخدت صورة للشاشة، هتلاقيها في الصور." if arabic else "Screenshot saved in your Pictures."
    return "حاضر." if arabic else "Done."
