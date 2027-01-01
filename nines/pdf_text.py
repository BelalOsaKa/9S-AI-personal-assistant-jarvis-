"""Reads text from PDFs, with Arabic and numbers in the right order.

A PDF stores where each letter is drawn, not the order you read them in, and
PDF libraries often scramble Arabic because of that ("١٥ يناير" becoming "٥١").
So for lines with Arabic we sort the letters by their position on the page and
rebuild the reading order: right to left, with numbers and English left to right.
"""

from __future__ import annotations

import ctypes
import re
import threading
import unicodedata
from dataclasses import dataclass
from itertools import groupby
from pathlib import Path

import pypdfium2 as pdfium
import pypdfium2.raw as raw

_D = r"0-9\u0660-\u0669\u06F0-\u06F9"  # digits, English and Arabic
_L = r"A-Za-z\u00C0-\u024F\u0370-\u04FF"  # Latin, Greek, Cyrillic letters
_NOT_ARABIC = r"[^\u0600-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFC\n]"
_ARABIC = re.compile(r"[\u0620-\u065F\u066E-\u06D3\u06FA-\u06FF\u0750-\u077F\uFB50-\uFDFF\uFE70-\uFEFC]")
_LATIN = re.compile(rf"[{_L}]")
_NUMBER = re.compile(rf"%?[{_D}]+(?:[/.,:\u066B\u066C][{_D}]+)*%?")
# In a right-to-left line: a stretch of English words and digits, or a number.
_LTR_RUN = re.compile(rf"%?[{_L}0-9](?:{_NOT_ARABIC}*[{_L}0-9])?%?|{_NUMBER.pattern}")
_RTL_RUN = re.compile(r"[؀-ۿݐ-ݿ](?:[^A-Za-z0-9\n]*[؀-ۿݐ-ݿ])?")
_SWAP = str.maketrans("()[]{}", ")(][}{")
_ONE_AT_A_TIME = threading.Lock()  # PDFium crashes the whole program if two threads use it at once


@dataclass
class Char:
    letter: str
    y: float  # the line the letter sits on
    left: float
    right: float
    height: float

    @property
    def middle(self) -> float:
        return (self.left + self.right) / 2


def _flip_ltr(match: re.Match) -> str:
    run = match.group()
    if _LATIN.search(run):
        return run[::-1]
    # Numbers only: flip each number but keep their right-to-left order.
    return _NUMBER.sub(lambda m: m.group()[::-1], run)


def _fix_brackets(text: str) -> str:
    """Brackets are drawn mirrored in right-to-left text. Undo that if needed."""
    first = re.search(r"[()\[\]{}]", text)
    return text.translate(_SWAP) if first and first.group() in ")]}" else text


def _split_lines(chars: list[Char]) -> list[list[Char]]:
    """PDFium sometimes joins two wrapped lines of Arabic. Split them by height, top first."""
    chars = sorted(chars, key=lambda c: -c.y)
    lines = [[chars[0]]]
    for char in chars[1:]:
        if lines[-1][-1].y - char.y > 0.5 * char.height:
            lines.append([])
        lines[-1].append(char)
    return lines


def _unfold_ligatures(chars: list[Char]) -> list[Char]:
    """Letters drawn as one joined shape (like lam-alef) share one position, and
    PDFium lists them backwards. Put each such group back in order."""
    out: list[Char] = []
    for _, group in groupby(chars, key=lambda c: (c.left, c.right)):
        letters = list(group)
        out += reversed(letters) if all(_ARABIC.match(c.letter) for c in letters) else letters
    return out


