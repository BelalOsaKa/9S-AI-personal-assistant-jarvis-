"""Tests for reading and searching documents. A fake model stands in for the real one."""

import asyncio
import os
from pathlib import Path

import docx
import numpy as np
import pytest
from pptx import Presentation

from nines.documents import Documents, search_words
from nines.memory import Memory
from nines.readers import read_file, split_text
from nines.tools import Toolbox


class FakeEmbedder:
    """Knows one link in meaning: 'exam' is the same topic as 'امتحان'."""

    def embed(self, texts, download=False):
        return np.array([[1, 0] if ("exam" in t.lower() or "امتحان" in t) else [0, 1] for t in texts],
                        dtype=np.float32)


class BrokenEmbedder:
    def embed(self, texts, download=False):
        raise OSError("no internet")


@pytest.fixture
def folder(tmp_path):
    path = tmp_path / "uni"
    path.mkdir()
    return path


def make_docs(tmp_path, folder, embedder=None):
    return Documents(tmp_path / "docs.db", [folder], embedder)


def test_reads_word_powerpoint_and_old_arabic_text(folder):
    d = docx.Document()
    d.add_paragraph("Course outline")
    table = d.add_table(rows=1, cols=2)
    table.cell(0, 0).text, table.cell(0, 1).text = "Midterm", "30%"
    d.save(folder / "a.docx")
    text = read_file(folder / "a.docx")[0][1]
    assert "Course outline" in text and "Midterm | 30%" in text

    p = Presentation()
    slide = p.slides.add_slide(p.slide_layouts[1])
    slide.shapes.title.text = "Thermodynamics"
    slide.notes_slide.notes_text_frame.text = "remember entropy"
    p.save(folder / "b.pptx")
    place, text = read_file(folder / "b.pptx")[0]
    assert place == "slide 1" and "Thermodynamics" in text and "remember entropy" in text

    (folder / "c.txt").write_bytes("ملاحظات المحاضرة".encode("cp1256"))
    assert read_file(folder / "c.txt") == [("", "ملاحظات المحاضرة")]


def test_split_text_keeps_everything():
    text = " ".join(f"word{i}." for i in range(400))
    pieces = split_text(text, 500)
    assert all(len(p) <= 500 for p in pieces)
    assert " ".join(pieces).split() == text.split()
    assert "".join(split_text("x" * 1200, 500)) == "x" * 1200


def test_arabic_word_forms_match():
    assert search_words("والفيزياء") == search_words("فيزياء") == search_words("الفِيزياء")
    assert search_words("أحمد مكتبة") == search_words("احمد مكتبه")


def test_search_by_words_arabic_and_english(tmp_path, folder):
    (folder / "physics.txt").write_text("قوانين الفيزياء: قانون نيوتن الثاني", encoding="utf-8")
    (folder / "cooking.txt").write_text("How to bake bread", encoding="utf-8")
    docs = make_docs(tmp_path, folder)
    docs.index()
    assert docs.search("فيزياء")[0]["file"] == "uni/physics.txt"
    assert docs.search("baking")[0]["file"] == "uni/cooking.txt"
    assert docs.search("cooking")[0]["file"] == "uni/cooking.txt"  # by file name
    assert docs.search('"!! OR (') == []
    docs.close()


def test_search_by_meaning_across_languages(tmp_path, folder):
    (folder / "dates.txt").write_text("امتحان الرياضيات يوم الأحد", encoding="utf-8")
    (folder / "other.txt").write_text("وصفة الخبز", encoding="utf-8")
    docs = make_docs(tmp_path, folder, FakeEmbedder())
    docs.index()
    assert [h["file"] for h in docs.search("when is my exam")] == ["uni/dates.txt"]
    docs.close()


def test_works_without_the_model(tmp_path, folder):
    (folder / "a.txt").write_text("entropy always increases", encoding="utf-8")
    docs = make_docs(tmp_path, folder, BrokenEmbedder())
    docs.index()
    assert docs.search("entropy")[0]["file"] == "uni/a.txt"
    assert "Search by meaning is off" in docs.status()
    docs.close()


