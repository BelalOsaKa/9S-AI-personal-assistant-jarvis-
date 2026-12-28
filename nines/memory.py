"""9S's long-term memory: conversations and facts about you, in one SQLite file."""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY,
    conversation TEXT NOT NULL,
    channel TEXT NOT NULL DEFAULT '',
    role TEXT NOT NULL,
    content TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS facts (
    id INTEGER PRIMARY KEY,
    text TEXT NOT NULL,
    created REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    content, content='messages', content_rowid='id', tokenize='unicode61 remove_diacritics 2');
CREATE VIRTUAL TABLE IF NOT EXISTS facts_fts USING fts5(
    text, content='facts', content_rowid='id', tokenize='unicode61 remove_diacritics 2');

CREATE TRIGGER IF NOT EXISTS messages_ai AFTER INSERT ON messages BEGIN
    INSERT INTO messages_fts(rowid, content) VALUES (new.id, nines_norm(new.content));
END;
CREATE TRIGGER IF NOT EXISTS messages_ad AFTER DELETE ON messages BEGIN
    INSERT INTO messages_fts(messages_fts, rowid, content) VALUES ('delete', old.id, nines_norm(old.content));
END;
CREATE TRIGGER IF NOT EXISTS facts_ai AFTER INSERT ON facts BEGIN
    INSERT INTO facts_fts(rowid, text) VALUES (new.id, nines_norm(new.text));
END;
CREATE TRIGGER IF NOT EXISTS facts_ad AFTER DELETE ON facts BEGIN
    INSERT INTO facts_fts(facts_fts, rowid, text) VALUES ('delete', old.id, nines_norm(old.text));
