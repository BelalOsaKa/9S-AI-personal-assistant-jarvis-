"""Windows' own tools for reading other programs' windows and using the mouse and keyboard.

Only the plain abilities are here. What 9S may do with them is decided in screen.py.
Everything must run on one thread, which has called start().
"""

from __future__ import annotations

import ctypes
import os
import time
import uuid
from ctypes import wintypes
from dataclasses import dataclass, field

KINDS = {50000: "button", 50002: "checkbox", 50003: "dropdown", 50004: "field", 50005: "link", 50007: "list item",
         50011: "menu item", 50013: "option", 50015: "slider", 50016: "spinner", 50019: "tab", 50020: "text",
         50024: "tree item", 50029: "row", 50030: "document", 50031: "button"}
KEYS = {"enter": 0x0D, "tab": 0x09, "esc": 0x1B, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "up": 0x26,
        "down": 0x28, "left": 0x25, "right": 0x27, "pageup": 0x21, "pagedown": 0x22, "home": 0x24, "end": 0x23,
        "f5": 0x74, "ctrl": 0x11, "shift": 0x10, "alt": 0x12}
EXTENDED = {0x2E, 0x26, 0x28, 0x25, 0x27, 0x21, 0x22, 0x24, 0x23}
OWN_CLASSES = {"NinesAvatar", "NinesThought"}
DESKTOP = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}


@dataclass
class Window:
    handle: int
    title: str
    kind: str = ""     # its class
    program: str = ""  # e.g. "notepad.exe"
    process: int = 0
    small: bool = False  # minimized


@dataclass
class Item:
    kind: str
    name: str
    box: tuple[int, int, int, int] = (0, 0, 0, 0)
    value: str = ""
    label: str = ""  # its programmer's name, which says what it is when there is no other name
    enabled: bool = True
    focused: bool = False
    password: bool = False
    on: bool | None = None  # for checkboxes and switches
    element: object = field(default=None, repr=False, compare=False)

    @property
    def middle(self) -> tuple[int, int]:
        return (self.box[0] + self.box[2]) // 2, (self.box[1] + self.box[3]) // 2


class _GUID(ctypes.Structure):
    _fields_ = [("data", ctypes.c_ubyte * 16)]

    def __init__(self, text: str):
        super().__init__((ctypes.c_ubyte * 16)(*uuid.UUID(text).bytes_le))


class _Value(ctypes.Union):
    _fields_ = [("number", ctypes.c_int), ("flag", ctypes.c_short), ("text", ctypes.c_void_p),
                ("room", ctypes.c_ubyte * 16)]


class _Variant(ctypes.Structure):
    _fields_ = [("type", ctypes.c_ushort), ("reserved", ctypes.c_ushort * 3), ("value", _Value)]


