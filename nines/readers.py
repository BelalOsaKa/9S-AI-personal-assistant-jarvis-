"""Turns files (PDF, Word, PowerPoint, text) into plain text, page by page."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

SUPPORTED = {".pdf", ".docx", ".pptx", ".txt", ".md"}

Section = tuple[str, str]  # (where in the file, text), e.g. ("page 3", "...")


def clean(text: str) -> str:
    # NFKC turns the special Arabic letter shapes found in many PDFs into normal letters.
    text = unicodedata.normalize("NFKC", text).replace("\x00", "")
    text = re.sub(r"[ \t ]+", " ", text)
    return re.sub(r"\s*\n\s*\n\s*", "\n\n", text).strip()


def _read_pdf(path: Path) -> list[Section]:
    from .pdf_text import read_pdf

    # Join words that were split with a hyphen at the end of a line.
    return [(where, re.sub(r"(?<=[a-z])-\n(?=[a-z])", "", text)) for where, text in read_pdf(path)]


def _table_text(table) -> str:
    return "\n".join(" | ".join(c.text.strip() for c in row.cells) for row in table.rows)


def _read_docx(path: Path) -> list[Section]:
    import docx
    from docx.table import Table

    parts = [_table_text(block) if isinstance(block, Table) else block.text
             for block in docx.Document(str(path)).iter_inner_content()]
    return [("", "\n".join(parts))]


def _shape_text(shapes) -> list[str]:
    out = []
    for shape in shapes:
        if hasattr(shape, "shapes"):  # a group of shapes
            out += _shape_text(shape.shapes)
        elif getattr(shape, "has_table", False):
            out.append(_table_text(shape.table))
        elif shape.has_text_frame:
            out.append(shape.text_frame.text)
    return out


def _read_pptx(path: Path) -> list[Section]:
    from pptx import Presentation

    sections = []
    for i, slide in enumerate(Presentation(str(path)).slides, 1):
        parts = _shape_text(slide.shapes)
        if slide.has_notes_slide and slide.notes_slide.notes_text_frame:
            notes = slide.notes_slide.notes_text_frame.text.strip()
            if notes:
                parts.append("Notes: " + notes)
        sections.append((f"slide {i}", "\n".join(parts)))
    return sections


def _read_text(path: Path) -> list[Section]:
    data = path.read_bytes()
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return [("", data.decode("utf-16", errors="replace"))]
    try:
        return [("", data.decode("utf-8-sig"))]
    except UnicodeDecodeError:
        return [("", data.decode("cp1256", errors="replace"))]  # older Arabic Windows files


_READERS = {".pdf": _read_pdf, ".docx": _read_docx, ".pptx": _read_pptx,
            ".txt": _read_text, ".md": _read_text}


def read_file(path: Path) -> list[Section]:
    """Returns the non-empty sections of a file. Raises if it can't be read."""
    sections = ((where, clean(text)) for where, text in _READERS.get(path.suffix.lower(), _read_text)(path))
    return [(where, text) for where, text in sections if text]


def split_text(text: str, size: int = 500) -> list[str]:
    """Splits text into pieces of at most `size` characters, at natural breaks."""
    pieces: list[str] = []
    while len(text) > size:
        window = text[:size]
        cut = 0
        for pattern in (r"\n\n", r"\n", r"[.!?؟。](?=\s)", r"\s"):
            ends = [m.end() for m in re.finditer(pattern, window)]
            if ends and ends[-1] > size // 3:
                cut = ends[-1]
                break
        cut = cut or size
        pieces.append(text[:cut].strip())
        text = text[cut:].strip()
    pieces.append(text)
    return [p for p in pieces if p]
