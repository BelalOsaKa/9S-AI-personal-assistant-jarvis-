"""python -m nines --check-google: says whether Google Calendar and Gmail are connected.
python -m nines --check-claude: says whether 9S can use Claude Code.

They print only counts and yes or no, never an event, a mail, a link, a password or an account.
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import time
from datetime import datetime

from .claude_code import ClaudeCode, clean_env, find_claude, hidden
from .config import Settings, load_settings
from .events import OwnCalendar, calendar_id
from .google import Calendar, Gmail, GoogleError
from .llm import LLMError


def check_google(settings: Settings, calendar=Calendar, gmail=Gmail, own=OwnCalendar) -> list[str]:
    from .tools import time_zone

    tz, out = time_zone(settings.timezone), []

    def attempt(name: str, work) -> None:
        try:
            out.append(f"[OK]  {name}: {work()}")
        except GoogleError as exc:
            out.append(f"[NO]  {name}: {exc}")
        except Exception as exc:  # its text could hold the link
            out.append(f"[NO]  {name}: something went wrong ({type(exc).__name__}).")

    if not settings.calendar_urls:
        out.append("[--]  Calendar: GOOGLE_CALENDAR_ICS is empty in .env.")
    elif any("/public/" in url for url in settings.calendar_urls):
        out.append("[NO]  Calendar: that is the public address. Copy the one called “Secret address in iCal format”.")
    else:
        attempt("Calendar", lambda: "connected, "
                f"{len(calendar(settings.calendar_urls, tz).events(datetime.now(tz).date(), 7))} events in the next 7 days.")
    password = settings.gmail_password.replace(" ", "")
    if not settings.gmail_address or not password:
        missing = [n for n, v in (("GMAIL_ADDRESS", settings.gmail_address), ("GMAIL_APP_PASSWORD", password)) if not v]
        out.append(f"[--]  Gmail: {' and '.join(missing)} {'are' if len(missing) > 1 else 'is'} empty in .env.")
    elif not re.fullmatch(r"[A-Za-z]{16}", password):  # don't send a normal password anywhere
        out.append("[NO]  Gmail: GMAIL_APP_PASSWORD isn't an app password. It must be the 16 letters that Google gives you, "
                   "not your normal password.")
    else:
        attempt("Gmail", lambda: "connected, "
                f"{len(gmail(settings.gmail_address, password, tz).search('in:inbox is:unread newer_than:1d', 20))} unread mails "
                "from the last day (20 at most).")
        if out[0].startswith("[OK]") and calendar_id(settings.calendar_urls[0]):
            attempt("Changing the calendar", lambda: own(settings.calendar_urls, tz, settings.gmail_address, password).check()
                    or "9S can add, change and delete events.")
    return out


def main() -> None:
    lines = check_google(load_settings())
    print("\n".join(lines))
    if any(line.startswith("[OK]") for line in lines):
        print("Now quit 9S from the tray icon and open it again, so it uses them.")


def check_claude(settings: Settings, command: list[str] | None = None) -> list[str]:
    command = command or [c for c in [find_claude()] if c]
    if not command:
        return ["[NO]  Claude Code isn't installed. See the README, “Claude for harder work”."]
    try:
        status = json.loads(subprocess.run([*command, "auth", "status"], capture_output=True, timeout=30, env=clean_env(),
                                           stdin=subprocess.DEVNULL, **hidden()).stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return [f"[NO]  Claude Code is installed, but it didn't start properly ({type(exc).__name__})."]
    if not status.get("loggedIn"):
        return ["[OK]  Claude Code is installed.", "[NO]  It isn't signed in. Run: claude auth login"]
    if status.get("authMethod") != "claude.ai":  # a key would cost money
        return ["[OK]  Claude Code is installed.", "[NO]  It is signed in with an API key, not with your Claude plan, and that "
                "can cost money. Run: claude auth login"]
    out = ["[OK]  Claude Code is installed and signed in with your Claude plan."]
    one = settings.providers["claude"]
    claude, start = ClaudeCode(one, one.model), time.monotonic()
    claude.command = command
    claude.remember_in(settings.data_dir / "claude.json", settings.claude_daily)
    tool = [{"type": "function", "function": {"name": "get_time", "description": "The time now", "parameters": {"type": "object", "properties": {}}}}]
    try:
        reply = asyncio.run(claude.chat(None, [{"role": "system", "content": "Use a tool for the time."},
                                               {"role": "user", "content": "What time is it?"}], tool, 90))
        seconds = f"{time.monotonic() - start:.1f} seconds"
        out.append(f"[OK]  Claude answered in {seconds} and asked for 9S's tool correctly." if reply.tool_calls else
                   f"[NO]  Claude answered in {seconds}, but didn't use 9S's tool.")
    except LLMError as exc:
        out.append(f"[NO]  {exc}")
    out.append(f"[OK]  9S uses it for harder work, at most {settings.claude_daily} requests a day." if one.enabled else
               "[--]  9S doesn't use it yet: put CLAUDE_CODE=1 in .env.")
    return out


def claude_main() -> None:
    print("\n".join(check_claude(load_settings())))
