"""Tools 9S can use: web search, reading pages, memory, and the clock."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
from datetime import datetime
from typing import Awaitable, Callable
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx
from bs4 import BeautifulSoup

from .documents import Documents
from .memory import Memory

ToolFn = Callable[..., Awaitable[str]]

MAX_PAGE_CHARS = 8000
SEARCH_BACKENDS = ("yahoo", "duckduckgo", "startpage", "mojeek", "brave")


def _schema(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {"type": "function", "function": {
        "name": name, "description": description,
        "parameters": {"type": "object", "properties": properties, "required": required}}}


def _is_public_host(host: str) -> bool:
    """Refuse private, local and cloud-metadata addresses, so a web page can't
    trick 9S into reading things inside the server's own network."""
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved
                or ip.is_multicast or ip.is_unspecified):
            return False
    return True


class Toolbox:
    def __init__(self, memory: Memory, timezone: str = "UTC",
                 client: httpx.AsyncClient | None = None, documents: Documents | None = None):
        self.memory = memory
        self.documents = documents
        self.timezone = timezone
        self.client = client or httpx.AsyncClient(
            follow_redirects=False, headers={"User-Agent": "Mozilla/5.0 (9S assistant)"})
        self._tools: dict[str, tuple[dict, ToolFn]] = {}
        self._register_defaults()

    # ---- registry ----
    def register(self, schema: dict, fn: ToolFn) -> None:
        self._tools[schema["function"]["name"]] = (schema, fn)

    @property
    def schemas(self) -> list[dict]:
        return [s for s, _ in self._tools.values()]

    async def run(self, name: str, arguments: str | dict) -> str:
        if name not in self._tools:
            return f"Error: unknown tool '{name}'."
        try:
            args = json.loads(arguments) if isinstance(arguments, str) else dict(arguments)
            if not isinstance(args, dict):
                raise ValueError("arguments must be an object")
        except (ValueError, TypeError) as exc:
            return f"Error: bad arguments for {name}: {exc}"
        try:
            return await self._tools[name][1](**args)
        except TypeError as exc:
            return f"Error: wrong arguments for {name}: {exc}"
        except Exception as exc:  # a tool failing must never crash 9S
            return f"Error while running {name}: {type(exc).__name__}: {exc}"

    # ---- tools ----
    def _register_defaults(self) -> None:
        self.register(_schema(
            "web_search", "Search the internet. Use for news, facts you are unsure of, prices, "
            "anything recent. Returns titles, links and snippets.",
            {"query": {"type": "string", "description": "What to search for"},
             "max_results": {"type": "integer", "description": "1-10, default 5"}},
            ["query"]), self.web_search)
        self.register(_schema(
            "read_webpage", "Read the main text of a web page, e.g. a link from web_search.",
            {"url": {"type": "string"}}, ["url"]), self.read_webpage)
        self.register(_schema(
            "remember", "Save a lasting fact about the user (preferences, people, schedule, "
            "goals, habits). Write it as one short sentence.",
            {"fact": {"type": "string"}}, ["fact"]), self.remember)
        self.register(_schema(
            "forget", "Delete a saved fact by its id when the user says it is wrong or outdated.",
            {"fact_id": {"type": "integer"}}, ["fact_id"]), self.forget)
        self.register(_schema(
            "search_memory", "Search past conversations and saved facts.",
            {"query": {"type": "string"}}, ["query"]), self.search_memory)
        self.register(_schema(
            "get_datetime", "Get the current date and time in the user's time zone.",
            {}, []), self.get_datetime)
        if self.documents is None:
            return
        self.register(_schema(
            "search_documents", "Search the owner's own files (university, work, notes). Finds passages "
            "by meaning and by words, in Arabic and English. Returns file name, page and text.",
            {"query": {"type": "string", "description": "What to look for, in a few words or a question"}},
            ["query"]), self.search_documents)
        self.register(_schema(
            "read_document", "Read one of the owner's documents from start to end, e.g. to summarize it. "
            "Long ones come in parts.",
            {"name": {"type": "string", "description": "File name from list_documents or search_documents"},
             "part": {"type": "integer", "description": "Which part, default 1"}},
            ["name"]), self.read_document)
        self.register(_schema(
            "list_documents", "List the names of the owner's documents.", {}, []), self.list_documents)

    async def web_search(self, query: str, max_results: int = 5) -> str:
        from ddgs import DDGS

        n = max(1, min(int(max_results or 5), 10))

        def search() -> list[dict]:
            # Free search scrapers fail now and then; try several, keep only full links.
            for backend in SEARCH_BACKENDS:
                try:
                    found = DDGS().text(query, max_results=n + 3, backend=backend)
                except Exception:
                    continue
                good = [r for r in found if str(r.get("href", "")).startswith(("http://", "https://"))]
                if good:
                    return good[:n]
            return []

        results = await asyncio.to_thread(search)
        if not results:
            return "No results (all search engines failed). Try again or rephrase."
        return "\n\n".join(
            f"[{i}] {r.get('title', '')}\n{r.get('href', '')}\n{r.get('body', '')}"
            for i, r in enumerate(results, 1))

    async def read_webpage(self, url: str) -> str:
        for _ in range(5):  # follow redirects ourselves, checking every hop
            parsed = urlparse(url)
            if parsed.scheme not in ("http", "https") or not parsed.hostname:
                return "Error: only http(s) links can be read."
            if not await asyncio.to_thread(_is_public_host, parsed.hostname):
                return "Error: that address is private or local and can't be read."
            resp = await self.client.get(url, timeout=20)
            if resp.is_redirect and "location" in resp.headers:
                url = str(resp.url.join(resp.headers["location"]))
                continue
            break
        else:
            return "Error: too many redirects."
        if resp.status_code >= 400:
            return f"Error: the page returned HTTP {resp.status_code}."
        ctype = resp.headers.get("content-type", "")
        if "html" not in ctype and "text" not in ctype:
            return f"Error: not a text page ({ctype or 'unknown type'})."
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "aside", "form", "noscript"]):
            tag.decompose()
        title = soup.title.get_text(strip=True) if soup.title else ""
        text = "\n".join(line.strip() for line in soup.get_text("\n").splitlines() if line.strip())
        if len(text) > MAX_PAGE_CHARS:
            text = text[:MAX_PAGE_CHARS] + "\n[...cut...]"
        return f"Title: {title}\nURL: {url}\n\n{text}"

    async def remember(self, fact: str) -> str:
        fact_id = self.memory.add_fact(fact)
        return f"Saved as fact #{fact_id}."

    async def forget(self, fact_id: int) -> str:
        return "Deleted." if self.memory.delete_fact(int(fact_id)) else "No fact with that id."

    async def search_memory(self, query: str) -> str:
        facts = self.memory.search_facts(query)
        msgs = self.memory.search_messages(query)
        if not facts and not msgs:
            return "Nothing found in memory."
        out = [f"fact #{f['id']}: {f['text']}" for f in facts]
        for m in msgs:
            when = datetime.fromtimestamp(m["created"], self._tz()).strftime("%Y-%m-%d")
            out.append(f"[{when}] {m['role']}: {m['content'][:400]}")
        return "\n".join(out)

    async def search_documents(self, query: str) -> str:
        hits = await asyncio.to_thread(self.documents.search, query)
        if not hits:
            return "Nothing found in the documents."
        return "\n\n".join(
            f"[{h['file']}{', ' + h['place'] if h['place'] else ''}]\n{h['text']}" for h in hits)

    async def read_document(self, name: str, part: int = 1) -> str:
        return await asyncio.to_thread(self.documents.read, name, int(part or 1))

    async def list_documents(self) -> str:
        names, total = self.documents.names(), self.documents.count()
        if not names:
            return "No documents yet."
        more = f"\n(and {total - len(names)} more)" if total > len(names) else ""
        return "\n".join(names) + more

    async def get_datetime(self) -> str:
        return datetime.now(self._tz()).strftime("%A %Y-%m-%d %H:%M (%Z)")

    def _tz(self) -> ZoneInfo:
        try:
            return ZoneInfo(self.timezone)
        except Exception:
            return ZoneInfo("UTC")

    async def aclose(self) -> None:
        await self.client.aclose()
