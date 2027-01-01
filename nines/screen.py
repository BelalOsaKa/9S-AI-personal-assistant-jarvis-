"""Works in other programs' windows for the owner: click, type, scroll, close.

The rules here are code, so they hold even if the AI is wrong or a page tries to trick it:
- Some programs are off limits: command windows, security settings, password managers.
- Password, card and code fields are never filled in.
- What sends, buys, deletes, installs or agrees to something needs the owner's yes: risk_...() says so to tools.py.
  Smaller things, such as OK or Replace, only if the owner didn't name the button or it could be about one of those.
- The owner stops everything with Esc or a click anywhere, or by stop().
"""

from __future__ import annotations

import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from .computer import ComputerError, _words
from .windows_ui import Item, Window, Windows

BROWSERS = {"chrome.exe", "msedge.exe", "firefox.exe", "opera.exe", "brave.exe", "vivaldi.exe", "arc.exe"}
CHATS = {"whatsapp.exe", "whatsapp.root.exe", "telegram.exe", "discord.exe", "slack.exe", "ms-teams.exe", "teams.exe",
         "outlook.exe", "olk.exe", "thunderbird.exe", "messenger.exe", "signal.exe", "hxoutlook.exe"}
# Programs that can run commands, change Windows' protection, hold passwords, or approve what an AI does.
OFF_LIMITS = {"windowsterminal.exe", "openconsole.exe", "conhost.exe", "cmd.exe", "powershell.exe", "pwsh.exe",
              "powershell_ise.exe", "mintty.exe", "wsl.exe", "ubuntu.exe", "regedit.exe", "mmc.exe", "taskmgr.exe",
              "msconfig.exe", "sechealthui.exe", "securityhealthsystray.exe", "consent.exe", "credentialuibroker.exe",
              "keepass.exe", "keepassxc.exe", "1password.exe", "bitwarden.exe", "searchhost.exe",
              "startmenuexperiencehost.exe", "claude.exe"}
_SECRET_FILE = re.compile(r"(?:^|[\s\\/•●*])\.env\b|\bid_(?:rsa|ed25519)\b|\.(?:pem|ppk|kdbx|pfx)\b", re.I)
OFF_LIMITS_CLASS = {"ConsoleWindowClass", "CASCADIA_HOSTING_WINDOW_CLASS", "PuTTY"}

_RISKY = [_words(p) for p in (
    "send|submit|post|publish|tweet|share|reply all|forward|buy|pay|payment|purchase|order|checkout|check out|subscribe|donate"
    "|transfer|withdraw|bid|book now|delete|remove|erase|discard|empty|format|reset|clear|uninstall|install|sign out|log out"
    "|logout|unfriend|unfollow|block|report|leave|accept|agree|allow|grant|authorize|approve|run|execute|overwrite|replace"
    "|don't save|dont save|yes|ok|confirm|continue|proceed|deactivate|close account|join|call|restart|shut down|turn off"
    "|ارسال|ارسل|ابعت|نشر|انشر|مشاركه|شير|شراء|اشتري|ادفع|دفع|اطلب|طلب|اشتراك|اشترك|تحويل|تبرع|حذف|احذف|مسح|امسح|ازاله"
    "|تجاهل|افراغ|تهيئه|اعاده تعيين|الغاء التثبيت|تثبيت|تسجيل الخروج|حظر|ابلاغ|مغادره|قبول|موافق|اوافق|السماح|سماح|تشغيل"
    "|استبدال|عدم الحفظ|نعم|حسنا|تاكيد|متابعه|انضمام|اتصال|اعاده التشغيل|ايقاف التشغيل").split("|")]
# Can't be undone, costs money or reaches other people, so an order alone isn't enough.
_CRITICAL = [_words(p) for p in (
    "send|submit|post|publish|tweet|reply all|forward|buy|pay|payment|purchase|order|checkout|check out|subscribe|donate|transfer"
    "|withdraw|bid|book now|delete|remove|erase|empty|format|uninstall|install|accept|agree|allow|grant|authorize|approve"
    "|deactivate|close account|call|restart|shut down|permanently"
    "|ارسال|ارسل|ابعت|نشر|انشر|شراء|اشتري|ادفع|دفع|اطلب|طلب|اشتراك|اشترك|تحويل|تبرع|حذف|احذف|مسح|امسح|ازاله|افراغ|تهيئه"
    "|الغاء التثبيت|تثبيت|قبول|موافق|اوافق|السماح|سماح|اتصال|اعاده التشغيل|ايقاف التشغيل|نهائيا").split("|")]
