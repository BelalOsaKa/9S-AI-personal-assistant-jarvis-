"""Controls this Windows computer: apps, websites, volume, media, screenshots and files.

There is no way to run commands from here. Every action is one of a few fixed ones, apps come only from the
Start menu. Files can be on any drive, but Windows, installed programs and 9S itself are only looked at, never
changed. What needs a "yes" is decided in tools.py.
"""

from __future__ import annotations

import base64
import ctypes
import difflib
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from collections import deque
from ctypes import wintypes
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import ROOT
from .memory import normalize
from .readers import SUPPORTED, read_file

# Files that can only be looked at or played. Anything else (programs, scripts, shortcuts, web pages,
# Office files with macros) could run something, so it is only shown in its folder.
SAFE_TO_OPEN = set(
    ".pdf .docx .doc .pptx .ppt .ppsx .xlsx .xls .csv .txt .md .rtf .odt .ods .odp .epub "
    ".png .jpg .jpeg .gif .webp .bmp .heic .tif .tiff .mp3 .wav .m4a .flac .ogg .aac .wma "
    ".mp4 .mkv .mov .avi .webm .wmv .m4v .zip .rar .7z .psd .ai".split())
KINDS = {
    "document": set(".pdf .docx .doc .pptx .ppt .ppsx .xlsx .xls .csv .txt .md .rtf .odt .ods .odp .epub".split()),
    "picture": set(".png .jpg .jpeg .gif .webp .bmp .heic .tif .tiff .psd .ai .svg".split()),
    "audio": set(".mp3 .wav .m4a .flac .ogg .aac .wma".split()),
    "video": set(".mp4 .mkv .mov .avi .webm .wmv .m4v".split()),
}
SKIP_FOLDERS = {"node_modules", "__pycache__", "appdata", "venv", "$recycle.bin", "system volume information"}
SEARCH_SECONDS = 6.0  # looking through folders stops then
NAMES_SECONDS = 30 * 60  # how long the list of all names is good for
BIG = 20_000_000  # files from this size on are remembered for "what takes up my space?"
# At the top of a drive: Windows and the installed programs. Changing them breaks things.
SYSTEM = {"windows", "program files", "program files (x86)", "programdata", "$recycle.bin", "system volume information",
          "recovery", "boot", "efi", "documents and settings", "$windows.~bt", "$windows.~ws", "$winreagent", "msocache"}
STARTUP = "\\start menu\\programs\\startup"  # Windows runs whatever is in there
READABLE = SUPPORTED | set(".csv .tsv .log .json .xml .yaml .yml .ini .srt .tex .py .js .ts .java .c .h .cpp .cs .dart "
                           ".html .css .sql .m .r .ipynb".split())
READ_BYTES = 50_000_000
READ_CHARS = 12_000  # in one part
HIDDEN = 0x2 | 0x4  # the Windows marks for hidden and system files
POWER_DELAY = 10.0  # so the answer is heard before the computer goes off
MEDIA_KEYS = {"play_pause": 0xB3, "next": 0xB0, "previous": 0xB1, "stop": 0xB2}
KNOWN_FOLDERS = {
    "Desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641", "Documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "Downloads": "374DE290-123F-4565-9164-39C4925E467B", "Pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "Music": "4BD8D571-6D19-48D3-BE97-422220080E43", "Videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
}


class ComputerError(Exception):
    """Something that can't be done, in words the AI can pass on."""


@dataclass
class App:
    name: str
    id: str


@dataclass
class Change:
    """Something 9S did to a file, so that it can be taken back."""
    kind: str  # "moved", "created" or "deleted"
    old: Path  # where it was, or the new folder
    new: Path | None
    order: object  # which order of the owner it was for


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W_]+", re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", _simple(text)))


def match_apps(query: str, apps: list[App]) -> list[App]:
    """The app that was meant. Several, if it isn't clear which."""
    wanted = _words(query)
    if not wanted:
        return []
    scores: list[tuple[float, App]] = []
    for app in apps:
        words = _words(app.name)
        if words == wanted:
            return [app]
        if all(w in words for w in wanted):  # "chrome" -> "Google Chrome"; fewer other words is better
            scores.append((10 - (len(words) - len(wanted)), app))
        elif "".join(wanted) == "".join(words):
            scores.append((11, app))
    if not scores and wanted[0] in ("microsoft", "google", "adobe") and len(wanted) > 1:  # "Microsoft Word" is just "Word" in the Start menu
        return match_apps(" ".join(wanted[1:]), apps)
    if not scores:  # maybe misheard or misspelled
        for app in apps:
            close = difflib.SequenceMatcher(None, " ".join(wanted), " ".join(_words(app.name))).ratio()
            if close >= 0.8:
                scores.append((close, app))
    best = max((s for s, _ in scores), default=0)
    return [app for s, app in scores if s == best]


def _simple(text: str) -> str:
    return normalize(text).lower().translate(str.maketrans("أإآىة", "ااايه"))


def _size(n: int) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB" if n >= 1e6 else f"{max(n, 1000) / 1000:.0f} KB"


@contextmanager
def _permission():
    try:
        yield
    except PermissionError as exc:
        raise ComputerError("Windows didn't allow it. The file may be open in an app, or need an administrator.") from exc


