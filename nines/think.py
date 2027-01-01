"""Which messages are worth a slower, more careful answer.

The quick free AIs answer without thinking first. That is right for "open Word", and wrong for sums, dates and
questions with several steps. Only the owner's own words are looked at here.
"""

from __future__ import annotations

import re

from .claude_code import needs_thought
from .orders import _plain, is_order

_DIGIT = r"(?:\d|\b(?:two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|forty|fifty|sixty|hundred|thousand|million|half)\b" \
         r"|(?<!\w)(?:اتنين|تلات\w*|اربع\w*|خمس\w*|ست[هة]?|سبع\w*|تمان\w*|تسع\w*|عشر\w*|ميه|ميت|الف|مليون|نص)(?!\w))"
# Sums, whatever else is in the message.
_SUM = re.compile(
    r"\b(?:calculate|compute|work out|add up|probability|average of|mean of|median|square root|cube root|factorial|derivative|integral"
    r"|integrate|differentiate|equation|remainder|divisible|multiplied|divided by|how many days|how many weeks|days (?:until|left|between)"
    r"|weeks (?:until|left|between)|how long until|compound|interest rate|prime numbers?|permutations?|combinations?)\b"
    r"|احسب|حساب|احتمال|المتوسط|الجذر|معادل|تكامل|تفاضل|مشتق|باقي قسم|يقبل القسم|تقبل القسم|فاضل كام|كام يوم|كام اسبوع|مقسوم|مضروب|الفايده|نسبه مئوي")
# Sums only if there is a number in it.
_COUNTS = re.compile(
    r"\b(?:how many|how much|how long|how far|how old|how fast|how big|percent|total|sum|average|each|per|left|twice|times|what day"
    r"|what date|which day|cost|divide|multiply|minus|plus|ratio|grade|gpa|finish|speed)\b"
    r"|كام|كم |قد ايه|في الميه|بالميه|نسبه|مجموع|اجمالي|متوسط|باقي|فاضل|ناقص|زائد|ضرب|قسم|يوم ايه|تاريخ ايه|هخلص|سرعه|لو عندي")
_FORMULA = re.compile(r"\d\s*[-+*/x×÷^=%]\s*\(?\s*\d|\d\s*%|\bx\s*[-+*/^=]")
# The owner says that the last answer is wrong, or doubts it.
_DISPUTE = re.compile(
    r"^(?:no|nope|wrong|incorrect|not true|not right|لا|لاء|غلط|خطا)\b"
    r"|\b(?:that s|thats|that is|this is|it s|its|you re|youre|you are|your answer is|your answer was|you were|you got (?:it|that))"
    r" (?:not (?:right|true|correct)|wrong|incorrect|mistaken|false)\b"
    r"|\b(?:are you sure|check (?:it |that |your answer )?again|think again|you made a mistake|(?:isn t|is not|not) (?:right|correct|true))\b"
    r"|(?<!\w)(?:انت غلطان|غلطان|غلطت|الاجابه غلط|ده غلط|دي غلط|كده غلط|كلامك غلط|مش صح|مش صحيح|مش مظبوط|مش مضبوط|متاكد|راجع (?:تاني|كلامك|اجابتك)|احسبها تاني|فكر تاني)")
_SPLIT = re.compile(r"\s*(?:[.;،,\n]|\b(?:and then|after that|then|and|also|plus)\b|(?<!\w)(?:وبعدين|بعدين|وبعد كده|بعد كده|وكمان|كمان|ثم)(?!\w))\s*", re.IGNORECASE)
_WRITING = re.compile(r"\b(?:write|draft|essay|article|report|story|poem|translate|summari[sz]e|email|code|script|program)\b"
                      r"|اكتب|مقال|تقرير|قصه|ترجم|لخص|ايميل|كود|برنامج", re.IGNORECASE)


def is_sum(text: str) -> bool:
    """Something to work out: a sum, a date or a count."""
    said = _plain(text)
    if is_order(text) and not re.match(r"(?:calculate|compute|work out|احسب)", said):
        return False
    return bool(_SUM.search(said) or _FORMULA.search(text) or (_COUNTS.search(said) and re.search(_DIGIT, said)))


def is_hard(text: str, spoken: bool = False) -> bool:
    return needs_thought(text, spoken) or is_sum(text)


def is_writing(text: str) -> bool:
    """There is no right or wrong answer to check."""
    return _WRITING.search(_plain(text)) is not None


def disputes(text: str) -> bool:
    """Only means something right after an answer."""
    said = _plain(text)
    if said in ("no", "nope", "لا", "لاء") or re.match(r"(?:no|لا) (?:thanks|thank you|need|problem|worries|شكرا|خلاص|مش عايز)", said):
        return False
    if re.search(r"\b(?:i meant?|i said|i asked|instead|the other(?: one)?|another one)\b|(?<!\w)(?:قصدي|اقصد|انا قلت|التاني|التانيه|غيره|غيرها)(?!\w)", said):
        return False  # it did the wrong thing, which needs no second thoughts about what is true
    order = re.sub(r"^(?:no|nope|لا|لاء) ", "", said)  # "no, open the other one"
    return _DISPUTE.search(said) is not None and not (is_order(order) and not re.match(r"(?:check|think|راجع|فكر|احسب)", order))


def orders_in(text: str) -> int:
    """How many things the owner ordered at once: "open Word and set the volume to 20" is two."""
    parts = []
    for part in _SPLIT.split(text):
        parts += re.split(r"\s+و(?=[^\W\d_]{2})", part or "")  # «افتح الوورد واكتب»
    return sum(1 for part in parts if part.strip() and is_order(part))
