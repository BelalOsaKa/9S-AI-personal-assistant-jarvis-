"""Which tools go to the AI with a message.

All of them together are longer than most conversations. That makes every answer slower and uses up the free
limits, which count words. So the AI gets the basic tools and the groups that fit the owner's words, and one
tool, more_tools, to get the others when the words didn't give them away.
"""

from __future__ import annotations

import re

from .orders import _plain, may_drive, may_look, needs_screen

BASIC = ("web_search", "read_webpage", "remember", "update_fact", "forget", "search_memory", "set_reminder", "list_reminders",
         "cancel_reminder", "open_app", "open_website", "search_knowledge", "search_documents", "calculate")

# name: (its tools, what it is for in the words the AI reads)
GROUPS: dict[str, tuple[tuple[str, ...], str]] = {
    "calendar": (("calendar_events", "add_calendar_event", "change_calendar_event", "delete_calendar_event"),
                 "the owner's events, lectures, exams and appointments"),
    "email": (("check_email", "read_email", "send_email"), "read and send Gmail"),
    "files": (("find_files", "list_folder", "read_file", "open_file", "create_folder", "move_file", "delete_file", "undo",
               "read_document", "list_documents", "connect_folder", "disconnect_folder"), "find, read, open, move, rename and delete files and folders, and undo that; free space; connect the owner's lecture folders"),
    "computer": (("set_volume", "control_media", "take_screenshot", "computer_power", "look_at_screen"),
                 "volume, music, screenshots, lock and shut down, and seeing the owner's screen"),
    "windows": (("read_screen", "use_window", "click", "type_text", "press_key", "scroll", "close_window"),
                "click, type and scroll in the owner's windows, change settings there, close windows"),
    "routines": (("save_routine", "run_routine", "list_routines", "delete_routine"), "modes and things to do every day"),
    "work": (("start_job", "stop_jobs", "write_document", "study_topic"),
             "long research, comparisons and reports in the background, Word documents, studying a topic"),
}
ALL = frozenset(GROUPS)
GROUP_OF = {tool: group for group, (tools, _) in GROUPS.items() for tool in tools}


def _any(english: str, arabic: str) -> re.Pattern:
    """English words from their start. Arabic ones anywhere, because of what gets joined to them (و، ال، بـ، لـ)."""
    return re.compile(rf"\b(?:{english})|(?:{arabic})")