END;
"""

_WORD = re.compile(r"\w+", re.UNICODE)

# Arabic diacritics (tashkeel) and tatweel, removed so a word typed with
# diacritics still matches the same word typed without them.
_AR_MARKS = re.compile("[\u0610-\u061A\u064B-\u065F\u0670\u06D6-\u06ED\u0640]")


def normalize(text: str) -> str:
    return _AR_MARKS.sub("", text)


def _fts_query(text: str) -> str:
    words = [w for w in _WORD.findall(normalize(text)) if len(w) > 1][:12]
    return " OR ".join(f'"{w}"' for w in words)


class Memory:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        # The search index stores text without Arabic diacritics; the original is kept.
        self._db.create_function("nines_norm", 1, lambda s: normalize(s or ""), deterministic=True)
        self._lock = threading.Lock()
        with self._lock:
            self._db.execute("PRAGMA journal_mode=WAL")
            self._db.executescript(_SCHEMA)
            columns = {r["name"] for r in self._db.execute("PRAGMA table_info(facts)")}
            for name in ("topic", "source"):  # databases from before 9S's training
                if name not in columns:
                    self._db.execute(f"ALTER TABLE facts ADD COLUMN {name} TEXT NOT NULL DEFAULT ''")
            self._db.commit()

    @contextmanager
    def transaction(self):
        """For modules that keep their own tables in this file. All or nothing. IMMEDIATE, so
        two running copies of 9S (web app and terminal) can't act on the same row."""
        with self._lock:
            self._db.execute("BEGIN IMMEDIATE")
            with self._db:
                yield self._db

    # ---- conversations ----
    def add_message(self, conversation: str, role: str, content: str, channel: str = "") -> None:
        with self._lock, self._db:
            self._db.execute(
                "INSERT INTO messages(conversation, channel, role, content, created) VALUES (?,?,?,?,?)",
                (conversation, channel, role, content, time.time()))

    def recent(self, conversation: str, limit: int = 20) -> list[dict]:
        since = float(self.get(f"reset:{conversation}", "0"))
        with self._lock:
            rows = self._db.execute(
                "SELECT role, content FROM messages WHERE conversation=? AND created>? "
                "ORDER BY id DESC LIMIT ?", (conversation, since, limit)).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    def history(self, conversation: str, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, role, content, channel, created FROM messages WHERE conversation=? "
                "ORDER BY id DESC LIMIT ?", (conversation, limit)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def messages_after(self, message_id: int, limit: int = 60) -> list[dict]:
        """What was said since, in all channels, without reminders."""
        with self._lock:
            rows = self._db.execute(
                "SELECT id, role, content, created FROM messages WHERE id>? AND channel!='reminder' "
                "ORDER BY id DESC LIMIT ?", (message_id, limit)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def last_message(self) -> int:
        with self._lock:
            return self._db.execute("SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()[0]

    def opened_since(self, since: float) -> list[dict]:
        """Apps and websites that were opened, from the action log."""
        with self._lock:
            rows = self._db.execute("SELECT created, tool, args FROM actions WHERE created>? AND "
                                    "tool IN ('open_app', 'open_website') AND status IN ('done', 'approved')", (since,)).fetchall()
        return [dict(r) for r in rows]

    def reminders_after(self, conversation: str, message_id: int) -> list[dict]:
        """Reminders that went off since this message, for the web app."""
        with self._lock:
            rows = self._db.execute(
                "SELECT id, content FROM messages WHERE conversation=? AND channel='reminder' AND id>? "
                "ORDER BY id LIMIT 20", (conversation, message_id)).fetchall()
        return [dict(r) for r in rows]

    def sync(self, conversation: str, after: int = 0, limit: int = 100) -> dict:
        """What an app needs to show the same chat as the others: messages newer than `after`,
        and when the current chat began."""
        since = float(self.get(f"reset:{conversation}", "0"))
        with self._lock:
            rows = self._db.execute(
                "SELECT id, role, content, channel, created FROM messages WHERE conversation=? AND id>? "
                "AND created>? ORDER BY id DESC LIMIT ?", (conversation, after, since, limit)).fetchall()
            last = self._db.execute("SELECT max(id) FROM messages").fetchone()[0] or 0
        return {"since": since, "messages": [dict(r) for r in reversed(rows)], "last": last}

    def reset(self, conversation: str) -> None:
        """Start a fresh context. Old messages stay searchable."""
        self.set(f"reset:{conversation}", str(time.time()))

    def search_messages(self, query: str, limit: int = 8) -> list[dict]:
        q = _fts_query(query)
        if not q:
            return []
        with self._lock:
            rows = self._db.execute(
                "SELECT m.role, m.content, m.created FROM messages_fts f "
                "JOIN messages m ON m.id = f.rowid WHERE messages_fts MATCH ? "
                "ORDER BY rank LIMIT ?", (q, limit)).fetchall()
        return [dict(r) for r in rows]

    # ---- facts ----
    def add_fact(self, text: str, topic: str = "", source: str = "") -> int:
        text = text.strip()
        with self._lock, self._db:
            existing = self._db.execute("SELECT id FROM facts WHERE text=?", (text,)).fetchone()
            if existing:
                return existing["id"]
            cur = self._db.execute("INSERT INTO facts(text, created, topic, source) VALUES (?,?,?,?)",
                                   (text, time.time(), topic, source))
            return cur.lastrowid

    def update_fact(self, fact_id: int, text: str, source: str = "") -> bool:
        """New words for a fact, with the same number. The search index only follows inserts and deletes."""
        text = text.strip()
        with self._lock, self._db:
            row = self._db.execute("SELECT * FROM facts WHERE id=?", (fact_id,)).fetchone()
            if not row or not text:
                return False
            self._db.execute("DELETE FROM facts WHERE id=?", (fact_id,))
            self._db.execute("INSERT INTO facts(id, text, created, topic, source) VALUES (?,?,?,?,?)",
                             (fact_id, text, time.time(), row["topic"], source or row["source"]))
            return True

    def knows(self, text: str) -> bool:
        """This fact, apart from capitals, dots and Arabic marks, is already there."""
        def simple(s: str) -> str:
            return " ".join(_WORD.findall(normalize(s).lower()))
        return any(simple(f["text"]) == simple(text) for f in self.facts(5000))

    def facts_for(self, message: str, newest: int = 40) -> list[dict]:
        """The facts worth sending with this message: the rules, the newest, and what the message is about."""
        everything = self.facts(5000)
        lessons = [f for f in everything if f["topic"] == "lesson"]
        if len(lessons) > 8:  # only those that fit, and the newest
            ids = {f["id"] for f in lessons}
            fits = {*[f["id"] for f in self.search_facts(message, 60) if f["id"] in ids][:6], *(f["id"] for f in lessons[-4:])}
            everything = [f for f in everything if f["topic"] != "lesson" or f["id"] in fits]
        if len(everything) <= newest + 20:
            return everything
        about = {f["id"] for f in self.search_facts(message, 20)}
        rules = [f["id"] for f in everything if f["topic"] == "rule"][-20:]
        rules += [f["id"] for f in everything if f["topic"] == "lesson"]
        keep = about | set(rules) | {f["id"] for f in everything[-newest:]}
        return [f for f in everything if f["id"] in keep]

    def delete_fact(self, fact_id: int) -> bool:
        with self._lock, self._db:
            return self._db.execute("DELETE FROM facts WHERE id=?", (fact_id,)).rowcount > 0

    def fact(self, fact_id: int) -> str:
        with self._lock:
            row = self._db.execute("SELECT text FROM facts WHERE id=?", (fact_id,)).fetchone()
        return row["text"] if row else ""

    def facts(self, limit: int = 60) -> list[dict]:
        with self._lock:
            rows = self._db.execute(
                "SELECT id, text, topic, source FROM facts ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in reversed(rows)]

    def search_facts(self, query: str, limit: int = 10) -> list[dict]:
        q = _fts_query(query)
        if not q:
            return []
        with self._lock:
            rows = self._db.execute(
                "SELECT f.id, f.text FROM facts_fts s JOIN facts f ON f.id = s.rowid "
                "WHERE facts_fts MATCH ? ORDER BY rank LIMIT ?", (q, limit)).fetchall()
        return [dict(r) for r in rows]

    # ---- small key/value store ----
    def get(self, key: str, default: str = "") -> str:
        with self._lock:
            row = self._db.execute("SELECT value FROM kv WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set(self, key: str, value: str) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT INTO kv(key, value) VALUES (?,?) "
                             "ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, value))

    def close(self) -> None:
        self._db.close()