class Computer:
    def __init__(self, folders: dict[str, Path] | None = None, more: list[Path] | None = None,
                 project: Path = ROOT, drives: list[Path] | None = None):
        """|drives|: which ones may be used besides the owner's folders. None means all that are there."""
        self._drives = drives
        self.home = Path.home().resolve()
        self._names: list[tuple[str, str, str]] = []  # folder, its names, the same made simple for searching
        self._names_at = 0.0
        self._big: list[tuple[int, str]] = []  # size and path of the big files, from the same look through the drives
        self._naming = threading.Lock()
        found = folders if folders is not None else known_folders()
        self.folders = {name: p.resolve() for name, p in found.items() if p.is_dir()}
        for extra in more or []:
            if extra.is_dir() and not any(extra.resolve().is_relative_to(p) for p in self.folders.values()):
                self.folders.setdefault(extra.name, extra.resolve())
        self.project = project.resolve()
        self._apps: list[App] = []
        self.seen_box = (0, 0, 1920, 1080)  # the part of the desktop in the last picture
        self.changes: deque[Change] = deque(maxlen=200)
        self.order: object = None  # the owner's order that 9S is working on

    # ---------- apps and websites ----------

    def load_apps(self) -> list[App]:
        """Everything in the Start menu. Takes about two seconds, so it is remembered."""
        done = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command",
             "[Console]::OutputEncoding=[Text.Encoding]::UTF8; "
             "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"],
            capture_output=True, timeout=30, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        items = json.loads(done.stdout.decode("utf-8", "replace") or "[]")
        items = items if isinstance(items, list) else [items]
        self._apps = [App(i["Name"], i["AppID"]) for i in items
                      # Not links to websites or manuals, and never something that removes a program.
                      if not re.match(r"https?:", i["AppID"], re.I)
                      and not re.search(r"\.(?:url|chm|txt|html?|pdf|rtf)$", i["AppID"], re.I)
                      and not re.search(r"\b(?:uninstall|remove)\b|إزالة", i["Name"], re.I)]
        return self._apps

    @property
    def known_apps(self) -> list[App]:
        """Those found so far. Asking Windows takes a while."""
        return self._apps

    @property
    def apps(self) -> list[App]:
        return self._apps or self.load_apps()

    def find_app(self, name: str) -> App:
        found = match_apps(name, self._apps) or match_apps(name, self.load_apps())
        if len(found) == 1:
            return found[0]
        if found:
            raise ComputerError("several apps match: " + ", ".join(a.name for a in found[:8]) + ". Ask which one.")
        near = difflib.get_close_matches(name.lower(), [a.name.lower() for a in self._apps], 5, 0.4)
        raise ComputerError(f"no app called '{name}' in the Start menu."
                            + (f" Similar names: {', '.join(near)}." if near else ""))

    def open_app(self, name: str) -> str:
        app = self.find_app(name)
        self._start("shell:AppsFolder\\" + app.id)
        return f"Opened {app.name}."

    def open_link(self, url: str) -> str:
        if not re.match(r"https?://", url, re.I):  # any other kind could start a program
            raise ComputerError("only http(s) links can be opened.")
        self._start(url)
        return f"Opened {url} in the browser."

    def _start(self, target: str) -> None:
        try:
            os.startfile(target)
        except OSError as exc:
            raise ComputerError(f"Windows couldn't open it ({exc.strerror or exc}).") from exc

    # ---------- sound ----------

    def volume(self, level: int | None = None, change: int | None = None, mute: bool | None = None) -> str:
        with _Speaker() as speaker:
            if level is not None or change is not None:
                target = int(level) if level is not None else speaker.level + int(change)
                speaker.level = max(0, min(target, 100))
                if mute is None and speaker.level > 0:
                    speaker.muted = False  # whoever changes the volume wants to hear something
            if mute is not None:
                speaker.muted = bool(mute)
            return f"Volume is {speaker.level}%{', muted' if speaker.muted else ''}."

    def media(self, action: str) -> str:
        if action not in MEDIA_KEYS:
            raise ComputerError(f"the action must be one of: {', '.join(MEDIA_KEYS)}.")
        self._press(MEDIA_KEYS[action])
        return (f"Pressed the {action.replace('_', '/')} key. There is no way to know if anything was playing, "
                "so don't say more than that.")

    def _press(self, key: int) -> None:
        ctypes.windll.user32.keybd_event(key, 0, 1, 0)
        ctypes.windll.user32.keybd_event(key, 0, 1 | 2, 0)

    # ---------- screen and power ----------

    def screenshot(self) -> str:
        from PIL import ImageGrab

        folder = self.folders.get("Pictures")
        if not folder:
            raise ComputerError("there is no Pictures folder to save it in.")
        try:
            picture = ImageGrab.grab(all_screens=True)
        except OSError as exc:
            raise ComputerError("the screen can't be captured, probably because it is locked.") from exc
        folder = folder / "Screenshots"
        folder.mkdir(exist_ok=True)
        path = folder / f"9S {datetime.now():%Y-%m-%d %H-%M-%S}.png"
        picture.save(path)
        return f"Saved the screenshot as {self.short(path)}. It stays on this computer and you can't see it."

    def look(self) -> str:
        """The screen the owner is using, as a data link for an AI that can see. Nothing is saved."""
        try:
            picture = self._grab().convert("RGB")
        except OSError as exc:
            raise ComputerError("the screen can't be seen, probably because it is locked.") from exc
        picture.thumbnail((1920, 1920))
        out = io.BytesIO()
        picture.save(out, "JPEG", quality=85)
        return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()

    def _grab(self):
        from PIL import ImageGrab

        user32 = ctypes.WinDLL("user32")
        for name in ("SetThreadDpiAwarenessContext", "GetForegroundWindow", "MonitorFromWindow"):
            getattr(user32, name).restype = ctypes.c_void_p
        user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, wintypes.DWORD]
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        user32.SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        before = user32.SetThreadDpiAwarenessContext(-4)  # real pixels, also when Windows enlarges things
        try:
            everything = ImageGrab.grab(all_screens=True)
            info = (wintypes.DWORD * 10)(40)  # size, the screen's edges, the work area, flags
            if not user32.GetMonitorInfoW(user32.MonitorFromWindow(user32.GetForegroundWindow(), 1), info):
                return everything
            left, top, right, bottom = self.seen_box = tuple(ctypes.c_long(v).value for v in info[1:5])
            x, y = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
            return everything.crop((left - x, top - y, right - x, bottom - y))
        finally:
            if before:
                user32.SetThreadDpiAwarenessContext(before)

    def power(self, action: str) -> str:
        if action == "lock":
            ctypes.windll.user32.LockWorkStation()
            return "Locked."
        # Without /f, and with /t 0 (a longer time would add /f), apps can still ask to save unsaved work.
        commands = {"shutdown": ["shutdown", "/s", "/t", "0"], "restart": ["shutdown", "/r", "/t", "0"], "sleep": None}
        if action not in commands:
            raise ComputerError("the action must be lock, sleep, restart or shutdown.")
        self._later(commands[action])
        return f"The computer will {action.replace('shutdown', 'shut down')} in {POWER_DELAY:.0f} seconds."

    def _later(self, command: list[str] | None) -> None:
        def go() -> None:
            if command:
                subprocess.run(command, creationflags=subprocess.CREATE_NO_WINDOW)
            else:
                ctypes.windll.powrprof.SetSuspendState(False, False, False)
        timer = threading.Timer(POWER_DELAY, go)
        timer.daemon = True
        timer.start()

    # ---------- files ----------

    @property
    def drives(self) -> list[Path]:
        """Asked every time, because a USB stick can come and go."""
        return local_drives() if self._drives is None else [Path(d) for d in self._drives]

    def short(self, path: Path) -> str:
        """Downloads\\notes.pdf instead of the whole path, which has the owner's name in it."""
        for name, folder in self.folders.items():
            if path == folder or path.is_relative_to(folder):
                return str(Path(name) / path.relative_to(folder))
        if path.is_relative_to(self.home):
            return str(Path("Home") / path.relative_to(self.home))
        return str(path) if any(path.is_relative_to(d) for d in self.drives) else path.name

    def resolve(self, path: str, exists: bool = True, change: bool = True) -> Path:
        """Turn what the AI wrote into a real path, and refuse what is off limits: more, if it is to |change|."""
        text = str(path or "").strip().strip('"')
        if re.match(r"[\\/]{2}", text):  # even looking there would sign in to another computer
            raise ComputerError("only files on this computer can be used.")
        first, *rest = [p for p in re.split(r"[\\/]+", text) if p] or [""]
        base = next((p for name, p in self.folders.items() if name.lower() == first.lower()), None)
        drives = self.drives
        if not base and drives and first.lower() == "home":
            base = self.home
        if not base and re.fullmatch(r"[A-Za-z]:", first):
            base = Path(first + "\\")
        if not base:
            raise ComputerError(f"'{text}' isn't a whole path. Use find_files to get it.")
        full = base.joinpath(*rest).resolve()  # also follows links and ".."
        drive = next((d for d in drives if full.is_relative_to(d)), None)
        if drive:
            if any(":" in part for part in full.relative_to(drive).parts):
                raise ComputerError("that isn't a normal file name.")
            if change:
                self._check_change(full, drive)
            if exists and not full.exists():
                raise ComputerError(f"'{self.short(full)}' doesn't exist. Use find_files to get the path.")
            return full
        home = next((p for p in self.folders.values() if full == p or full.is_relative_to(p)), None)
        if not home:
            raise ComputerError(f"only files inside {', '.join(self.folders)} can be used. "
                                "Use find_files to get the path.")
        inside = full.relative_to(home).parts
        if any(part.startswith(".") or ":" in part or part.lower() in SKIP_FOLDERS for part in inside):
            raise ComputerError("hidden files are off limits.")
        if self._is_project(full):
            raise ComputerError("that is part of 9S itself, so it is off limits.")
        if exists and not full.exists():
            raise ComputerError(f"'{self.short(full)}' doesn't exist. Use find_files to get the path.")
        return full

    def _check_change(self, full: Path, drive: Path) -> None:
        if self._is_project(full):
            raise ComputerError("that is part of 9S itself, so it can be opened but not changed.")
        top = next(iter(full.relative_to(drive).parts), "").lower()
        try:
            marks = full.stat().st_file_attributes
        except OSError:
            marks = 0
        if top in SYSTEM or full != drive and marks & 0x4:
            raise ComputerError("Windows or an installed program needs that, so it can be opened but not changed.")
        if any(full == place or full.is_relative_to(place) for place in self._programs()):
            raise ComputerError("an installed program or 9S itself needs that, so it can be opened but not changed.")
        if STARTUP in str(full).lower():
            raise ComputerError("Windows starts everything in that folder by itself, so the owner has to do that.")

    def _programs(self) -> tuple[Path, ...]:
        """Programs that were installed for this user only, and the settings of 9S's own app."""
        return self.home / "AppData" / "Local" / "Programs", self.home / "AppData" / "Roaming" / "9S"

    def _is_project(self, path: Path) -> bool:
        return (path == self.project or path.is_relative_to(self.project)) and \
            not path.is_relative_to(self.project / "documents")

    def _biggest(self, folder: str, kind: str) -> str:
        """What takes up the space: the biggest files, in one folder or anywhere."""
        places, note = self._places(folder) if folder else ([], "")
        if folder and not places:
            raise ComputerError(note.strip("\n() ") or f"there is no folder called “{folder}”.")
        endings = KINDS.get(kind)
        sizes = {Path(p): size for size, p in self._big if not places or any(Path(p).is_relative_to(t) for t in places)}
        whole_drive = any(t in self.drives for t in places)
        if not self._names and (whole_drive or not places):
            self.learn_names()
            note += "\n(Not everything was looked through yet. Try again in half a minute.)" if self.drives else ""
        end = time.monotonic() + SEARCH_SECONDS
        for top in [] if whole_drive else places or ([] if sizes else self.folders.values()):
            for here, inside, files in self._walk(top, max(0.1, end - time.monotonic())):
                inside[:] = [d for d in inside if not self._is_project(Path(here, d))]
                for name in files:
                    with suppress(OSError):
                        sizes[Path(here, name)] = os.path.getsize(os.path.join(here, name))
        best = []
        for path, _ in sorted(sizes.items(), key=lambda x: -x[1]):
            if len(best) == 15:
                break
            if not endings or path.suffix.lower() in endings:
                with suppress(OSError):  # it may be gone since
                    best.append((path.stat().st_size, path))
        if not best:
            return "Nothing found there." + note
        return "Biggest first:\n" + "\n".join(f"{self.short(p)}  ({_size(size)})" for size, p in sorted(best, reverse=True)) + note

    def find_files(self, query: str = "", folder: str = "", kind: str = "", biggest: bool = False) -> str:
        if biggest and not _words(query):
            return self._biggest(folder, kind)
        wanted = [re.sub(r"^ال(?=\w{3})", "", w) for w in _words(query)]  # it is looked for inside the words of a name
        endings = KINDS.get(kind)
        end = time.monotonic() + SEARCH_SECONDS
        found: dict[Path, tuple[int, float, bool]] = {}
        places, note = self._places(folder) if folder else ([], "")
        folder = folder if places else ""
        if note and not wanted and not places:
            raise ComputerError(note)
        waiting = deque(places or self.folders.values())
        # The newest files are the ones in the owner's folders. By name, look everywhere.
        everywhere = bool(wanted and not folder and self.drives)
        if everywhere and self._names:
            age = time.monotonic() - self._names_at
            found.update(self._search_names(wanted, endings))
            if age > NAMES_SECONDS or not found and age > 60:
                self.learn_names()
                note += f"\n(The other folders were last looked through {age / 60:.0f} minutes ago. A new look has started: "\
                       "if it isn't here, try again in a minute.)"
        elif everywhere:
            self.learn_names()
            waiting.extend([self.home, *self.drives])
        seen: set[Path] = set()
        while waiting and time.monotonic() < end:
            here = waiting.popleft()
            if here in seen:
                continue
            seen.add(here)
            top = not folder and here in self.drives
            try:
                entries = list(os.scandir(here))
            except OSError:
                continue
            for entry in entries:
                try:
                    info = entry.stat(follow_symlinks=False)
                    is_folder = entry.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                path = Path(entry.path)
                if (entry.name.startswith((".", "~$")) or getattr(info, "st_file_attributes", 0) & HIDDEN
                        or entry.is_symlink() or entry.name.lower() in SKIP_FOLDERS
                        or top and entry.name.lower() in SYSTEM
                        or self._is_project(path) and not (folder and self._is_project(here))):
                    continue
                if is_folder:
                    waiting.append(path)  # nearest folders first, in case time runs out
                if endings and (is_folder or path.suffix.lower() not in endings):
                    continue
                if not wanted and is_folder and not folder:
                    continue
                words = _words(entry.name)
                score = sum(any(w == x or (len(w) > 2 and w in x) for x in words) for w in wanted)
                if score or not wanted:
                    found[path] = (score, info.st_mtime, is_folder)
        most = max((s for s, _, _ in found.values()), default=0)
        best = sorted(((p, v) for p, v in found.items() if v[0] == most), key=lambda x: -x[1][1])
        if places and wanted and most < len(wanted):  # the folder was only a guess, or it is somewhere else
            elsewhere = self.find_files(query, "", kind)
            if not elsewhere.startswith("Nothing") and (not best or not elsewhere.startswith("Only part")):
                return f"Not in that folder, but elsewhere:\n{elsewhere}"
        if not best:
            return ("Nothing found by that name. Try other words, or the name in the other language (Arabic/English)."
                    + (note or ("\n(Not everything was looked through yet. Try again in a minute.)" if waiting else "")))
        lines = [f"{self.short(p)}{chr(92) if is_folder else ''}  ({datetime.fromtimestamp(changed):%Y-%m-%d %H:%M})"
                 for p, (_, changed, is_folder) in best[:15]]
        note += f"\n(and {len(best) - 15} more)" if len(best) > 15 else ""
        note += "\n(Stopped early: there are too many files. Give a folder to be sure.)" if waiting else ""
        partly = "Only part of the name matches:\n" if most < len(wanted) else ""
        return f"{partly}Newest first:\n" + "\n".join(lines) + note

    def _places(self, folder: str) -> tuple[list[Path], str]:
        """The folder meant by a path, or only by a name ("Lectures"). There can be several."""
        try:
            full = self.resolve(folder, change=False)
            return ([full], "") if full.is_dir() else ([full.parent], "")
        except ComputerError as exc:
            if re.match(r"\s*[\\/]{2}", str(folder)):  # another computer
                raise
            problem = str(exc)
        name = next((p for p in reversed(re.split(r"[\\/]+", str(folder))) if p.strip()), "")
        wanted, hits = _words(name), []
        if not wanted:
            raise ComputerError(problem)
        known = [Path(where) for where, _, _ in self._names] or [
            Path(here, d) for top in self.folders.values() for here, inside, _ in self._walk(top) for d in inside]
        for path in known:
            words = _words(path.name)
            if all(w in words for w in wanted) and not self._is_project(path):
                hits.append((len(words), len(path.parts), str(path), path))
        hits.sort()
        if not hits:
            return [], f"\n(There is no folder called “{name}”, so everywhere was looked through.)"
        best = [path for size, _, _, path in hits if size == hits[0][0]][:5]
        return best, ""

    @staticmethod
    def _walk(top: Path, seconds: float = 2.0):
        end = time.monotonic() + seconds
        for here, inside, files in os.walk(top):
            inside[:] = [d for d in inside if not d.startswith(".") and d.lower() not in SKIP_FOLDERS]
            yield here, inside, files
            if time.monotonic() > end:
                return

    def learn_names(self) -> None:
        """Look through all drives in the background, because that takes too long while somebody waits."""
        if self.drives and self._naming.acquire(blocking=False):
            threading.Thread(target=self._learn_names, daemon=True).start()

    def _learn_names(self) -> None:
        try:
            names: list[tuple[str, str, str]] = []
            big: list[tuple[int, str]] = []
            drives = self.drives
            waiting = deque(str(d) for d in drives)
            tops = set(waiting)
            while waiting:
                here = waiting.popleft()
                inside = []
                try:
                    with os.scandir(here) as entries:
                        for entry in entries:
                            low = entry.name.lower()
                            if (low.startswith((".", "~$")) or low in SKIP_FOLDERS or here in tops and low in SYSTEM
                                    or (info := entry.stat(follow_symlinks=False)).st_file_attributes & (HIDDEN | 0x400)
                                    and not self._in_cloud(entry)):
                                continue
                            if info.st_size >= BIG and not info.st_file_attributes & 0x1400:  # not those that are only in the cloud
                                big.append((info.st_size, entry.path))
                            if entry.is_dir(follow_symlinks=False):
                                if self._is_project(Path(entry.path)):
                                    continue
                                waiting.append(entry.path)
                            inside.append(entry.name)
                except OSError:
                    continue
                if inside:
                    text = "\n".join(inside)
                    names.append((here, text, _simple(text)))
                if len(names) % 200 == 0:
                    time.sleep(0.002)  # let the rest of 9S work
            self._names, self._names_at, self._big = names, time.monotonic(), sorted(big, reverse=True)
        finally:
            self._naming.release()

    @staticmethod
    def _in_cloud(entry: os.DirEntry) -> bool:
        """OneDrive marks its files like links (0x400), but they are real."""
        info = entry.stat(follow_symlinks=False)
        return not info.st_file_attributes & HIDDEN and info.st_reparse_tag & 0xFFFF0FFF == 0x9000001A

    def _search_names(self, wanted: list[str], endings: set[str] | None) -> dict[Path, tuple[int, float, bool]]:
        hits: dict[int, list[Path]] = {}
        for folder, text, simple in self._names:
            if not any(w in simple for w in wanted):
                continue
            for name in text.split("\n"):
                if endings and os.path.splitext(name)[1].lower() not in endings:
                    continue
                words = _words(name)
                if score := sum(any(w == x or (len(w) > 2 and w in x) for x in words) for w in wanted):
                    hits.setdefault(score, []).append(Path(folder, name))
        found = {}
        for path in hits.get(max(hits, default=0), [])[:2000]:
            try:
                info = path.stat()
            except OSError:  # it is gone since
                continue
            is_folder = path.is_dir()
            if not (endings and is_folder):
                found[path] = (max(hits), info.st_mtime, is_folder)
        return found

    def one_folder(self, path: str) -> Path:
        """The one folder meant by a path or by a name."""
        try:
            full = self.resolve(path, change=False)
        except ComputerError:
            places, _ = self._places(path)
            if len(places) != 1:
                raise ComputerError("several folders have that name: " + ", ".join(map(self.short, places)) + ". Ask which one."
                                    if places else f"there is no folder called “{path}”.") from None
            full = places[0]
        if not full.is_dir():
            raise ComputerError(f"{self.short(full)} is not a folder.")
        return full

    def study_folder(self, path: str) -> Path:
        """A folder whose files 9S may read and keep an index of: one of the owner's own, and not half of the computer."""
        full = self.one_folder(path)
        parts = [p.lower() for p in full.parts[1:]]
        if not parts or full == self.home or full in self.home.parents:
            raise ComputerError("that is too much to read. Choose the folder with the lectures or notes in it.")
        if parts[0] in SYSTEM or full.is_relative_to(self.home / "AppData") or any(p.startswith(".") for p in parts) or self._is_project(full):
            raise ComputerError("programs keep their own files there. Choose a folder with the owner's documents.")
        return full

    def list_folder(self, path: str = "") -> str:
        """What is directly in a folder, or which drives there are."""
        if not str(path or "").strip():
            lines = [f"{d}  {shutil.disk_usage(d).free / 1e9:.0f} GB free of {shutil.disk_usage(d).total / 1e9:.0f} GB"
                     for d in self.drives]
            return "\n".join([*lines, "The owner's folders: " + ", ".join(self.folders)])
        full = self.one_folder(path)
        entries = []
        try:
            for entry in os.scandir(full):
                try:
                    info = entry.stat(follow_symlinks=False)
                    entries.append((not entry.is_dir(), entry.name.lower(), entry.name, info))
                except OSError:
                    continue
        except PermissionError as exc:
            raise ComputerError("Windows only lets an administrator look in there.") from exc
        entries.sort(key=lambda e: e[:2])
        lines = []
        for is_file, _, name, info in entries[:100]:
            hidden = ", hidden" if info.st_file_attributes & HIDDEN else ""
            size = f"{info.st_size / 1e6:.1f} MB, " if is_file else ""
            lines.append(f"{name}{'' if is_file else chr(92)}  ({size}{datetime.fromtimestamp(info.st_mtime):%Y-%m-%d}{hidden})")
        folders = sum(not e[0] for e in entries)
        more = f"\n(and {len(entries) - 100} more: use find_files)" if len(entries) > 100 else ""
        return f"{self.short(full)}: {folders} folders, {len(entries) - folders} files\n" + "\n".join(lines) + more

    def _meant(self, path: str) -> Path:
        """The file at this path, or the only one with that name: the owner says a name, not a path."""
        try:
            return self.resolve(path, change=False)
        except ComputerError:
            name = re.split(r"[\\/]+", str(path).strip().strip('"'))[-1]
            stem = name[:-len(end)] if (end := Path(name).suffix) and re.fullmatch(r"\.\w{2,5}", end) else name
            if re.match(r"\s*[\\/]{2}", str(path)) or not _words(stem):
                raise
            parent = str(path).strip().strip('"')[:-len(name)].rstrip("\\/")
            inside = ""
            with suppress(ComputerError):
                inside = parent if parent and self.resolve(parent, change=False).is_dir() else ""
            lines = self.find_files(stem, inside).removeprefix("Not in that folder, but elsewhere:\n").split("\n")
            hits = [m[1] for line in lines[1:] if (m := re.fullmatch(r"(.+?)\\?  \(\d{4}-\d\d-\d\d \d\d:\d\d\)", line))]
            if lines[0] != "Newest first:" or not hits:
                raise
            exact = [h for h in hits if _words(Path(h).name) in (_words(name), _words(stem)) or _words(Path(h).stem) == _words(stem)]
            best = exact if len(exact) == 1 else hits
            if len(best) > 1:
                raise ComputerError(f"several files have that name, newest first: {', '.join(best[:6])}. Give the whole path of the one they "
                                    "mean, or ask.") from None
            return self.resolve(best[0], change=False)

    def read_file(self, path: str, part: int = 1) -> str:
        full = self._meant(path)
        root = next((d for d in [*self.drives, *self.folders.values()] if full.is_relative_to(d)), full.parent)
        inside = full.relative_to(root).parts
        if self._is_project(full) or any(p.startswith(".") or p.lower() == "appdata" for p in inside):
            raise ComputerError("programs keep keys and passwords there, so it can be opened but not read by you.")
        if not full.is_file() or full.suffix.lower() not in READABLE:
            raise ComputerError(f"only the text of these can be read: {' '.join(sorted(READABLE))}. "
                                "Others can be opened with open_file.")
        if full.stat().st_size > READ_BYTES:
            raise ComputerError("it is too big to read.")
        sections = read_file(full)
        text = "\n\n".join(f"[{where}]\n{words}" if where else words for where, words in sections)
        if not text:
            return f"{self.short(full)} has no text in it. It may be a scan."
        total = -(-len(text) // READ_CHARS)
        part = max(1, min(int(part or 1), total))
        return f"{self.short(full)} (part {part} of {total})\n\n{text[(part - 1) * READ_CHARS: part * READ_CHARS]}"

    def open_file(self, path: str) -> str:
        full = self._meant(path)
        if full.is_dir() or full.suffix.lower() in SAFE_TO_OPEN:
            self._start(str(full))
            return f"Opened {self.short(full)}."
        self._show(full)
        return (f"{full.suffix or 'This kind of'} files can run something, so {self.short(full)} was NOT opened, "
                "only shown in its folder. The owner can open it there.")

    def _show(self, path: Path) -> None:
        # A Windows file name can't contain a quote, so this can't be broken out of.
        subprocess.Popen(f'explorer /select,"{path}"')

    def create_folder(self, path: str) -> str:
        full = self.resolve(path, exists=False)
        self._check_name(full.name)
        if full.exists():
            raise ComputerError(f"{self.short(full)} already exists.")
        with _permission():
            full.mkdir(parents=True)
        self._changed("created", full)
        return f"Created {self.short(full)}."

    def plan_move(self, path: str, to_folder: str = "", new_name: str = "") -> tuple[Path, Path]:
        """Where a file is and where it would go. Used for the question and for the move itself."""
        source = self._movable(path)
        folder = self.resolve(to_folder) if to_folder else source.parent
        if not folder.is_dir():
            raise ComputerError(f"{self.short(folder)} is not a folder.")
        name = str(new_name or "").strip() or source.name
        self._check_name(name)
        if source.is_file() and Path(name).suffix.lower() != source.suffix.lower():
            name += source.suffix  # renaming can't turn a document into a program
        target = self.resolve(str(folder / name), exists=False)
        if target == source:
            raise ComputerError("it is already there with that name.")
        if target.exists():
            raise ComputerError(f"{self.short(target)} already exists, and nothing is ever overwritten. "
                                "Suggest another name.")
        if target.is_relative_to(source):
            raise ComputerError("a folder can't be moved into itself.")
        return source, target

    def move_file(self, path: str, to_folder: str = "", new_name: str = "") -> str:
        source, target = self.plan_move(path, to_folder, new_name)
        with _permission():
            if source.drive == target.drive:
                os.rename(source, target)  # all or nothing
            else:
                files = [source] if source.is_file() else [p for p in source.rglob("*") if p.is_file()]
                if sum(p.stat().st_size for p in files) > shutil.disk_usage(target.parent).free - 500_000_000:
                    raise ComputerError(f"there isn't enough room on {target.drive}")
                shutil.move(source, target)
        self._changed("moved", source, target)
        return f"Moved to {self.short(target)}."

    def plan_delete(self, path: str) -> Path:
        return self._movable(path)

    def delete_file(self, path: str) -> str:
        full = self.plan_delete(path)
        self._recycle(full)
        if full.exists():
            raise ComputerError(f"{self.short(full)} was not deleted. It may be open in another app.")
        self._changed("deleted", full)
        return f"Moved {self.short(full)} to the Recycle Bin."

    # ---------- taking it back ----------

    def _changed(self, kind: str, old: Path, new: Path | None = None) -> None:
        self.changes.append(Change(kind, old, new, self.order))
        self._note_name(new or old)

    def _note_name(self, path: Path) -> None:
        """So that it is found by its new name before all drives are looked through again."""
        if self._names and path.exists():
            self._names.append((str(path.parent), path.name, _simple(path.name)))

    def undo(self, name: str = "") -> list[tuple[str, str]]:
        """Takes back everything from the last order that changed files, or only the last change to a file with
        this name. A file with that name can also come back from the Recycle Bin if 9S didn't delete it.
        Returns what became of each: "back", "restored" or "removed", and its path."""
        wanted = _words(re.split(r"[\\/]+", str(name or ""))[-1])
        fits = [c for c in self.changes if all(w in _words(c.old.name) + _words(c.new.name if c.new else "") for w in wanted)]
        if not fits:
            old = max(((when, where) for when, where, _, _ in self._bin() if all(w in _words(where.name) for w in wanted)), default=None) \
                if wanted else None
            if not old:
                raise ComputerError(f"there is nothing called “{name}” to bring back." if wanted else
                                    "nothing was moved, renamed or deleted by you since you started. Ask for the name of the file.")
            return [self._restore(old[1])]
        last = fits[-1]
        out: list[tuple[str, str]] = []
        for change in [last] if wanted else [c for c in reversed(fits) if c.order is last.order]:
            try:
                out.append(self._take_back(change))
            except ComputerError as exc:
                if not out:
                    raise
                raise ComputerError(f"only a part could be taken back ({', '.join(path for _, path in out)}), because {exc}") from exc
            self.changes.remove(change)
        return out

    def _take_back(self, change: Change) -> tuple[str, str]:
        if change.kind == "deleted":
            return self._restore(change.old)
        here = self.resolve(str(change.new or change.old), exists=False)
        if not here.exists():
            raise ComputerError(f"{self.short(here)} isn't there any more.")
        if change.kind == "created":
            try:
                here.rmdir()
            except OSError as exc:
                raise ComputerError(f"there is something in {self.short(here)} by now, so it stays.") from exc
            return "removed", self.short(here)
        self._free(change.old)
        with _permission():
            change.old.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(here, change.old)
        self._note_name(change.old)
        return "back", self.short(change.old)

    def _free(self, path: Path) -> None:
        self.resolve(str(path), exists=False)  # the same places are off limits as for any change
        if path.exists():
            raise ComputerError(f"there is another {self.short(path)} by now.")

    def _restore(self, old: Path) -> tuple[str, str]:
        found = max((entry for entry in self._bin() if entry[1] == old), default=None)
        if not found:
            raise ComputerError(f"{self.short(old)} isn't in the Recycle Bin any more.")
        self._free(old)
        with _permission():
            old.parent.mkdir(parents=True, exist_ok=True)
            os.rename(found[2], old)
        with suppress(OSError):
            found[3].unlink()
        self._note_name(old)
        return "restored", self.short(old)

    def _bin(self):
        """What is in the owner's Recycle Bin: when it was deleted, where it was, where it is now, and Windows' note about it."""
        for drive in self.drives or {Path(p.anchor) for p in self.folders.values()}:
            for note in (drive / "$Recycle.Bin").glob("S-1-5-*/$I*"):
                try:
                    data = note.read_bytes()
                except OSError:
                    continue
                old = data[28 if data[:1] == b"\x02" else 24:].decode("utf-16-le", "replace").split("\0")[0]
                kept = note.with_name("$R" + note.name[2:])
                if old and kept.exists():
                    yield int.from_bytes(data[16:24], "little"), Path(old), kept, note

    def _movable(self, path: str) -> Path:
        full = self.resolve(path)
        if full.parent == full or any(p.is_relative_to(full) for p in [*self.folders.values(), self.home]):
            raise ComputerError("that is one of the main folders, so it stays where it is.")
        if self.project.is_relative_to(full):
            raise ComputerError("9S itself is inside that folder, so it stays where it is.")
        if any(place.is_relative_to(full) for place in self._programs()):
            raise ComputerError("installed programs are inside that folder, so it stays where it is.")
        return full

    @staticmethod
    def _check_name(name: str) -> None:
        if (not name or re.search(r'[<>:"/\\|?*\x00-\x1f]', name) or name != name.strip(" .")
                or re.match(r"(?:con|prn|aux|nul|com\d|lpt\d)(?:\.|$)", name, re.I)):
            raise ComputerError(f"'{name}' can't be used as a name.")

    def _recycle(self, path: Path) -> None:
        class Operation(ctypes.Structure):
            _fields_ = [("window", wintypes.HWND), ("what", wintypes.UINT), ("source", wintypes.LPCWSTR),
                        ("target", wintypes.LPCWSTR), ("flags", ctypes.c_ushort), ("stopped", wintypes.BOOL),
                        ("names", ctypes.c_void_p), ("title", wintypes.LPCWSTR)]
        # Delete, to the Recycle Bin, silently. 0x4000: Windows itself asks if something can't go to the bin.
        source = ctypes.create_unicode_buffer(str(path) + "\0")
        job = Operation(None, 3, ctypes.cast(source, wintypes.LPCWSTR), None, 0x40 | 0x10 | 0x4 | 0x400 | 0x4000)
        ctypes.windll.shell32.SHFileOperationW(ctypes.byref(job))


# ---------- talking to Windows ----------

class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    def __init__(self, text: str):
        super().__init__((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


def known_folders() -> dict[str, Path]:
    """Where Desktop, Documents and so on really are (OneDrive moves them)."""
    out = {}
    for name, guid in KNOWN_FOLDERS.items():
        text = ctypes.c_wchar_p()
        if ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(_GUID(guid)), 0, None, ctypes.byref(text)) == 0:
            out[name] = Path(text.value)
        ctypes.windll.ole32.CoTaskMemFree(text)
    return out


def local_drives() -> list[Path]:
    """C:\\, D:\\ and so on: disks and USB sticks, not network drives."""
    kernel = ctypes.windll.kernel32
    there = kernel.GetLogicalDrives()
    names = [f"{chr(65 + i)}:\\" for i in range(26) if there >> i & 1]
    return [Path(n) for n in names if kernel.GetDriveTypeW(n) in (2, 3) and os.path.isdir(n)]


class _Speaker:
    """The volume of the speakers (Windows' IAudioEndpointVolume)."""

    def __enter__(self) -> "_Speaker":
        ole = ctypes.windll.ole32
        self._open: list[ctypes.c_void_p] = []
        self._started = ole.CoInitializeEx(None, 0) >= 0
        try:
            devices, device, self._volume = (ctypes.c_void_p() for _ in range(3))
            self._check(ole.CoCreateInstance(
                ctypes.byref(_GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")), None, 23,
                ctypes.byref(_GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")), ctypes.byref(devices)))
            self._open.append(devices)
            self._call(devices, 4, (ctypes.c_int, 0), (ctypes.c_int, 1), (ctypes.c_void_p, ctypes.addressof(device)))
            self._open.append(device)
            guid = _GUID("5CDF2C82-841E-4546-9722-0CF74078229A")
            self._call(device, 3, (ctypes.c_void_p, ctypes.addressof(guid)), (wintypes.DWORD, 23),
                       (ctypes.c_void_p, None), (ctypes.c_void_p, ctypes.addressof(self._volume)))
            self._open.append(self._volume)
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *_) -> None:
        for thing in reversed(self._open):
            ctypes.WINFUNCTYPE(ctypes.c_ulong)(2, "Release")(thing)
        if self._started:
            ctypes.windll.ole32.CoUninitialize()

    @staticmethod
    def _check(result: int) -> None:
        if result < 0:
            raise ComputerError("Windows found no speakers.")

    def _call(self, thing: ctypes.c_void_p, index: int, *args: tuple) -> None:
        method = ctypes.WINFUNCTYPE(ctypes.c_long, *(kind for kind, _ in args))(index, "method")
        self._check(method(thing, *(value for _, value in args)))

    @property
    def level(self) -> int:
        value = ctypes.c_float()
        self._call(self._volume, 9, (ctypes.c_void_p, ctypes.addressof(value)))
        return round(value.value * 100)

    @level.setter
    def level(self, percent: int) -> None:
        self._call(self._volume, 7, (ctypes.c_float, percent / 100), (ctypes.c_void_p, None))

    @property
    def muted(self) -> bool:
        value = wintypes.BOOL()
        self._call(self._volume, 15, (ctypes.c_void_p, ctypes.addressof(value)))
        return bool(value.value)

    @muted.setter
    def muted(self, on: bool) -> None:
        self._call(self._volume, 14, (wintypes.BOOL, on), (ctypes.c_void_p, None))
