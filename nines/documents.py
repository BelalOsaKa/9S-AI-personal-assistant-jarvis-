"""Searchable index of your documents, kept on this computer in data/docs.db.

Search combines two methods: exact words (SQLite full-text search) and meaning
(a small multilingual model that runs locally, so an English question can find
an Arabic page). The index can always be rebuilt from your files.

Update it by hand with:  python -m nines.documents
"""

from __future__ import annotations

import logging
import os
import re
import sqlite3
import threading
from pathlib import Path

import numpy as np

from .memory import normalize
from .readers import SUPPORTED, read_file, split_text

log = logging.getLogger("nines.documents")

MAX_FILE_MB = 60
MAX_FILES = 3000  # in a folder that is connected by asking for it
MAX_READ_CHARS = 8000
MIN_SIMILARITY = 0.25
MODEL = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"
SKIP_DIRS = {"node_modules", "__pycache__", "venv", "env", "$recycle.bin", "site-packages"}
# Files that look like they hold secrets are never read.
SENSITIVE = re.compile(r"passw|secret|credential|private.?key|recovery.?code|كلمة.?(ال)?سر|كلمات.?(ال)?سر|باسورد",
                       re.IGNORECASE)
_ONLINE_ONLY = 0x400000  # Windows flag: OneDrive file that isn't downloaded

_SCHEMA = """
CREATE TABLE IF NOT EXISTS files (
    id INTEGER PRIMARY KEY, path TEXT UNIQUE NOT NULL, label TEXT NOT NULL,
    mtime REAL NOT NULL, size INTEGER NOT NULL, problem TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS chunks (
    id INTEGER PRIMARY KEY, file_id INTEGER NOT NULL, pos INTEGER NOT NULL,
    place TEXT NOT NULL, text TEXT NOT NULL, vec BLOB);
CREATE INDEX IF NOT EXISTS chunks_file ON chunks(file_id, pos);
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(name, body, tokenize='porter unicode61');
"""

_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه",
                          "ی": "ي", "ھ": "ه", "ک": "ك"})  # look-alikes found in some PDFs
_PREFIX = re.compile(r"^(?:[وف]?(?:ال|بال|كال|لل))(?=\w{3})")
_WORD = re.compile(r"[^\W_]+")


def search_words(text: str) -> list[str]:
    """Words in a simple form, so الفيزياء, فيزياء and والفيزياء all match."""
    return [_PREFIX.sub("", w) for w in _WORD.findall(normalize(text).translate(_LETTERS).lower())]


class Embedder:
    """The local model that turns text into numbers that capture its meaning."""

    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        self._model = None
        self._lock = threading.Lock()

    def _load(self, download: bool):
        with self._lock:
            if self._model is None:
                os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
                os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
                from fastembed import TextEmbedding
                from loguru import logger

                logger.disable("fastembed")  # it reports "model not found" before the first download

                def make(local: bool):
                    return TextEmbedding(MODEL, cache_dir=str(self.cache_dir), threads=2,
                                         local_files_only=local)
                try:
                    self._model = make(True)
                except Exception:
                    if not download:
                        raise
                    log.info("downloading the search model (about 220 MB, only once)")
                    self._model = make(False)
            return self._model

    def embed(self, texts: list[str], download: bool = False) -> np.ndarray:
        vecs = np.array(list(self._load(download).embed(texts, batch_size=16)), dtype=np.float32)
        return vecs / np.maximum(np.linalg.norm(vecs, axis=1, keepdims=True), 1e-9)


