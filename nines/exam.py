"""python -m nines --exam: the same questions every time, so a change that makes 9S smarter, or not, can be seen.

It asks the real AI through the real 9S, with an empty memory that is thrown away afterwards: nothing from the owner's
chats goes in, and nothing gets saved except the score in data/exam.json.
"""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
import time
from dataclasses import replace
from pathlib import Path

AT_ONCE = 2
# kind, question, what has to be in the answer, spoken
QUESTIONS = [
    ("sum", "How many whole numbers from 1 to 1000 are divisible by 3 or 7 but not both?", r"\b381\b", False),
    ("sum", "What is 4873 times 6291?", r"\b30656043\b", True),
    ("sum", "I put 12500 pounds in a bank at 17.5 percent a year, compounded monthly. How much is it after 30 months, to the nearest pound?", r"\b19299\b", True),
    ("sum", "عندي تلات مواد: 78 من 100 بتلات ساعات، و91 من 100 بأربع ساعات، و65 من 100 بساعتين. المتوسط بتاعي كام حسب الساعات؟ قربه لأقرب رقم عشري.", r"\b80\.(?:9|89)\b", False),
    ("sum", "لو سعر اللاب 23400 جنيه وعليه خصم 15 في المية وبعد كده ضريبة 14 في المية، هدفع كام؟", r"\b22674(?:\.6)?\b|\b22675\b", True),
    ("date", "How many Fridays are there in the year 2027?", r"\b53\b", True),
    ("date", "I start studying on Tuesday 29 December 2026. I have 5 chapters, each takes two days, and I never study on Fridays. On which date do I finish?", r"\b(?:0?9(?:th)?(?: of)? jan|jan\w* 0?9\b|2027-01-09|0?9/0?1|ninth of jan|9 يناير)", True),
    ("date", "How many days are there from 14 March 2027 to 2 September 2027?", r"\b172\b", False),
    ("date", "يوم 6 أكتوبر 2027 هيبقى يوم ايه في الأسبوع؟", r"الأربع|الاربع|wednesday", False),
    ("count", "How many times does the letter r appear in the sentence: the strawberry farmer carried three pears for her brother", r"\b13\b", False),
    ("count", "Add up the products i times j for all whole numbers i and j with 1 <= i <= j <= 5 where i + j is divisible by 3.", r"\b44\b", False),
    ("logic", "A bat and a ball cost 110 pounds together. The bat costs 100 pounds more than the ball. What does the ball cost?", r"\b5\b", True),
    ("logic", "Ali is taller than Omar. Omar is taller than Sara. Mona is shorter than Sara. Hany is taller than Ali. Who is the second shortest?", r"\bsara\b", False),
    ("logic", "خمس مكن بيعملوا 5 قطع في 5 دقايق. 100 مكنة تعمل 100 قطعة في كام دقيقة؟", r"\b5\b|خمس", True),
    ("study", "A series circuit has a 12 V source and resistors of 2, 3 and 5 ohms. What power does the 3 ohm resistor use, in watts?", r"\b4\.32\b", False),
    ("study", "For the transfer function 9 / (s^2 + 3s + 9), what is the damping ratio?", r"\b0?\.5\b|\b1/2\b", False),
    ("study", "What is the derivative of x^2 * sin(x) at x = pi? Give the number to two decimals.", r"-9\.87\b", False),
    ("trap", "Which month has 28 days?", r"\ball\b|every|كل", False),
]
_UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
                                     "sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * i for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split(), 2)}
_WORDS = "|".join([*_TENS, *sorted(_UNITS, key=len, reverse=True), "hundred", "thousand", "million"])


def _number(words: re.Match) -> str:
    total = part = 0
    for w in re.findall(_WORDS, words[0]):
        if w in _UNITS or w in _TENS:
            part += _UNITS.get(w, _TENS.get(w, 0))
        elif w == "hundred":
            part = max(part, 1) * 100
        else:
            total, part = total + max(part, 1) * (1000 if w == "thousand" else 1_000_000), 0
    return str(total + part)


def simple(answer: str) -> str:
    """Numbers in one form, however the AI wrote them: 30,656,043, 30 656 043 or thirty million ..."""
    text = answer.lower().split("\n▸")[0].translate(str.maketrans("٠١٢٣٤٥٦٧٨٩٫−‑–\u202f\u00a0\u2009", "0123456789.---   "))
    text = re.sub(r"[*_$\\{}«»]", "", re.sub(r"\\[a-z]+", " ", text))  # **bold** and \\mathbf{formulas}
    text = re.sub(rf"\b(?:{_WORDS})(?:(?:[ -]|,? and |, )(?:{_WORDS}))*\b", _number, text)
    return re.sub(r"(?<=\d)[, ٬،](?=\d{3}(?!\d))", "", text)


def is_right(answer: str, wanted: str) -> bool:
    return re.search(wanted, simple(answer)) is not None


async def ask(settings, question: str, spoken: bool) -> tuple[str, float, list[str]]:
    """One question to a 9S that knows nothing yet."""
    from .agent import Agent

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        agent = Agent.create(replace(settings, data_dir=Path(folder), docs_dirs=[], docs_semantic=False, calendar_urls=[], gmail_address="",
                                     gmail_password="", computer_control=False, learn_from_chats=False, telegram_token="", backup_folder=None))
        start = time.monotonic()
        try:
            answer = await agent.reply(question, spoken=spoken)
            return answer.text, time.monotonic() - start, [answer.provider, *answer.tools_used]
        finally:
            await agent.aclose()


async def run(settings, questions=QUESTIONS, say=print) -> list[dict]:
    room = asyncio.Semaphore(AT_ONCE)

    async def one(kind, question, wanted, spoken) -> dict:
        async with room:
            text, seconds, used = await ask(settings, question, spoken)
        failed = text.startswith("⚠️")  # no AI answered, which says nothing about how smart it is
        right = not failed and is_right(text, wanted)
        say(f"{'--' if failed else 'OK' if right else 'NO'}  {seconds:4.0f}s  {question[:70]}")
        if not right:
            say(f"        {' '.join(text.split())[:260]}")
        return {"kind": kind, "right": right, "failed": failed, "seconds": round(seconds, 1), "used": used}

    return list(await asyncio.gather(*(one(*q) for q in questions)))


def main() -> None:
    from .config import load_settings

    settings = load_settings()
    print("The same questions every time, with an empty memory. This takes a few minutes and uses some of today's free limits.\n")
    results = asyncio.run(run(settings))
    asked = [r for r in results if not r["failed"]]
    if not asked:
        print("\nNo AI answered. Try again later.")
        return
    right, times = sum(r["right"] for r in asked), sorted(r["seconds"] for r in asked)
    path = settings.data_dir / "exam.json"
    try:
        before = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        before = []
    print(f"\n{right} of {len(asked)} right, usually {times[len(times) // 2]:.0f} seconds an answer."
          + (f" {len(results) - len(asked)} got no answer, because the free services were busy." if len(asked) < len(results) else ""))
    if before:
        last = before[-1]
        print(f"Last time, on {last['when']}: {last['right']} of {last['of']}.")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps([*before, {"when": time.strftime("%Y-%m-%d %H:%M"), "right": right, "of": len(asked)}][-50:]), encoding="utf-8")