_HARMLESS = [_words(p) for p in ("order by|sort order|don't allow|turn off the lights|clear filter|run time|call of").split("|")]
_SECRET_FIELD = re.compile(
    r"pass ?word|pass ?code|\bpin\b|\botp\b|\bcvv\b|\bcvc\b|security code|verification code|card number|credit card"
    r"|\biban\b|account number|national id|passport|باسورد|كلمه (?:ال)?(?:سر|مرور)|الرقم السري|رقم البطاقه|رمز (?:ال)?تحقق"
    r"|الرقم القومي", re.I)
_SEARCH_FIELD = re.compile(r"search|address|find|url|filter|بحث|ابحث|عنوان|دور", re.I)
_RUNS_COMMANDS = re.compile(r"terminal|console|command (?:line|palette|prompt)|powershell", re.I)
SHORTCUTS = {"ctrl+a", "ctrl+c", "ctrl+x", "ctrl+v", "ctrl+z", "ctrl+y", "ctrl+s", "ctrl+f", "ctrl+b", "ctrl+i", "ctrl+u",
             "ctrl+n", "ctrl+t", "ctrl+w", "ctrl+home", "ctrl+end", "ctrl+tab", "alt+left", "alt+right", "shift+tab", "f5"}
SINGLE = {"enter", "tab", "esc", "space", "backspace", "delete", "up", "down", "left", "right", "pageup", "pagedown",
          "home", "end"}
PRESSED = {"button", "checkbox", "link", "list item", "menu item", "option", "tab", "tree item", "row", "dropdown"}
STARTING_SECONDS = 25
MOST_ITEMS = 170
MOST_TEXT = 3000


class Stopped(ComputerError):
    """The owner wants 9S to stop."""

    def __init__(self):
        super().__init__("the owner stopped you. Do nothing more on the screen.")


def _has(words: list[str], phrase: list[str]) -> bool:
    return any(words[i:i + len(phrase)] == phrase for i in range(len(words) - len(phrase) + 1))


def sounds_risky(name: str, phrases: list[list[str]] = _RISKY) -> bool:
    """A button with this name may send, buy, delete or agree to something."""
    words = [w.removeprefix("ال") if len(w) > 4 else w for w in _words(name)]
    plain = _words(name)
    if any(_has(plain, p) for p in _HARMLESS):
        return False
    return any(_has(words, p) or _has(plain, p) for p in phrases)


def is_critical(name: str) -> bool:
    return sounds_risky(name, _CRITICAL)


# Words people add to the name of a program, which its window doesn't show.
_EXTRA = {"the", "a", "my", "window", "windows", "app", "application", "program", "microsoft", "google", "mozilla", "adobe",
          "شباك", "نافذه", "نافذة", "برنامج", "تطبيق"}
_BROWSERS = {"chrome", "firefox", "msedge", "brave", "opera", "vivaldi"}


def find_window(windows: list[Window], wanted: list[str]) -> Window | None:
    """The window meant by these words: "Microsoft Word", "the browser". The front one, if several fit."""
    def words(window: Window) -> list[str]:
        return _words(window.title) + _words(window.program.removesuffix(".exe"))
    core = [w for w in wanted if w not in _EXTRA]
    if core and set(core) <= {"browser", "web", "internet", "متصفح", "المتصفح"}:
        return next((w for w in windows if w.program.removesuffix(".exe").lower() in _BROWSERS), None)
    for some in (wanted, core):
        if some and (found := next((w for w in windows if all(x in words(w) for x in some)), None)):
            return found
    for some in (wanted, core):  # only then parts of words, as "word" is in "password" too
        if some and (found := next((w for w in windows if "".join(some) in "".join(words(w))), None)):
            return found
    return None


