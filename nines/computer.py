"""Controls this Windows computer: apps, websites, volume, media, screenshots and files.

There is no way to run commands from here. Every action is one of a few fixed ones, apps come only from the
Start menu, and files only from the owner's own folders. What needs a "yes" is decided in tools.py.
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
from ctypes import wintypes
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import ROOT
from .memory import normalize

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


def _words(text: str) -> list[str]:
    text = normalize(text).lower().translate(str.maketrans("أإآىة", "ااايه"))
    return re.findall(r"[^\W_]+", re.sub(r"(?<=[a-z])(?=\d)|(?<=\d)(?=[a-z])", " ", text))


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
    if not scores:  # maybe misheard or misspelled
        for app in apps:
            close = difflib.SequenceMatcher(None, " ".join(wanted), " ".join(_words(app.name))).ratio()
            if close >= 0.8:
                scores.append((close, app))
    best = max((s for s, _ in scores), default=0)
    return [app for s, app in scores if s == best]


class Computer:
    def __init__(self, folders: dict[str, Path] | None = None, more: list[Path] | None = None,
                 project: Path = ROOT):
        found = folders if folders is not None else known_folders()
        self.folders = {name: p.resolve() for name, p in found.items() if p.is_dir()}
        for extra in more or []:
            if extra.is_dir() and not any(extra.resolve().is_relative_to(p) for p in self.folders.values()):
                self.folders.setdefault(extra.name, extra.resolve())
        self.project = project.resolve()
        self._apps: list[App] = []
        self.seen_box = (0, 0, 1920, 1080)  # the part of the desktop in the last picture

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

    def short(self, path: Path) -> str:
        """Downloads\\notes.pdf instead of the whole path, which has the owner's name in it."""
        for name, folder in self.folders.items():
            if path == folder or path.is_relative_to(folder):
                return str(Path(name) / path.relative_to(folder))
        return path.name

    def resolve(self, path: str, exists: bool = True) -> Path:
        """Turn what the AI wrote into a real path, and refuse anything outside the owner's folders."""
        text = str(path or "").strip().strip('"')
        first, *rest = [p for p in re.split(r"[\\/]+", text) if p] or [""]
        base = next((p for name, p in self.folders.items() if name.lower() == first.lower()), None)
        full = (base.joinpath(*rest) if base else Path(text)).resolve()  # also follows links and ".."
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

    def _is_project(self, path: Path) -> bool:
        return (path == self.project or path.is_relative_to(self.project)) and \
            not path.is_relative_to(self.project / "documents")

    def find_files(self, query: str = "", folder: str = "", kind: str = "") -> str:
        wanted = _words(query)
        endings = KINDS.get(kind)
        start = [self.resolve(folder)] if folder else list(self.folders.values())
        end = time.monotonic() + SEARCH_SECONDS
        found: dict[Path, tuple[int, float, bool]] = {}
        waiting = start[::-1]
        while waiting and time.monotonic() < end:
            here = waiting.pop()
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
                        or entry.is_symlink() or entry.name.lower() in SKIP_FOLDERS or self._is_project(path)):
                    continue
                if is_folder:
                    waiting.insert(0, path)  # nearest folders first, in case time runs out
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
        if not best:
            return "Nothing found by that name. Try other words, or the name in the other language (Arabic/English)."
        lines = [f"{self.short(p)}{chr(92) if is_folder else ''}  ({datetime.fromtimestamp(changed):%Y-%m-%d %H:%M})"
                 for p, (_, changed, is_folder) in best[:15]]
        note = f"\n(and {len(best) - 15} more)" if len(best) > 15 else ""
        note += "\n(Stopped early: there are too many files. Give a folder to be sure.)" if waiting else ""
        partly = "Only part of the name matches:\n" if most < len(wanted) else ""
        return f"{partly}Newest first:\n" + "\n".join(lines) + note

    def open_file(self, path: str) -> str:
        full = self.resolve(path)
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
        full.mkdir(parents=True)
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
        shutil.move(source, target)
        return f"Moved to {self.short(target)}."

    def plan_delete(self, path: str) -> Path:
        return self._movable(path)

    def delete_file(self, path: str) -> str:
        full = self.plan_delete(path)
        self._recycle(full)
        if full.exists():
            raise ComputerError(f"{self.short(full)} was not deleted. It may be open in another app.")
        return f"Moved {self.short(full)} to the Recycle Bin."

    def _movable(self, path: str) -> Path:
        full = self.resolve(path)
        if full in self.folders.values() or any(p.is_relative_to(full) for p in self.folders.values()):
            raise ComputerError("that is one of the main folders, so it stays where it is.")
        if self.project.is_relative_to(full):
            raise ComputerError("9S itself is inside that folder, so it stays where it is.")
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
