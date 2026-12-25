"""Word documents from simple Markdown, in Documents\\9S. An existing file is never overwritten."""

from __future__ import annotations

import re
from pathlib import Path

from .reminders import is_arabic


_LINK = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")


def _add_text(paragraph, text: str) -> None:
    for part in re.split(r"(\*\*[^*]+\*\*)", text):
        if part:
            paragraph.add_run(part.strip("*") if part.startswith("**") else part.replace("`", "")).bold = part.startswith("**") or None


def _add_link(paragraph, words: str, address: str) -> None:
    from docx.opc.constants import RELATIONSHIP_TYPE
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn
    from docx.shared import RGBColor

    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), paragraph.part.relate_to(address, RELATIONSHIP_TYPE.HYPERLINK, is_external=True))
    run = paragraph.add_run(words.replace("**", ""))
    run.font.underline, run.font.color.rgb = True, RGBColor(0x05, 0x63, 0xC1)
    link.append(run._r)
    paragraph._p.append(link)


def _write(paragraph, text: str) -> None:
    at = 0
    text = re.sub(r"(?<![\w*])\*([^*\s](?:[^*\n]*[^*\s])?)\*(?![\w*])", r"\1", text)  # italics
    text = re.sub(r"\*\*(\[[^\]\n]+\]\([^)\s]+\))\*\*", r"\1", text)  # a bold link
    for m in _LINK.finditer(text):
        _add_text(paragraph, text[at:m.start()])
        _add_link(paragraph, m[1], m[2])
        at = m.end()
    _add_text(paragraph, text[at:])


def _right_to_left(paragraph) -> None:
    from docx.oxml import OxmlElement

    paragraph._p.get_or_add_pPr().append(OxmlElement("w:bidi"))
    for run in paragraph._p.xpath(".//w:r"):
        run.get_or_add_rPr().append(OxmlElement("w:rtl"))


def save(folder: Path, title: str, text: str) -> Path:
    import docx

    document = docx.Document()
    rtl = is_arabic(title + text[:300])

    def add(line: str, style: str | None = None, to=None):
        paragraph = to or document.add_paragraph(style=style)
        _write(paragraph, line)
        if rtl:
            _right_to_left(paragraph)

    add(title, "Title")
    lines = text.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if line.startswith("|") and line.count("|") > 2:
            rows = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r":?-+:?", c) for c in cells):
                    rows.append(cells)
                i += 1
            if rows:
                table = document.add_table(rows=0, cols=max(map(len, rows)), style="Table Grid")
                for row in rows:
                    for cell, words in zip(table.add_row().cells, row):
                        add(words, to=cell.paragraphs[0])
            continue
        i += 1
        if not line or re.fullmatch(r"-{3,}|\*{3,}", line):
            continue
        if m := re.match(r"(#{1,6})\s+(.*)", line):
            add(m[2].replace("**", ""), f"Heading {min(len(m[1]), 4)}")
        elif m := re.match(r"[-*•]\s+(.*)", line):
            add(m[1], "List Bullet")
        elif m := re.match(r"\d{1,3}[.)]\s+(.*)", line):
            add(m[1], "List Number")
        else:
            add(line)
    folder.mkdir(parents=True, exist_ok=True)
    name = " ".join(re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", title).split())[:80].strip(". ") or "9S"
    if re.fullmatch(r"(?i)con|prn|aux|nul|com\d|lpt\d", name):
        name = "9S " + name
    for n in range(1, 1000):
        path = folder / (f"{name}.docx" if n == 1 else f"{name} ({n}).docx")
        try:
            with path.open("xb") as file:
                document.save(file)
            return path
        except FileExistsError:
            continue
    raise OSError("there are too many files with that name.")