class Documents:
    def __init__(self, db_path: Path, folders: list[Path], embedder=None):
        self.folders = [Path(f).resolve() for f in folders]
        self.embedder = embedder
        self.note = ""  # shown in the status, e.g. why search by meaning is off
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(db_path), check_same_thread=False, timeout=30)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        self._indexing = threading.Lock()
        self._stop = threading.Event()
        self._again = False
        self._changes = 0
        self._cache: tuple | None = None
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(_SCHEMA)

    def _rows(self, sql: str, args: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return self._db.execute(sql, args).fetchall()

    def count_in(self, folder: Path, most: int = MAX_FILES + 1) -> int:
        """How many files there are to read, looking no further than |most|."""
        return sum(1 for _ in zip(range(most), self._files_in(folder)))

    def connect(self, folder: Path) -> bool:
        """Read this folder too from now on. False if it already is."""
        folder = Path(folder).resolve()
        if any(folder == f or folder.is_relative_to(f) for f in self.folders):
            return False
        self.folders = [f for f in self.folders if not f.is_relative_to(folder)] + [folder]
        return True

    def disconnect(self, folder: Path) -> None:
        """The next index() forgets its files."""
        self.folders = [f for f in self.folders if f != Path(folder).resolve()]

    # ---- building the index ----
    def _find_files(self) -> dict[str, tuple[str, float, int]]:
        return {path: about for folder in self.folders for path, about in self._files_in(folder)}

    @staticmethod
    def _files_in(folder: Path):
        for base, dirs, names in os.walk(folder):
            dirs[:] = [d for d in dirs if not d.startswith(".") and d.lower() not in SKIP_DIRS]
            for name in names:
                path = Path(base) / name
                if (path.suffix.lower() not in SUPPORTED or name.startswith(("~$", "."))
                        or SENSITIVE.search(str(path.relative_to(folder)))):
                    continue
                try:
                    info = path.stat()
                except OSError:
                    continue
                if getattr(info, "st_file_attributes", 0) & _ONLINE_ONLY:
                    continue
                label = (Path(folder.name) / path.relative_to(folder)).as_posix()
                yield str(path), (label, info.st_mtime, info.st_size)

    def index(self) -> str:
        """Reads new and changed files and forgets deleted ones."""
        if not self._indexing.acquire(blocking=False):
            self._again = True  # the folders may have changed since it started
            return "Already indexing."
        try:
            done = self._index()
            while self._again and not self._stop.is_set():
                self._again = False
                done = self._index()
            return done
        finally:
            self._indexing.release()

    def _index(self) -> str:
        found = self._find_files()
        known = {r["path"]: r for r in self._rows("SELECT * FROM files")}
        missing_folders = [f for f in self.folders if not f.is_dir()]
        added = removed = 0
        for path, row in known.items():
            # Keep files of a folder that is only temporarily gone (e.g. an unplugged USB drive).
            if path not in found and not any(Path(path).is_relative_to(f) for f in missing_folders):
                self._replace(row["id"], None, [])
                removed += 1
        for path, (label, mtime, size) in found.items():
            if self._stop.is_set():
                return "Stopped."
            old = known.get(path)
            if old and old["mtime"] == mtime and old["size"] == size and old["label"] == label:
                continue
            chunks, problem = [], ""
            if size > MAX_FILE_MB * 1024 * 1024:
                problem = f"larger than {MAX_FILE_MB} MB"
            else:
                try:
                    chunks = [(place, piece) for place, text in read_file(Path(path))
                              for piece in split_text(text)]
                    if not chunks:
                        problem = "no text found (maybe a scan or empty)"
                except Exception as exc:  # one broken file must not stop the rest
                    problem = f"can't be read: {exc}"[:200]
            self._replace(old["id"] if old else None, (path, label, mtime, size, problem), chunks)
            added += 1
        self._embed_missing()
        return f"{added} files read, {removed} removed."

    def _replace(self, old_id: int | None, file: tuple | None, chunks: list[tuple[str, str]]) -> None:
        with self._lock, self._db:
            if old_id is not None:
                self._db.execute("DELETE FROM chunks_fts WHERE rowid IN "
                                 "(SELECT id FROM chunks WHERE file_id=?)", (old_id,))
                self._db.execute("DELETE FROM chunks WHERE file_id=?", (old_id,))
                self._db.execute("DELETE FROM files WHERE id=?", (old_id,))
            if file is not None:
                file_id = self._db.execute(
                    "INSERT OR REPLACE INTO files(path, label, mtime, size, problem) VALUES (?,?,?,?,?)",
                    file).lastrowid
                name = " ".join(search_words(Path(file[1]).stem))
                for pos, (place, text) in enumerate(chunks):
                    chunk_id = self._db.execute(
                        "INSERT INTO chunks(file_id, pos, place, text) VALUES (?,?,?,?)",
                        (file_id, pos, place, text)).lastrowid
                    self._db.execute("INSERT INTO chunks_fts(rowid, name, body) VALUES (?,?,?)",
                                     (chunk_id, name, " ".join(search_words(text))))
            self._changes += 1

    def _embed_missing(self) -> None:
        while self.embedder and not self._stop.is_set():
            rows = self._rows("SELECT id, text FROM chunks WHERE vec IS NULL LIMIT 64")
            if not rows:
                return
            try:
                vecs = self.embedder.embed([r["text"] for r in rows], download=True)
            except Exception as exc:
                self.note = "Search by meaning is off (model unavailable); searching by words only."
                log.warning("search model unavailable: %s", exc)
                return
            self.note = ""
            with self._lock, self._db:
                self._db.executemany("UPDATE chunks SET vec=? WHERE id=?",
                                     [(v.tobytes(), r["id"]) for v, r in zip(vecs, rows)])
                self._changes += 1

    # ---- searching ----
    def _vectors(self) -> tuple[np.ndarray, np.ndarray]:
        with self._lock:
            # data_version changes when another 9S process updates the index.
            version = (self._changes, self._db.execute("PRAGMA data_version").fetchone()[0])
            if self._cache is None or self._cache[0] != version:
                rows = self._db.execute("SELECT id, vec FROM chunks WHERE vec IS NOT NULL").fetchall()
                ids = np.array([r["id"] for r in rows], dtype=np.int64)
                matrix = (np.frombuffer(b"".join(r["vec"] for r in rows), dtype=np.float32)
                          .reshape(len(rows), -1) if rows else np.zeros((0, 1), dtype=np.float32))
                self._cache = (version, ids, matrix)
            return self._cache[1], self._cache[2]

    def search(self, query: str, limit: int = 5) -> list[dict]:
        rankings: list[list[int]] = []
        words = list(dict.fromkeys(search_words(query)))[:20]
        if words:
            rankings.append([r["rowid"] for r in self._rows(
                "SELECT rowid FROM chunks_fts WHERE chunks_fts MATCH ? ORDER BY rank LIMIT 30",
                (" OR ".join(f'"{w}"' for w in words),))])
        ids, matrix = self._vectors()
        if self.embedder and len(ids):
            try:
                scores = matrix @ self.embedder.embed([query])[0]
                best = np.argsort(-scores)[:30]
                rankings.append([int(ids[i]) for i in best if scores[i] >= MIN_SIMILARITY])
            except Exception as exc:
                log.warning("search by meaning failed: %s", exc)
        # Combine both lists: a piece ranked high in either (or both) wins.
        points: dict[int, float] = {}
        for ranking in rankings:
            for place, chunk_id in enumerate(ranking):
                points[chunk_id] = points.get(chunk_id, 0) + 1 / (60 + place)

        results: list[dict] = []
        shown: set[tuple[int, int]] = set()
        for chunk_id in sorted(points, key=points.get, reverse=True):
            hit = self._rows("SELECT c.file_id, c.pos, c.place, f.label FROM chunks c "
                             "JOIN files f ON f.id = c.file_id WHERE c.id=?", (chunk_id,))
            if not hit or (hit[0]["file_id"], hit[0]["pos"]) in shown:
                continue
            h = hit[0]
            # Include the text just before and after on the same page, so the passage makes sense.
            around = self._rows("SELECT pos, text FROM chunks WHERE file_id=? AND place=? "
                                "AND pos BETWEEN ? AND ? ORDER BY pos",
                                (h["file_id"], h["place"], h["pos"] - 1, h["pos"] + 1))
            around = [r for r in around if (h["file_id"], r["pos"]) not in shown]
            shown.update((h["file_id"], r["pos"]) for r in around)
            results.append({"file": h["label"], "place": h["place"],
                            "text": "\n".join(r["text"] for r in around)})
            if len(results) >= limit:
                break
        return results

    def read(self, name: str, part: int = 1) -> str:
        """Text of one indexed document. Only indexed files can be read, never other paths."""
        files = self._rows("SELECT id, label, problem FROM files ORDER BY label")
        wanted = " ".join(search_words(name))
        matches = [f for f in files if f["label"] == name]
        matches = matches or [f for f in files if wanted and wanted in " ".join(search_words(f["label"]))]
        if not matches:
            return "No document with that name. Use list_documents to see the names."
        if len(matches) > 1:
            return "Several documents match, use the full name:\n" + "\n".join(
                f["label"] for f in matches[:20])
        doc = matches[0]
        if doc["problem"]:
            return f"{doc['label']}: {doc['problem']}."
        lines, last = [], None
        for r in self._rows("SELECT place, text FROM chunks WHERE file_id=? ORDER BY pos", (doc["id"],)):
            if r["place"] and r["place"] != last:
                lines.append(f"\n[{r['place']}]")
            last = r["place"]
            lines.append(r["text"])
        text = "\n".join(lines).strip()
        total = max(1, -(-len(text) // MAX_READ_CHARS))
        part = max(1, min(part, total))
        return (f"{doc['label']} (part {part} of {total})\n\n"
                + text[(part - 1) * MAX_READ_CHARS: part * MAX_READ_CHARS])

    def names(self, limit: int = 200) -> list[str]:
        return [r["label"] for r in self._rows(
            "SELECT label FROM files WHERE problem='' ORDER BY label LIMIT ?", (limit,))]

    def count(self) -> int:
        return self._rows("SELECT COUNT(*) n FROM files WHERE problem=''")[0]["n"]

    def status(self) -> str:
        lines = [f"{self.count()} documents ready." + (" Indexing now…" if self._indexing.locked() else ""),
                 "Folders:"]
        lines += [f"- {f}" + ("" if f.is_dir() else "  (not found!)") for f in self.folders]
        bad = self._rows("SELECT label, problem FROM files WHERE problem<>'' ORDER BY label")
        if bad:
            lines.append(f"Couldn't use {len(bad)} files:")
            lines += [f"- {r['label']}: {r['problem']}" for r in bad[:15]]
        if self.note:
            lines.append(self.note)
        return "\n".join(lines)

    def close(self) -> None:
        self._stop.set()
        with self._indexing, self._lock:  # wait for a running index to stop
            self._db.close()


def create_documents(settings) -> Documents:
    embedder = Embedder(settings.data_dir / "models") if settings.docs_semantic else None
    return Documents(settings.data_dir / "docs.db", settings.docs_dirs, embedder)


def main() -> None:
    import sys

    from .config import load_settings

    logging.basicConfig(level=logging.INFO, format="%(message)s")
    sys.stdout.reconfigure(encoding="utf-8")
    docs = create_documents(load_settings())
    print(docs.index())
    print(docs.status())
    docs.close()


if __name__ == "__main__":
    main()
