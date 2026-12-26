"""A daily copy of what can't be made again: the memory, what 9S studied, the keys, the settings and the character.

The copies are zip files in the owner's own folder, outside the project, and nothing is sent anywhere. They hold
the keys from .env, so they belong only where nobody else can read them. The index of the documents is left out,
because 9S makes that again by itself.

    python -m nines --backup            make one now
    python -m nines --restore [file]    put one back
"""

from __future__ import annotations

import logging
import os
import re
import shutil
import socket
import sqlite3
import sys
import tempfile
import zipfile
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

from .config import ROOT, Settings

log = logging.getLogger("nines.backup")

DATABASES = ("9s.db", "study.db")
PICTURES = ("avatar", "avatar-art")
KEEP_DAYS = 7
KEEP_MONTHS = 6  # and the newest one of each earlier month, because a loss may be noticed late
_NAME = re.compile(r"9S (\d{4}-\d\d-\d\d)\.zip")
_INSIDE = re.compile(r"9s\.db|study\.db|\.env|app-settings\.json|avatar(?:-art)?/[\w-]+\.(?:png|jpg|jpeg|json)")


class BackupError(Exception):
    """Something the owner can understand."""


def app_settings() -> Path:
    return Path(os.getenv("APPDATA") or Path.home() / ".config") / "9S" / "settings.json"


def _copy_database(source: Path, target: Path) -> None:
    """Also while 9S writes to it. Copying the file wouldn't do: the newest part is in a second file."""
    with closing(sqlite3.connect(source, timeout=20)) as db, closing(sqlite3.connect(target)) as copy:
        db.backup(copy)
        if copy.execute("PRAGMA quick_check").fetchone()[0] != "ok":
            raise BackupError(f"{source.name} is damaged, so I kept the older backups and made no new one.")
        db.execute("PRAGMA wal_checkpoint(PASSIVE)")


def backups(folder: Path) -> list[Path]:
    """The newest first."""
    try:
        return sorted((f for f in folder.iterdir() if _NAME.fullmatch(f.name)), key=lambda f: f.name, reverse=True)
    except OSError:
        return []


def _tidy(folder: Path) -> None:
    months: set[str] = set()
    for i, file in enumerate(backups(folder)):
        month = _NAME.fullmatch(file.name)[1][:7]
        if i >= KEEP_DAYS and (month in months or len(months) >= KEEP_MONTHS):
            file.unlink(missing_ok=True)
        months.add(month)


def _put(source: Path, folder: Path, name: str) -> None:
    """Under its real name only when it is complete."""
    part = folder / f"{name}.part"
    try:
        shutil.copyfile(source, part)
        os.replace(part, folder / name)
    finally:
        part.unlink(missing_ok=True)


def make(settings: Settings, today: date | None = None, again: bool = False) -> list[Path]:
    """Today's backup, wherever it is still missing. Returns the new files."""
    name = f"9S {today or date.today():%Y-%m-%d}.zip"
    folders = [settings.backup_folder] if settings.backup_folder else []
    second = settings.backup_second
    # A USB stick may not be plugged in. Then it gets the next one.
    if second and Path(second.anchor or ".").exists():
        folders.append(second)
    wanted = [f for f in folders if again or not (f / name).exists()]
    if not wanted or not (settings.data_dir / "9s.db").exists():
        return []
    with tempfile.TemporaryDirectory(prefix="9s-backup-") as temporary:
        work = Path(temporary)
        ready = work / name
        with zipfile.ZipFile(ready, "w", zipfile.ZIP_DEFLATED) as out:
            for database in DATABASES:
                if (settings.data_dir / database).exists():
                    _copy_database(settings.data_dir / database, work / database)
                    out.write(work / database, database)
            for source, inside in ((ROOT / ".env", ".env"), (app_settings(), "app-settings.json")):
                if source.is_file():
                    out.write(source, inside)
            for pictures in PICTURES:
                for file in sorted((settings.data_dir / pictures).glob("*")):
                    if file.is_file() and _INSIDE.fullmatch(f"{pictures}/{file.name}"):
                        out.write(file, f"{pictures}/{file.name}", zipfile.ZIP_STORED)
        with zipfile.ZipFile(ready) as check:
            if check.testzip():
                raise BackupError("the new backup couldn't be read again.")
        made = []
        for folder in wanted:
            folder.mkdir(parents=True, exist_ok=True)
            _put(ready, folder, name)
            _tidy(folder)
            made.append(folder / name)
        return made