def test_index_follows_changes(tmp_path, folder):
    file = folder / "a.txt"
    file.write_text("apples", encoding="utf-8")
    docs = make_docs(tmp_path, folder, FakeEmbedder())
    assert docs.index() == "1 files read, 0 removed."
    assert docs.index() == "0 files read, 0 removed."
    file.write_text("oranges now", encoding="utf-8")
    os.utime(file, (1, 1))
    docs.index()
    assert "oranges" in docs.search("oranges")[0]["text"]
    assert "apples" not in docs.read("a.txt")
    file.unlink()
    assert docs.index() == "0 files read, 1 removed."
    assert docs.search("oranges") == [] and docs.count() == 0
    docs.close()


def test_unplugged_folder_keeps_its_index(tmp_path, folder):
    (folder / "a.txt").write_text("apples", encoding="utf-8")
    docs = make_docs(tmp_path, folder)
    docs.index()
    folder.rename(tmp_path / "gone")
    docs.index()
    assert docs.count() == 1 and "(not found!)" in docs.status()
    docs.close()


def test_skips_secrets_and_reports_broken_files(tmp_path, folder):
    (folder / "my passwords.txt").write_text("hunter2", encoding="utf-8")
    (folder / "كلمة السر.txt").write_text("hunter2", encoding="utf-8")
    (folder / ".hidden").mkdir()
    (folder / ".hidden" / "x.txt").write_text("hunter2", encoding="utf-8")
    (folder / "broken.pdf").write_bytes(b"not a pdf")
    (folder / "empty.txt").write_text("", encoding="utf-8")
    docs = make_docs(tmp_path, folder)
    docs.index()
    assert docs.search("hunter2") == []
    status = docs.status()
    assert "broken.pdf: can't be read" in status and "empty.txt: no text found" in status
    assert docs.count() == 0
    docs.close()


def test_document_tools(tmp_path, folder):
    (folder / "long.txt").write_text("intro " + "lorem ipsum " * 1500, encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("private", encoding="utf-8")
    docs = make_docs(tmp_path, folder)
    docs.index()
    tools = Toolbox(Memory(":memory:"), documents=docs)

    def call(name, args):
        return asyncio.run(tools.run(name, args))

    assert call("list_documents", {}) == "uni/long.txt"
    assert "(part 1 of 3)" in call("read_document", {"name": "long"})
    assert "(part 3 of 3)" in call("read_document", {"name": "uni/long.txt", "part": 99})
    assert "[uni/long.txt]" in call("search_documents", {"query": "lorem"})
    assert "No document with that name" in call("read_document", {"name": str(outside)})
    docs.close()


# ---------- Arabic PDFs (made-up text, saved once by Edge and once by Word) ----------

FILES = Path(__file__).parent / "files"


def test_arabic_pdf_from_browser():
    sections = read_file(FILES / "browser.pdf")
    assert [place for place, _ in sections] == ["page 1", "page 2"]
    assert sections[0][1].splitlines() == [
        "مقدمة في الديناميكا الحرارية",
        "القانون الثاني للديناميكا الحرارية ينص على أن الإنتروبيا في نظام معزول لا تقل أبداً مع مرور الزمن.",
        "موعد تسليم التقرير هو ١٥ يناير، ودرجة التقرير عشرون بالمئة من المجموع."]


def test_arabic_pdf_from_word():
    text = read_file(FILES / "word.pdf")[0][1]
    assert "الفصل الأول: الميكانيكا" in text
    assert "الساعة 10:30 في قاعة B12 مع Dr. Smith." in text
    assert "يوم ١٥ يناير ٢٠٢٧ لا يؤجل." in text
    assert "The course name is الفيزياء العامة and the code is PHY101." in text


def test_search_result_names_the_right_page(tmp_path, folder):
    (folder / "b.pdf").write_bytes((FILES / "browser.pdf").read_bytes())
    docs = make_docs(tmp_path, folder)
    docs.index()
    assert docs.search("الإنتروبيا")[0]["place"] == "page 1"
    assert docs.search("المراجع")[0]["place"] == "page 2"
    docs.close()
