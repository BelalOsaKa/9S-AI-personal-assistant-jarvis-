"""python -m nines --check-google: says whether Google Calendar and Gmail are connected.

It prints only counts, never an event, a mail, the link or the password.
"""

from __future__ import annotations

import re
from datetime import datetime

from .config import Settings, load_settings
from .events import OwnCalendar, calendar_id
from .google import Calendar, Gmail, GoogleError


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