def restore(settings: Settings, file: Path, now: datetime | None = None) -> str:
    """The memory comes from the backup. Keys, settings and pictures only where there are none now."""
    aside = settings.data_dir / f"before-restore {now or datetime.now():%Y-%m-%d %H-%M-%S}"
    with tempfile.TemporaryDirectory(prefix="9s-restore-") as temporary:
        work = Path(temporary)
        try:
            with zipfile.ZipFile(file) as source:
                names = [n for n in source.namelist() if _INSIDE.fullmatch(n)]
                for name in names:
                    source.extract(name, work)
        except (OSError, zipfile.BadZipFile) as exc:
            raise BackupError(f"I can't read {file.name} ({type(exc).__name__}). Nothing was changed.") from None
        if "9s.db" not in names:
            raise BackupError(f"{file.name} isn't a backup of 9S. Nothing was changed.")
        for database in DATABASES:
            if database in names:
                with closing(sqlite3.connect(work / database)) as db:
                    try:
                        good = db.execute("PRAGMA quick_check").fetchone()[0] == "ok"
                    except sqlite3.DatabaseError:
                        good = False
                if not good:
                    raise BackupError(f"{database} in {file.name} is damaged. Nothing was changed.")
        aside.mkdir(parents=True)
        done = []
        for database in DATABASES:
            if database not in names:
                continue
            for old in (database, f"{database}-wal", f"{database}-shm"):
                if (settings.data_dir / old).exists():
                    os.replace(settings.data_dir / old, aside / old)
            shutil.copyfile(work / database, settings.data_dir / database)
            done.append(database)
        for name in names:
            if name in DATABASES:
                continue
            target = {".env": ROOT / ".env", "app-settings.json": app_settings()}.get(name, settings.data_dir / name)
            if not target.exists():
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(work / name, target)
                done.append(name)
    pictures = sum("/" in d for d in done)
    said = [d for d in done if "/" not in d] + ([f"{pictures} pictures"] if pictures else [])
    return f"Restored from {file.name}: {', '.join(said)}.\nWhat was there before is in {aside}"


def _running(port: int) -> bool:
    with closing(socket.socket()) as s:
        s.settimeout(1)
        return s.connect_ex(("127.0.0.1", port)) == 0


def main(args: list[str]) -> int:
    from .config import load_settings
    settings = load_settings()
    try:
        if "--backup" in args:
            made = make(settings, again=True)
            print("\n".join(f"Saved: {f}" for f in made) or "There is nothing to back up yet.")
            return 0
        if _running(settings.port):
            print("9S is running. Quit it from its icon near the clock first, then try again.")
            return 1
        given = args[args.index("--restore") + 1:]
        found = [Path(given[0])] if given else [
            f for folder in (settings.backup_folder, settings.backup_second) if folder for f in backups(folder)]
        if not found or not found[0].is_file():
            print("I found no backup. Give its place: python -m nines --restore \"E:\\9S 2030-01-31.zip\"")
            return 1
        newest = found[0] if given else max(found, key=lambda f: f.name)
        print(f"This puts back 9S's memory from {newest}.\nWhat 9S remembers now is kept in a folder beside it.")
        if input("Type yes to go on: ").strip().lower() not in ("yes", "y", "نعم"):
            print("Nothing was changed.")
            return 1
        print(restore(settings, newest))
        return 0
    except (BackupError, OSError, sqlite3.Error) as exc:
        print(f"It didn't work: {exc}", file=sys.stderr)
        return 1