class _Mouse(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG), ("data", wintypes.DWORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _Key(ctypes.Structure):
    _fields_ = [("key", wintypes.WORD), ("scan", wintypes.WORD), ("flags", wintypes.DWORD),
                ("time", wintypes.DWORD), ("extra", ctypes.c_size_t)]


class _Either(ctypes.Union):
    _fields_ = [("mouse", _Mouse), ("key", _Key)]


class _Input(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("what", _Either)]


class _Com:
    """A pointer to a Windows object. The numbers of its methods come from UIAutomationClient.h."""

    def __init__(self, pointer: int):
        self.pointer = pointer

    def __del__(self):
        if self.pointer and ctypes is not None:
            ctypes.WINFUNCTYPE(ctypes.c_ulong)(2, "Release")(ctypes.c_void_p(self.pointer))

    def call(self, index: int, *args: tuple) -> bool:
        method = ctypes.WINFUNCTYPE(ctypes.c_long, *(kind for kind, _ in args))(index, "method")
        try:
            return method(ctypes.c_void_p(self.pointer), *(value for _, value in args)) >= 0
        except OSError:
            return False

    def get(self, index: int, kind, *args: tuple):
        out = kind()
        ok = self.call(index, *args, (ctypes.c_void_p, ctypes.addressof(out)))
        if not ok:
            return None
        return out if isinstance(out, ctypes.Structure) else out.value

    def object(self, index: int, *args: tuple) -> "_Com | None":
        pointer = self.get(index, ctypes.c_void_p, *args)
        return _Com(pointer) if pointer else None

    def text(self, index: int) -> str | None:
        return _take_text(self.get(index, ctypes.c_void_p), None)

    def property(self, index: int, number: int):
        """A value that may be text, a number or a yes/no."""
        found = self.get(index, _Variant, (ctypes.c_int, number))
        if found is None:
            return None
        if found.type == 8:
            return _take_text(found.value.text, "")
        value = {3: found.value.number, 11: found.value.flag != 0}.get(found.type)
        ctypes.windll.oleaut32.VariantClear(ctypes.byref(found))
        return value


def _take_text(pointer: int | None, missing):
    if not pointer:
        return missing
    try:
        return ctypes.wstring_at(pointer)
    finally:
        ctypes.windll.oleaut32.SysFreeString(ctypes.c_void_p(pointer))


class Windows:
    def __init__(self):
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        for name in ("GetForegroundWindow", "GetAncestor", "WindowFromPoint", "GetWindow", "MonitorFromWindow",
                     "SetThreadDpiAwarenessContext"):
            getattr(self.user, name).restype = ctypes.c_void_p
        self.kernel.OpenProcess.restype = ctypes.c_void_p
        self.user.WindowFromPoint.argtypes = [wintypes.POINT]
        self.user.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
        self.automation: _Com | None = None

    def start(self) -> None:
        ctypes.windll.ole32.CoInitializeEx(None, 0)
        self.user.SetThreadDpiAwarenessContext(ctypes.c_void_p(-4))  # real pixels
        pointer = ctypes.c_void_p()
        ctypes.windll.ole32.CoCreateInstance(
            ctypes.byref(_GUID("ff48dba4-60ef-4201-aa87-54103eef594e")), None, 1,
            ctypes.byref(_GUID("30cbe57d-d9d0-452a-ab13-7ac5ac4825ee")), ctypes.byref(pointer))
        if not pointer.value:
            raise OSError("Windows' screen reading service isn't available")
        self.automation = _Com(pointer.value)

    # ---------- windows ----------

    def windows(self) -> list[Window]:
        """The programs' windows, the front one first. Not 9S's own, nor the desktop and taskbar."""
        found: list[Window] = []

        def each(handle, _):
            window = self._window(handle)
            if window and window.title and not self.user.GetWindowLongW(ctypes.c_void_p(handle), -20) & 0x80:
                found.append(window)  # 0x80: helper windows, like floating toolbars
            return True

        kind = ctypes.WINFUNCTYPE(wintypes.BOOL, ctypes.c_void_p, ctypes.c_void_p)
        self.user.EnumWindows(kind(each), None)
        return found

    def _window(self, handle: int) -> Window | None:
        at = ctypes.c_void_p(handle)
        if not self.user.IsWindowVisible(at):
            return None
        hidden = wintypes.DWORD()
        ctypes.windll.dwmapi.DwmGetWindowAttribute(at, 14, ctypes.byref(hidden), 4)  # e.g. on another desktop
        text = ctypes.create_unicode_buffer(300)
        self.user.GetClassNameW(at, text, 300)
        kind = text.value
        if hidden.value or kind in DESKTOP or kind in OWN_CLASSES:
            return None
        self.user.GetWindowTextW(at, text, 300)
        title = text.value
        process = wintypes.DWORD()
        self.user.GetWindowThreadProcessId(at, ctypes.byref(process))
        program = self._program(process.value)
        if program == "applicationframehost.exe":  # Windows' own apps live in a frame
            inside = self.user.FindWindowExW(at, None, "Windows.UI.Core.CoreWindow", None)
            if inside:
                real = wintypes.DWORD()
                self.user.GetWindowThreadProcessId(ctypes.c_void_p(inside), ctypes.byref(real))
                program = self._program(real.value)
        if program == "9s.exe":
            return None
        return Window(handle, title, kind, program, process.value, bool(self.user.IsIconic(at)))

    def _program(self, process: int) -> str:
        handle = self.kernel.OpenProcess(0x1000, False, process)
        if not handle:
            return ""
        size, text = wintypes.DWORD(600), ctypes.create_unicode_buffer(600)
        ok = self.kernel.QueryFullProcessImageNameW(ctypes.c_void_p(handle), 0, text, ctypes.byref(size))
        self.kernel.CloseHandle(ctypes.c_void_p(handle))
        return os.path.basename(text.value).lower() if ok else ""

    def popups(self, window: Window) -> list[Window]:
        """Open menus and lists, which are windows of their own above the program's window."""
        out, handle = [], window.handle
        while handle := self.user.GetWindow(ctypes.c_void_p(handle), 3):  # the one above
            above = self._window(handle)
            if above and above.process == window.process and not above.small:
                out.append(above)
        return out

    def box(self, window: Window) -> tuple[int, int, int, int]:
        edges = wintypes.RECT()
        self.user.GetWindowRect(ctypes.c_void_p(window.handle), ctypes.byref(edges))
        return edges.left, edges.top, edges.right, edges.bottom

    def exists(self, window: Window) -> bool:
        return bool(self.user.IsWindow(ctypes.c_void_p(window.handle)))

    def in_front(self, window: Window) -> bool:
        front = self.user.GetForegroundWindow()
        if front == window.handle:
            return True
        found = self._window(front) if front else None
        return bool(found and found.process == window.process)

    def bring_to_front(self, window: Window) -> bool:
        at = ctypes.c_void_p(window.handle)
        if self.user.IsIconic(at):
            self.user.ShowWindow(at, 9)
        if self.user.GetForegroundWindow() == window.handle:
            return True
        self._send([_Input(0, _Either(mouse=_Mouse(0, 0, 0, 1, 0, 0)))])  # Windows lets whoever gave input do this
        self.user.SetForegroundWindow(at)
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            if self.in_front(window):
                return True
            time.sleep(0.05)
        return False

    def close(self, window: Window) -> None:
        self.user.PostMessageW(ctypes.c_void_p(window.handle), 0x10, None, None)  # it can still ask to save

    # ---------- reading ----------

    def items(self, window: Window) -> list[Item]:
        """What is in a window: buttons, fields, text."""
        root = self.automation.object(6, (ctypes.c_void_p, window.handle))
        request = self.automation.object(20)
        everything = self.automation.object(18)
        if not (root and request and everything):
            return []
        for number in (30001, 30003, 30005, 30008, 30010, 30011, 30019, 30022, 30045, 30086):
            request.call(3, (ctypes.c_int, number))
        found = root.object(8, (ctypes.c_int, 4), (ctypes.c_void_p, everything.pointer),
                            (ctypes.c_void_p, request.pointer))
        count = found.get(3, ctypes.c_int) if found else 0
        out = []
        for i in range(min(count or 0, 3000)):
            element = found.object(4, (ctypes.c_int, i))
            item = self._item(element, cached=True) if element else None
            if item and item.kind:
                out.append(item)
        return out

    def _item(self, element: _Com, cached: bool) -> Item | None:
        read = 12 if cached else 10
        box = element.get(75 if cached else 43, wintypes.RECT)
        if box is None or (cached and element.property(read, 30022)):  # gone, or out of sight
            return None
        password = bool(element.property(read, 30019))
        return Item(
            kind=KINDS.get(element.property(read, 30003) or 0, ""),
            name=(element.property(read, 30005) or "").strip(),
            box=(box.left, box.top, box.right, box.bottom),
            value="" if password else str(element.property(read, 30045) or "").strip(),
            label=element.property(read, 30011) or "",
            enabled=element.property(read, 30010) is not False,
            focused=bool(element.property(read, 30008)), password=password,
            on={0: False, 1: True}.get(element.property(read, 30086)) if element.property(read, 30003) in
            (50000, 50002, 50013) else None,
            element=element)

    def again(self, item: Item) -> Item | None:
        """The same thing as it is now, or None if it is gone."""
        return self._item(item.element, cached=False)

    def focused(self) -> Item | None:
        element = self.automation.object(8)
        return self._item(element, cached=False) if element else None

    def at(self, x: int, y: int) -> Item | None:
        element = self.automation.get(7, ctypes.c_void_p, (wintypes.POINT, wintypes.POINT(x, y)))
        return self._item(_Com(element), cached=False) if element else None

    def invoke(self, item: Item) -> bool:
        """Press a button without the mouse, for when something is on top of it."""
        pattern = item.element.object(16, (ctypes.c_int, 10000))
        return bool(pattern and pattern.call(3))

    def focus(self, item: Item) -> bool:
        return item.element.call(3)

    # ---------- mouse and keyboard ----------

    def _send(self, inputs: list[_Input]) -> None:
        self.user.SendInput(len(inputs), (_Input * len(inputs))(*inputs), ctypes.sizeof(_Input))

    def mouse(self) -> tuple[int, int]:
        at = wintypes.POINT()
        self.user.GetCursorPos(ctypes.byref(at))
        return at.x, at.y

    def move(self, x: int, y: int) -> None:
        """Slowly enough that the owner sees where it goes."""
        from_x, from_y = self.mouse()
        for i in range(1, 16):
            part = i / 15
            part = part * part * (3 - 2 * part)
            self.user.SetCursorPos(round(from_x + (x - from_x) * part), round(from_y + (y - from_y) * part))
            time.sleep(0.016)

    def covered(self, window: Window, x: int, y: int) -> bool:
        top = self.user.WindowFromPoint(wintypes.POINT(x, y))
        root = self.user.GetAncestor(ctypes.c_void_p(top), 2) if top else None
        found = self._window(root) if root else None
        return root != window.handle and not (found and found.process == window.process)

    def press_mouse(self, right: bool = False, times: int = 1) -> None:
        down, up = (0x8, 0x10) if right else (0x2, 0x4)
        for _ in range(times):
            self._send([_Input(0, _Either(mouse=_Mouse(0, 0, 0, flag, 0, 0))) for flag in (down, up)])
            time.sleep(0.05)
        self.forget_owner()  # that was 9S

    def wheel(self, notches: int, sideways: bool = False) -> None:
        for _ in range(abs(notches)):
            amount = 120 if notches > 0 else -120
            self._send([_Input(0, _Either(mouse=_Mouse(0, 0, amount & 0xFFFFFFFF, 0x1000 if sideways else 0x800, 0, 0)))])
            time.sleep(0.02)

    def press_keys(self, keys: list[str]) -> None:
        """Keys held together, like ["ctrl", "s"]."""
        codes = [KEYS.get(k) or ord(k.upper()) for k in keys]
        make = lambda code, up: _Input(1, _Either(key=_Key(  # noqa: E731
            code, 0, (2 if up else 0) | (1 if code in EXTENDED else 0), 0, 0)))
        self._send([make(c, False) for c in codes] + [make(c, True) for c in reversed(codes)])
        if 0x1B in codes:
            time.sleep(0.03)
            self.forget_owner()  # that was 9S

    def type(self, text: str) -> None:
        inputs = []
        data = text.encode("utf-16-le")
        for i in range(0, len(data), 2):
            unit = int.from_bytes(data[i:i + 2], "little")
            inputs += [_Input(1, _Either(key=_Key(0, unit, 4 | up, 0, 0))) for up in (0, 2)]
        self._send(inputs)

    # ---------- the owner ----------

    def forget_owner(self) -> None:
        """What was pressed until now doesn't count."""
        for key in (0x1B, 1, 2):
            self.user.GetAsyncKeyState(key)

    def owner_stepped_in(self) -> str:
        """What the owner used to stop 9S: "esc", "mouse" (a click, not just moving it), or ""."""
        # The lowest bit: pressed since the last time this was asked.
        pressed = [name for name, key in (("esc", 0x1B), ("mouse", 1), ("mouse", 2))
                   if self.user.GetAsyncKeyState(key) & 0x8001]
        return pressed[0] if pressed else ""