class Screen:
    def __init__(self, ui: Windows | None = None, pause: float = 0.5):
        self.ui = ui or Windows()
        self.pause = pause  # for a program to react
        self.window: Window | None = None
        self.items: dict[int, Item] = {}
        self._numbers: dict[tuple, int] = {}
        self._picture: tuple[int, int, int, int] | None = None  # the part of the screen last shown to the AI
        self._stop = threading.Event()
        self._starting: tuple[list[str], float] = ([], 0)
        self.why = ""  # what stopped it: "esc", "mouse" or "" (told to)
        self._thread = ThreadPoolExecutor(1, "screen", initializer=self.ui.start)

    def do(self, fn, *args, **more):
        """Everything about windows has to happen on the same thread. Returns a Future."""
        return self._thread.submit(fn, *args, **more)

    # ---------- start and stop ----------

    def begin(self) -> None:
        """A new order from the owner."""
        self._stop.clear()
        self.why = ""
        self.window = None
        self.items, self._numbers, self._picture = {}, {}, None
        self._lines: tuple[int, list[str]] = (0, [])  # the window and what it showed the last time
        self.ui.forget_owner()

    def resume(self) -> None:
        """The owner said yes, so the same job goes on. Their mouse was needed for that."""
        self._stop.clear()
        self.ui.forget_owner()

    def stop(self) -> None:
        self._stop.set()

    def stopped(self) -> bool:
        if not self._stop.is_set() and (why := self.ui.owner_stepped_in()):
            self.why = why
            self._stop.set()
        return self._stop.is_set()

    def _check(self) -> None:
        if self.stopped():
            raise Stopped()

    def _wait(self, seconds: float) -> None:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self._check()
            time.sleep(min(0.05, seconds))

    # ---------- which window ----------

    def _target(self) -> Window:
        """The window the job is about: the front one, or the one chosen since."""
        open_ones = [w for w in self.ui.windows() if not w.small]
        kept = next((w for w in open_ones if self.window and w.handle == self.window.handle), None)
        if kept:  # a question it opened comes first
            kept = next((w for w in open_ones if w.process == kept.process), kept)
        chosen = kept or (open_ones[0] if open_ones else None)
        if not chosen:
            raise ComputerError("no program's window is open. Open an app first.")
        self.window = chosen
        return chosen

    @staticmethod
    def off_limits(window: Window) -> bool:
        return (window.program in OFF_LIMITS or bool(_SECRET_FILE.search(window.title)) or window.kind in OFF_LIMITS_CLASS or not window.program
                or (window.program == "explorer.exe" and window.kind == "#32770"))  # Windows' "Run" box

    def _allowed(self) -> Window:
        window = self._target()
        self._refuse(window)
        return window

    def _refuse(self, window: Window) -> None:
        if self.off_limits(window):
            raise ComputerError(f"“{window.title}” is off limits, because it can run commands or holds the computer's "
                                "protection. The owner has to do this themselves.")

    def expect(self, name: str) -> None:
        """This app was just started. A big one can take a while on a busy computer."""
        self._starting = (_words(name), time.monotonic() + STARTING_SECONDS)

    def use_window(self, name: str) -> str:
        """Continue in another window. Waits a little, as an app may still be starting."""
        wanted = _words(name)
        if not wanted:
            raise ComputerError("which window?")
        app, until = self._starting
        end = max(time.monotonic() + 7, until if set(app) & set(wanted) else 0)
        while True:
            self._check()
            if window := find_window(self.ui.windows(), wanted):
                self._refuse(window)
                self.window = window
                self._front()
                self._wait(self.pause)
                return self.read()
            if time.monotonic() > end:
                names = ", ".join(self._programs())
                raise ComputerError(f"no window is called “{name}”. Open now: {names or 'none'}.")
            self._wait(0.3)

    def _front(self) -> Window:
        window = self.window or self._target()
        if not self.ui.in_front(window) and not self.ui.bring_to_front(window):
            raise ComputerError(f"Windows didn't let me bring “{window.title}” to the front. It may belong to the "
                                "administrator.")
        return window

    # ---------- reading ----------

    def read(self) -> str:
        """The window in words, with a number for everything that can be used."""
        self._check()
        window = self._allowed()
        found = [i for w in (window, *self.ui.popups(window)) for i in self.ui.items(w)]
        seen: dict[tuple, int] = {}
        lines, text_left, count, last = [], MOST_TEXT, 0, ""
        for item in found:
            name = " ".join(item.name.split())[:90]
            if item.kind == "text":
                if name and name != last and text_left > 0:
                    lines.append(f"    {name}")
                    text_left -= len(name)
                continue
            if not (name or item.value or item.label or item.kind in ("field", "document")):
                continue
            count += 1
            if count > MOST_ITEMS:
                continue
            key = (item.kind, item.name, item.label)
            seen[key] = seen.get(key, 0) + 1
            number = self._numbers.setdefault((*key, seen[key]), len(self._numbers) + 1)  # stays the same
            self.items[number] = item
            last = name
            line = f"[{number}] {item.kind} “{name or '(' + item.label[:40] + ')'}”"
            if item.password:
                line += " (password, not for you)"
            elif item.value and item.value != item.name:
                line += f" = “{' '.join(item.value.split())[:150]}”"
            line += {True: " (on)", False: " (off)", None: ""}[item.on]
            line += " (typing goes here)" if item.focused else ""
            lines.append(line + ("" if item.enabled else " (can't be used now)"))
        self._lines = window.handle, lines
        others = [p for p in self._programs() if p != window.program.removesuffix(".exe")]
        out = [f"Window: “{window.title[:120]}” ({window.program})"]
        if others:
            out.append("Other open apps: " + ", ".join(others))
        out += lines
        if count > MOST_ITEMS:
            out.append(f"(and {count - MOST_ITEMS} more: scroll or search)")
        if count < 4:
            out.append("(This program tells little about itself. Use look_at_screen, and click with x and y.)")
        return "\n".join(out)

    def show_window(self) -> None:
        self._check()
        self._allowed()
        self._front()
        time.sleep(0.2)

    def _programs(self) -> list[str]:
        """Not the titles: they name the owner's files and chats, and this goes to an AI."""
        return list(dict.fromkeys(w.program.removesuffix(".exe") for w in self.ui.windows()))[:12]

    def shown(self, box: tuple[int, int, int, int]) -> None:
        self._picture = box

    # ---------- what is meant ----------

    def find(self, item: int | None = None, name: str = "", x: float | None = None, y: float | None = None) -> Item:
        """The thing on the screen, as it is right now."""
        window = self._allowed()
        if item is not None:
            known = self.items.get(int(item))
            now = self.ui.again(known) if known else None
            if known and known.name and (not now or now.name != known.name):
                # Programs often draw everything again. If only one thing has this name, it is still clear.
                same = [i for w in (window, *self.ui.popups(window)) for i in self.ui.items(w) if (i.kind, i.name) == (known.kind, known.name)]
                now = same[0] if len(same) == 1 else None
            if not known or not now or now.name != known.name:
                raise ComputerError(f"[{item}] isn't there any more. Use read_screen.")
            return now
        if name:
            wanted = _words(name)
            usable = [i for w in (window, *self.ui.popups(window)) for i in self.ui.items(w) if i.kind != "text"]
            same = [i for i in usable if wanted and _words(i.name) == wanted]
            if len(same) != 1:
                raise ComputerError(f"{len(same) or 'nothing'} on the screen is called exactly “{name}”. "
                                    "Use read_screen and the number.")
            return same[0]
        if x is None or y is None:
            raise ComputerError("say which: item, or x and y from the picture.")
        if not self._picture:
            raise ComputerError("x and y only work after look_at_screen.")
        left, top, right, bottom = self._picture
        px = round(left + (right - left) * min(max(float(x), 0), 1000) / 1000)
        py = round(top + (bottom - top) * min(max(float(y), 0), 1000) / 1000)
        there = None if self.ui.covered(window, px, py) else self.ui.at(px, py)
        # Something big, like the whole page, doesn't say what is at this point.
        small = there and there.name and (there.box[2] - there.box[0]) * (there.box[3] - there.box[1]) < \
            (right - left) * (bottom - top) / 12
        return Item(there.kind if small else "", there.name if small else "", (px, py, px, py),
                    password=bool(there and there.password), element=there.element if small else None)

    def called(self, item: Item) -> str:
        return " ".join((item.name or item.label).split())[:80]

    def risk_of_click(self, item: Item, asked: str = "") -> bool:
        """True if the owner has to say yes first. |asked|: their order."""
        if item.kind in ("field", "document", "text", "slider"):
            return False
        if self.window.program == "calculatorapp.exe" and item.name.startswith("Clear"):
            return False  # only the number on the display
        online = self.window.program in BROWSERS or self.window.program in CHATS
        if not item.name:
            return online or self._about_something_critical()
        if is_critical(item.name):
            return True
        if not sounds_risky(item.name) or _has(_words(asked), _words(item.name)):  # "press OK"
            return False
        return online or self._about_something_critical()

    def _about_something_critical(self) -> bool:
        """An OK or Yes can be the answer to "Delete this forever?"."""
        texts = [w.title for w in (self.window, *self.ui.popups(self.window))]
        found = [i for w in (self.window, *self.ui.popups(self.window)) for i in self.ui.items(w)]
        if len(found) > 60:  # a whole program has such buttons anyway, so only a question in it counts
            return any(is_critical(i.name) for i in found if i.kind == "text" and re.search(r"[?؟]", i.name))
        return any(is_critical(t) for t in texts + [i.name for i in found if i.kind in ("text", "button", "")])

    def risk_of_typing(self, text: str, asked: str, item: Item | None = None) -> bool:
        """What is typed into a web page can leave the computer at once, so it must be the owner's own words."""
        if self._allowed().program not in BROWSERS:
            return False
        said = set(_words(asked))
        new = [w for w in _words(text) if w not in said]
        at = item or self.ui.focused()
        if at and _SEARCH_FIELD.search(f"{at.name} {at.label}"):  # "ابحث عن الفيزياء" may become "physics lectures"
            return len(new) > 3 or any(re.search(r"\d", w) for w in new) or "@" in text
        return bool(new)

    def risk_of_key(self, key: str, asked: str = "") -> bool:
        window = self._allowed()
        self._front()  # or it would be about the chat the owner just typed in
        at = self.ui.focused()
        if key in ("enter", "space") and at and at.kind in PRESSED:
            return self.risk_of_click(at, asked)
        if key == "enter":
            if window.program in BROWSERS or window.program in CHATS or not at:
                return not (at and _SEARCH_FIELD.search(f"{at.name} {at.label}"))
            return window.kind == "#32770" and self._about_something_critical()  # a question: Enter would answer it
        if key == "delete":
            return not (at and at.kind in ("field", "document"))
        return False

    # ---------- doing ----------

    def click(self, item: Item, double: bool = False, right: bool = False) -> str:
        window = self._allowed()
        if item.password:
            raise ComputerError("that is a password field, so the owner has to use it.")
        if not item.enabled:
            raise ComputerError(f"“{self.called(item)}” can't be used right now.")
        if double and window.program == "explorer.exe":
            raise ComputerError("use open_file for that: it only opens files that can't run anything.")
        self._check()
        self._front()
        x, y = item.middle
        if self.ui.covered(window, x, y):
            if item.element is None or double or right or not self.ui.invoke(item):
                raise ComputerError("something is on top of it.")
        else:
            self._point_at(x, y)
            self.ui.press_mouse(right, 2 if double else 1)
        self._wait(self.pause)
        return self._after()

    def _point_at(self, x: int, y: int) -> None:
        for _ in range(3):  # the owner's hand may move it at the same time
            self.ui.move(x, y)
            self._check()
            at = self.ui.mouse()
            if abs(at[0] - x) + abs(at[1] - y) <= 3:
                return
        raise ComputerError("the owner is using the mouse, so nothing was clicked. Tell them to try again.")

    def type_text(self, text: str, item: Item | None = None, clear: bool = False) -> str:
        window = self._allowed()
        text = str(text)
        if not text:
            raise ComputerError("there is nothing to type.")
        if "[hidden" in text:
            raise ComputerError("that has a secret in it, which only the owner may type.")
        if window.program == "explorer.exe":
            raise ComputerError("typing there could run something. Use find_files, open_file or move_file.")
        self._front()
        if item:
            if item.kind not in ("field", "document", "dropdown", "spinner", ""):
                raise ComputerError(f"“{self.called(item)}” isn't something to type in.")
            self._may_fill(item)
            x, y = item.middle
            if not self.ui.covered(window, x, y):
                self._point_at(x, y)
                self.ui.press_mouse()
            elif item.element is None or not self.ui.focus(item):
                raise ComputerError("something is on top of it.")
            self._wait(0.2)
        at = self.ui.focused()  # where the letters would really go
        if not at or not self.ui.in_front(window):
            raise ComputerError("no field is ready for typing. Give the item to type in.")
        self._may_fill(at)
        if window.program in BROWSERS and re.match(r"\s*[a-z-]+:(?!//)|\s*(?!https?:)[a-z-]+://", text, re.I) \
                and _SEARCH_FIELD.search(f"{at.name} {at.label}"):
            raise ComputerError("that kind of address isn't allowed. Use open_website.")
        if clear:
            self.ui.press_keys(["ctrl", "a"])
        # Enter would send a message in most programs, but Shift+Enter only starts a new line.
        new_line = ["enter"] if window.program in ("winword.exe", "notepad.exe", "wordpad.exe") else ["shift", "enter"]
        for n, line in enumerate(text.replace("\r", "").split("\n")):
            if n:
                self.ui.press_keys(new_line)
            for start in range(0, len(line), 12):
                self._check()
                if not self.ui.in_front(window):
                    raise ComputerError("another window came to the front, so I stopped typing.")
                self.ui.type(line[start:start + 12])
                time.sleep(0.03)
        self._wait(self.pause)
        return self._after()

    @staticmethod
    def _may_fill(item: Item) -> None:
        about = " ".join(_words(f"{item.name} {item.label}")) + f" {item.name} {item.label}"
        if item.password or _SECRET_FIELD.search(about):
            raise ComputerError("that field is for a password, code or card, so the owner has to fill it in.")
        if _RUNS_COMMANDS.search(about):
            raise ComputerError("typing there could run a command, so it isn't allowed.")

    def plan_key(self, key: str, asked: str) -> str:
        """The key's proper name, if it is allowed here."""
        window = self._allowed()
        key = re.sub(r"\s+", "", str(key).lower()).replace("escape", "esc").replace("return", "enter").replace("page_", "page")
        if key not in SINGLE and key not in SHORTCUTS:
            raise ComputerError(f"“{key}” isn't one of: {', '.join(sorted(SINGLE | SHORTCUTS))}.")
        if window.program == "explorer.exe" and key in ("enter", "ctrl+v", "ctrl+x"):
            raise ComputerError("use open_file or move_file for that.")
        if key == "f5" and window.program not in BROWSERS:
            raise ComputerError("F5 can run things in this program.")
        if key == "ctrl+v" and not re.search(r"paste|clipboard|copied|copy|الصق|لزق|انسخ|كوبي", asked, re.I):
            raise ComputerError("only paste when the owner asks for it: they may have copied something private.")
        self._front()
        at = self.ui.focused()
        if key in ("enter", "ctrl+v") and at:
            self._may_fill(at)
        return key

    def press_key(self, key: str, times: int = 1) -> str:
        window = self._front()
        for _ in range(max(1, min(int(times), 30))):
            self._check()
            if not self.ui.in_front(window):
                break
            self.ui.press_keys(key.split("+"))
            time.sleep(0.04)
        self._wait(self.pause)
        return self._after()

    def scroll(self, direction: str = "down", pages: float = 1, item: Item | None = None) -> str:
        window = self._allowed()
        if direction not in ("up", "down", "left", "right"):
            raise ComputerError("the direction must be up, down, left or right.")
        self._front()
        x, y = item.middle if item else self._largest(window)
        self.ui.move(x, y)
        self._check()
        notches = max(1, round(5 * min(max(float(pages), 0.2), 20)))
        # Windows: positive is up, and to the right.
        self.ui.wheel(notches if direction in ("up", "right") else -notches, direction in ("left", "right"))
        self._wait(self.pause)
        return self._after()

    def _largest(self, window: Window) -> tuple[int, int]:
        """The middle of the biggest part of the window, which is what someone means by "scroll down"."""
        left, top, right, bottom = self.ui.box(window)
        inside = [i for i in self.ui.items(window) if i.kind == "document"]
        big = max(inside, key=lambda i: (i.box[2] - i.box[0]) * (i.box[3] - i.box[1]), default=None)
        if big:
            left, top = max(left, big.box[0]), max(top, big.box[1])
            right, bottom = min(right, big.box[2]), min(bottom, big.box[3])
        return (left + right) // 2, (top + bottom) // 2

    def plan_close(self, name: str = "") -> Window:
        if not name:
            return self._target()
        found = find_window(self.ui.windows(), _words(name))
        if not found:
            raise ComputerError(f"no open window is called “{name}”.")
        return found

    def close(self, window: Window) -> str:
        self._check()
        if not self.ui.exists(window):
            raise ComputerError("that window is already closed.")
        self.ui.close(window)
        end = time.monotonic() + 3
        while time.monotonic() < end and any(w.handle == window.handle for w in self.ui.windows()):
            self._wait(0.2)
        if any(w.handle == window.handle for w in self.ui.windows()):
            self.window = window
            return f"“{window.title}” is still open. It may be asking to save:\n" + self.read()
        if self.window and self.window.handle == window.handle:
            self.window = None
        return f"Closed “{window.title}”."

    def _after(self) -> str:
        """What it looks like now, so the AI doesn't have to ask."""
        try:
            before, now = self._lines, self.read()
            if before[0] != self._lines[0]:
                return "Done. The screen now:\n" + now
            # Quick AI models lose track without this and do the same step again.
            new = [line.strip()[:160] for line in self._lines[1] if line not in before[1]][:8]
            return "Done. " + ("What changed: " + " | ".join(new) if new else "Nothing visible changed.") + \
                "\nThe screen now:\n" + now
        except Stopped:
            raise
        except ComputerError as exc:  # it was done; what follows can't be read
            return f"Done. But {exc}"