def order_line(chars: list[Char]) -> str:
    """Text of one line, in reading order, from letters and their positions."""
    marks = [c for c in chars if unicodedata.combining(c.letter)]
    chars = [c for c in chars if not unicodedata.combining(c.letter)]
    if not chars:
        return ""
    heights = sorted(c.height for c in chars)
    gap = 0.1 * heights[int(len(heights) * 0.8)]  # a wider gap than this is a space
    text = "".join(c.letter for c in chars)
    rtl = len(_ARABIC.findall(text)) >= len(_LATIN.findall(text))
    chars.sort(key=lambda c: c.middle, reverse=rtl)
    if rtl:
        chars = _unfold_ligatures(chars)
    # Accents (tashkeel) are drawn above or below a letter: attach each to the nearest one.
    accents: dict[int, str] = {}
    for mark in marks:
        base = min(chars, key=lambda c: abs(c.middle - mark.middle))
        accents[id(base)] = accents.get(id(base), "") + mark.letter
    out: list[str] = []
    prev: Char | None = None
    for char in chars:
        if prev and (prev.left - char.right if rtl else char.left - prev.right) > gap:
            out.append(" ")
        out.append(char.letter + accents.get(id(char), ""))
        prev = char
    line = "".join(out)
    if rtl:
        return _fix_brackets(_LTR_RUN.sub(_flip_ltr, line))
    return _RTL_RUN.sub(lambda m: _NUMBER.sub(lambda n: n.group()[::-1], m.group()[::-1]), line)


def _letter(code: int) -> str:
    if code in (2, 0xFFFE):  # how PDFium marks a word split at the end of a line
        return "-"
    return "" if code < 32 or 0xD800 <= code <= 0xDFFF or code == 0xFFFF else chr(code)


def _char(textpage, index: int, letter: str) -> Char | None:
    # Spaces are skipped: their stored position can't be trusted, the gaps between letters can.
    if not letter.strip():
        return None
    left, bottom, right, top = textpage.get_charbox(index, loose=True)
    x, y = ctypes.c_double(), ctypes.c_double()
    raw.FPDFText_GetCharOrigin(textpage.raw, index, x, y)
    return Char(letter, y.value, left, right, top - bottom)


def _join_pieces(pieces: list[list[Char]]) -> list[list[Char]]:
    """A line of Arabic can arrive in several pieces, far apart in the list. Join pieces
    that sit next to each other on the same line. Columns stay apart (wide gap)."""
    joined: list[list[Char]] = []
    for piece in sorted(pieces, key=len, reverse=True):
        left, right = min(c.left for c in piece), max(c.right for c in piece)
        height = max(c.height for c in piece)
        for line in joined:
            space = max(left - max(c.right for c in line), min(c.left for c in line) - right)
            if abs(line[0].y - piece[0].y) < 0.4 * height and space < 1.2 * height:
                line += piece
                break
        else:
            joined.append(list(piece))
    # Each line goes where its longest piece was.
    position = {id(piece[0]): i for i, piece in enumerate(pieces)}
    return sorted(joined, key=lambda line: position[id(line[0])])


def _page_text(page) -> str:
    textpage = page.get_textpage()
    try:
        letters = [_letter(raw.FPDFText_GetUnicode(textpage.raw, i))
                   for i in range(textpage.count_chars())]
        plain = textpage.get_text_bounded()
        if not _ARABIC.search("".join(letters)):
            return unicodedata.normalize("NFKC", plain.replace("\r\n", "\n").replace("\ufffe", "-")
                                         .replace("\x02", "-"))
        pieces: list[list[Char]] = []
        line: list[Char] = []
        for i in range(len(letters) + 1):
            code = raw.FPDFText_GetUnicode(textpage.raw, i) if i < len(letters) else 10
            if code in (10, 13):
                if line:
                    pieces += _split_lines(line)
                line = []
            elif char := _char(textpage, i, letters[i]):
                line.append(char)
        return unicodedata.normalize("NFKC", "\n".join(order_line(p) for p in _join_pieces(pieces)))
    finally:
        textpage.close()


def read_pdf(source: Path | bytes, enough: int = 0) -> list[tuple[str, str]]:
    """The text of every page, or of the first ones until there are |enough| letters."""
    with _ONE_AT_A_TIME:
        doc = pdfium.PdfDocument(source if isinstance(source, bytes) else str(source))
    try:
        sections = []
        for i in range(len(doc)):
            with _ONE_AT_A_TIME:  # for each page, so a question doesn't wait for a whole folder of lectures
                page = doc[i]
                try:
                    sections.append((f"page {i + 1}", _page_text(page)))
                finally:
                    page.close()
            if enough and sum(len(text) for _, text in sections) > enough:
                break
        return sections
    finally:
        with _ONE_AT_A_TIME:
            doc.close()