_CHANGE = r"delet|remov|cancel|mov|chang|renam|postpone|resched|امسح|احذف|شيل|الغي|انقل|غير|عدل|اجل"
_ABOUT = {
    "calendar": _any(
        r"calend[ae]r|event|meeting|appointment|schedul|agenda|lecture|class\b|classes|exam|quiz|midterm|final\b|deadline|birthday|trip|gym"
        r"|busy|free (?:on|at|today|tomorrow|this|next)|(?:am|are) (?:i|we) free|(?:do|have) (?:i|we) (?:have|got)|my (?:day|week|month)"
        r"|(?:mon|tues|wednes|thurs|fri|satur|sun)day|tomorrow|next week|add\b|" + _CHANGE.split("|امسح")[0],
        r"كالندر|كلندر|تقويم|موعد|ميعاد|معاد|مواعيد|اجتماع|محاضر|سكشن|امتحان|كويز|ميدترم|فاينال|فاضي|مشغول|رحله|عيد ميلاد|جيم|عندي|ورايا"
        r"|بكره|بكرا|الاسبوع|يوم (?:ال)?(?:سبت|حد|احد|اتنين|اثنين|تلات|ثلاثاء|اربع|خميس|جمعه)|ضيف|امسح|احذف|شيل|الغي|غير|عدل|انقل|اجل"),
    "email": _any(r"e ?mail|g?mail\b|gmail|inbox|unread|send|reply|repl(?:y|ies)|write to|letter|message",
                  r"ايميل|اميل|جيميل|بريد|الوارد|ابعت|ارسل|رد علي|رساله|رسايل|رسائل|راسل"),
    "files": _any(
        r"connect|disconnect|file|folder|director|document|docs?\b|pdf|download|desktop|drive|disk|partition|usb|flash|storage|space|zip|path|recycle"
        r"|lecture|note|slide|sheet|assignment|homework|book|chapter|section|report|cv\b|resume|presentation|excel|power ?point|word\b"
        r"|picture|photo|image|find|where|locate|summari|read\b|course|material|syllabus|undo|restor|revert|back\b|" + _CHANGE.split("|امسح")[0],
        r"ملف|فايل|فولدر|مجلد|مستند|بي دي اف|تنزيل|داونلود|ديسكتوب|سطح المكتب|بارتشن|بارتيشن|درايف|قرص|فلاش|مساحه|محاضر|مذكر|ملخص|لخص"
        r"|سلايد|شيت|واجب|كتاب|فصل|شابتر|تقرير|سيره|عرض|صوره|صور|دور|لاقي|هات|فين|اقرا|ماده|منهج|كورس|امسح|احذف|شيل|انقل|غير اسم|سمي|رجع|تراجع"),
    "computer": _any(
        r"volume|sound|loud|quiet|mute|unmute|music|song|track|video|movie|pause|resume|play|skip|next\b|previous|screen|shut|turn (?:off|it)"
        r"|restart|reboot|sleep|lock|computer|laptop|pc\b|battery|error",
        r"صوت|اكتم|وطي|علي ال|اغني|اغاني|موسيقي|مزيكا|فيديو|فيلم|شغل|وقف|كمل|سكرين|شاشه|شاشتي|اقفل|اطفي|ريستارت|تشغيل|نيم|الجهاز|اللاب|الكمبيوتر"
        r"|ايرور|المشكله|الغلط"),
    "windows": _any(
        r"click|double|press|tap\b|type|write (?:this|that|it|here|in\b|.+ (?:here|in (?:the|this|my|word|notepad)))|fill|scroll|close|select|choose|pick|check\b|uncheck|tick|switch|turn (?:on|off|up|down)|enable"
        r"|disable|setting|paste|copy|draw|zoom|window|tab\b|button|field|form\b|menu|use\b|using|calculat|dark mode|light mode|brightness"
        r"|wi ?fi|bluetooth|wallpaper|install|save (?:it|this|the)|(?:open|go to|launch) .+ (?:and|then)\b",
        r"دوس|اضغط|انقر|كليك|اكتب.*(?:هنا| في )|املا|انزل|نزل|اطلع|سكرول|اقفل|سكر|اختار|اختر|حدد|فعل|عطل|شغل|الاعدادات|اعدادات|الصق|انسخ|ارسم|كبر|صغر"
        r"|شباك|نافذه|زر|استخدم|احسب|حاسبه|الوضع|سطوع|واي فاي|بلوتوث|افتح.+ و"),
    "routines": _any(r"routine|(?<!dark )(?<!light )mode\b|when i say|whenever|every\b|each\b|daily|weekly|automatic|by yourself",
                     r"روتين|وضع|مود|لما اقول|كل يوم|كل اسبوع|كل صباح|كل ليله|كل ساعه|كل (?:ال)?(?:سبت|حد|احد|اتنين|تلات|اربع|خميس|جمعه)|لوحدك"),
    "work": _any(r"background|research|compar|report|essay|article|study|learn\b|stud(?:y|ies)|collect|gather|investigat|word document|document",
                 r"خلفيه|قارن|مقارن|تقرير|مقال|بحث|ابحث|ذاكر|ادرس|اتعلم|اجمع|وورد|مستند"),
}


def groups_for(text: str) -> set[str]:
    """The groups that the owner's words ask for. Too many is only a little slower; too few costs another question
    to the AI, so in doubt a group is in."""
    said = _plain(text)
    found = {group for group, about in _ABOUT.items() if about.search(said)}
    if may_look(text):  # "what does this mean?"
        found.add("computer")
    if "windows" in found and not may_drive(text):  # those tools would refuse it anyway
        found.discard("windows")
    if needs_screen(text):
        found.add("windows")
    return found


def missing_words(groups: set[str], have: set[str]) -> str:
    """The groups the AI doesn't have, with what they are for. |have|: the ones that work on this computer."""
    return "; ".join(f"{g}: {words}" for g, (_, words) in GROUPS.items() if g in have and g not in groups)
