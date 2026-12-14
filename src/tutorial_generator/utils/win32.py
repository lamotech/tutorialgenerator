"""Minimal ctypes bindings for the Win32 APIs TutorialGenerator relies on.

All coordinates are physical pixels: :func:`enable_dpi_awareness` must be called
before any window or cursor API is used (the CLI does this at start-up).

Importing this module on non-Windows platforms is safe; calling functions is not
(``IS_WINDOWS`` guards callers).
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass

IS_WINDOWS = sys.platform == "win32"

__all__ = [
    "IS_WINDOWS",
    "Rect",
    "MonitorInfo",
    "enable_dpi_awareness",
    "get_cursor_pos",
    "set_cursor_pos",
    "mouse_button",
    "mouse_wheel",
    "send_unicode_char",
    "key_vk",
    "list_monitors",
    "monitor_for_point",
    "virtual_screen_rect",
    "foreground_window",
    "set_foreground_window",
    "window_text",
    "window_class",
    "window_rect",
    "client_rect_on_screen",
    "window_pid",
    "is_window_visible",
    "is_window",
    "enum_top_windows",
    "enum_child_windows",
    "clipboard_get_text",
    "clipboard_set_text",
    "SessionMutex",
    "is_input_desktop_available",
    "is_remote_session",
    "is_workstation_locked",
    "process_name",
    "is_key_pressed",
]


@dataclass(frozen=True)
class Rect:
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top

    @property
    def center(self) -> tuple[int, int]:
        return (self.left + self.width // 2, self.top + self.height // 2)

    def contains(self, x: float, y: float) -> bool:
        return self.left <= x < self.right and self.top <= y < self.bottom


@dataclass(frozen=True)
class MonitorInfo:
    index: int
    rect: Rect
    work_area: Rect
    primary: bool
    dpi: int
    device: str

    @property
    def scale(self) -> float:
        return self.dpi / 96.0


if IS_WINDOWS:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    try:
        shcore = ctypes.WinDLL("shcore")
    except OSError:  # pragma: no cover - very old Windows
        shcore = None

    ULONG_PTR = ctypes.c_size_t

    class MOUSEINPUT(ctypes.Structure):
        _fields_ = [
            ("dx", wintypes.LONG),
            ("dy", wintypes.LONG),
            ("mouseData", wintypes.DWORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class KEYBDINPUT(ctypes.Structure):
        _fields_ = [
            ("wVk", wintypes.WORD),
            ("wScan", wintypes.WORD),
            ("dwFlags", wintypes.DWORD),
            ("time", wintypes.DWORD),
            ("dwExtraInfo", ULONG_PTR),
        ]

    class HARDWAREINPUT(ctypes.Structure):
        _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]

    class _INPUTUNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]

    class INPUT(ctypes.Structure):
        _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]

    class MONITORINFOEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.DWORD),
            ("rcMonitor", wintypes.RECT),
            ("rcWork", wintypes.RECT),
            ("dwFlags", wintypes.DWORD),
            ("szDevice", wintypes.WCHAR * 32),
        ]

    INPUT_MOUSE = 0
    INPUT_KEYBOARD = 1
    MOUSEEVENTF_LEFTDOWN = 0x0002
    MOUSEEVENTF_LEFTUP = 0x0004
    MOUSEEVENTF_RIGHTDOWN = 0x0008
    MOUSEEVENTF_RIGHTUP = 0x0010
    MOUSEEVENTF_MIDDLEDOWN = 0x0020
    MOUSEEVENTF_MIDDLEUP = 0x0040
    MOUSEEVENTF_WHEEL = 0x0800
    MOUSEEVENTF_HWHEEL = 0x1000
    KEYEVENTF_KEYUP = 0x0002
    KEYEVENTF_UNICODE = 0x0004
    WHEEL_DELTA = 120
    MONITOR_DEFAULTTONEAREST = 2
    MONITORINFOF_PRIMARY = 1
    CF_UNICODETEXT = 13
    GMEM_MOVEABLE = 0x0002
    ERROR_ALREADY_EXISTS = 183
    SM_XVIRTUALSCREEN, SM_YVIRTUALSCREEN, SM_CXVIRTUALSCREEN, SM_CYVIRTUALSCREEN = 76, 77, 78, 79
    SM_REMOTESESSION = 0x1000

    WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    MONITORENUMPROC = ctypes.WINFUNCTYPE(
        wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM
    )

    def _sig(func, restype, *argtypes):  # type: ignore[no-untyped-def]
        func.restype = restype
        func.argtypes = list(argtypes)
        return func

    _SendInput = _sig(user32.SendInput, wintypes.UINT, wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int)
    _GetCursorPos = _sig(user32.GetCursorPos, wintypes.BOOL, ctypes.POINTER(wintypes.POINT))
    _SetCursorPos = _sig(user32.SetCursorPos, wintypes.BOOL, ctypes.c_int, ctypes.c_int)
    _GetForegroundWindow = _sig(user32.GetForegroundWindow, wintypes.HWND)
    _SetForegroundWindow = _sig(user32.SetForegroundWindow, wintypes.BOOL, wintypes.HWND)
    _ShowWindow = _sig(user32.ShowWindow, wintypes.BOOL, wintypes.HWND, ctypes.c_int)
    _IsIconic = _sig(user32.IsIconic, wintypes.BOOL, wintypes.HWND)
    _GetWindowTextLengthW = _sig(user32.GetWindowTextLengthW, ctypes.c_int, wintypes.HWND)
    _GetWindowTextW = _sig(user32.GetWindowTextW, ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    _GetClassNameW = _sig(user32.GetClassNameW, ctypes.c_int, wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    _GetWindowRect = _sig(user32.GetWindowRect, wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    _GetClientRect = _sig(user32.GetClientRect, wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.RECT))
    _ClientToScreen = _sig(user32.ClientToScreen, wintypes.BOOL, wintypes.HWND, ctypes.POINTER(wintypes.POINT))
    _GetWindowThreadProcessId = _sig(
        user32.GetWindowThreadProcessId, wintypes.DWORD, wintypes.HWND, ctypes.POINTER(wintypes.DWORD)
    )
    _IsWindowVisible = _sig(user32.IsWindowVisible, wintypes.BOOL, wintypes.HWND)
    _IsWindow = _sig(user32.IsWindow, wintypes.BOOL, wintypes.HWND)
    _EnumWindows = _sig(user32.EnumWindows, wintypes.BOOL, WNDENUMPROC, wintypes.LPARAM)
    _EnumChildWindows = _sig(user32.EnumChildWindows, wintypes.BOOL, wintypes.HWND, WNDENUMPROC, wintypes.LPARAM)
    _EnumDisplayMonitors = _sig(
        user32.EnumDisplayMonitors, wintypes.BOOL, wintypes.HDC, ctypes.c_void_p, MONITORENUMPROC, wintypes.LPARAM
    )
    _GetMonitorInfoW = _sig(user32.GetMonitorInfoW, wintypes.BOOL, wintypes.HMONITOR, ctypes.POINTER(MONITORINFOEXW))
    _MonitorFromPoint = _sig(user32.MonitorFromPoint, wintypes.HMONITOR, wintypes.POINT, wintypes.DWORD)
    _GetSystemMetrics = _sig(user32.GetSystemMetrics, ctypes.c_int, ctypes.c_int)
    _GetAsyncKeyState = _sig(user32.GetAsyncKeyState, ctypes.c_short, ctypes.c_int)
    _OpenInputDesktop = _sig(user32.OpenInputDesktop, wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _CloseDesktop = _sig(user32.CloseDesktop, wintypes.BOOL, wintypes.HANDLE)
    _OpenClipboard = _sig(user32.OpenClipboard, wintypes.BOOL, wintypes.HWND)
    _CloseClipboard = _sig(user32.CloseClipboard, wintypes.BOOL)
    _EmptyClipboard = _sig(user32.EmptyClipboard, wintypes.BOOL)
    _GetClipboardData = _sig(user32.GetClipboardData, wintypes.HANDLE, wintypes.UINT)
    _SetClipboardData = _sig(user32.SetClipboardData, wintypes.HANDLE, wintypes.UINT, wintypes.HANDLE)
    _IsClipboardFormatAvailable = _sig(user32.IsClipboardFormatAvailable, wintypes.BOOL, wintypes.UINT)
    _GlobalAlloc = _sig(kernel32.GlobalAlloc, wintypes.HGLOBAL, wintypes.UINT, ctypes.c_size_t)
    _GlobalLock = _sig(kernel32.GlobalLock, wintypes.LPVOID, wintypes.HGLOBAL)
    _GlobalUnlock = _sig(kernel32.GlobalUnlock, wintypes.BOOL, wintypes.HGLOBAL)
    _GlobalFree = _sig(kernel32.GlobalFree, wintypes.HGLOBAL, wintypes.HGLOBAL)
    _CreateMutexW = _sig(kernel32.CreateMutexW, wintypes.HANDLE, wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    _CloseHandle = _sig(kernel32.CloseHandle, wintypes.BOOL, wintypes.HANDLE)
    _AttachThreadInput = _sig(user32.AttachThreadInput, wintypes.BOOL, wintypes.DWORD, wintypes.DWORD, wintypes.BOOL)
    _GetCurrentThreadId = _sig(kernel32.GetCurrentThreadId, wintypes.DWORD)
    _BringWindowToTop = _sig(user32.BringWindowToTop, wintypes.BOOL, wintypes.HWND)
    _OpenProcess = _sig(kernel32.OpenProcess, wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    _QueryFullProcessImageNameW = _sig(kernel32.QueryFullProcessImageNameW, wintypes.BOOL, wintypes.HANDLE,
                                       wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD))
    _ReleaseMutex = _sig(kernel32.ReleaseMutex, wintypes.BOOL, wintypes.HANDLE)


_DPI_ENABLED = False


def enable_dpi_awareness() -> str:
    """Make the process per-monitor DPI aware so all coordinates are physical pixels."""
    global _DPI_ENABLED
    if not IS_WINDOWS:
        return "not-windows"
    if _DPI_ENABLED:
        return "already-enabled"
    _DPI_ENABLED = True
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2 == -4
        set_ctx = user32.SetProcessDpiAwarenessContext
        set_ctx.restype = wintypes.BOOL
        set_ctx.argtypes = [ctypes.c_void_p]
        if set_ctx(ctypes.c_void_p(-4)):
            return "per-monitor-v2"
    except AttributeError:
        pass
    if shcore is not None:
        try:
            if shcore.SetProcessDpiAwareness(2) == 0:
                return "per-monitor"
        except OSError:
            pass
    user32.SetProcessDPIAware()
    return "system"


def _require_windows() -> None:
    if not IS_WINDOWS:
        raise OSError("This operation requires Windows")


# --------------------------------------------------------------------------- input


def get_cursor_pos() -> tuple[int, int]:
    _require_windows()
    pt = wintypes.POINT()
    if not _GetCursorPos(ctypes.byref(pt)):
        raise ctypes.WinError(ctypes.get_last_error())
    return pt.x, pt.y


def set_cursor_pos(x: int, y: int) -> None:
    _require_windows()
    if not _SetCursorPos(int(round(x)), int(round(y))):
        raise ctypes.WinError(ctypes.get_last_error())


def _send(inputs: list) -> None:  # type: ignore[type-arg]
    array = (INPUT * len(inputs))(*inputs)
    sent = _SendInput(len(inputs), array, ctypes.sizeof(INPUT))
    if sent != len(inputs):
        raise ctypes.WinError(ctypes.get_last_error())


def _mouse_input(flags: int, data: int = 0) -> "INPUT":
    inp = INPUT(type=INPUT_MOUSE)
    inp.u.mi = MOUSEINPUT(0, 0, ctypes.c_ulong(data & 0xFFFFFFFF).value, flags, 0, 0)
    return inp


def mouse_button(button: str, down: bool) -> None:
    _require_windows()
    flags = {
        ("left", True): MOUSEEVENTF_LEFTDOWN,
        ("left", False): MOUSEEVENTF_LEFTUP,
        ("right", True): MOUSEEVENTF_RIGHTDOWN,
        ("right", False): MOUSEEVENTF_RIGHTUP,
        ("middle", True): MOUSEEVENTF_MIDDLEDOWN,
        ("middle", False): MOUSEEVENTF_MIDDLEUP,
    }[(button, down)]
    _send([_mouse_input(flags)])


def mouse_wheel(notches: float, horizontal: bool = False) -> None:
    """Scroll by ``notches`` wheel clicks (positive = up/right, like Win32)."""
    _require_windows()
    delta = int(round(notches * WHEEL_DELTA))
    _send([_mouse_input(MOUSEEVENTF_HWHEEL if horizontal else MOUSEEVENTF_WHEEL, delta)])


def send_unicode_char(char: str) -> None:
    """Type one character via ``KEYEVENTF_UNICODE`` (layout independent, handles æøå)."""
    _require_windows()
    encoded = char.encode("utf-16-le")
    units = [int.from_bytes(encoded[i : i + 2], "little") for i in range(0, len(encoded), 2)]
    inputs = []
    for unit in units:
        down = INPUT(type=INPUT_KEYBOARD)
        down.u.ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE, 0, 0)
        up = INPUT(type=INPUT_KEYBOARD)
        up.u.ki = KEYBDINPUT(0, unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, 0)
        inputs.extend([down, up])
    _send(inputs)


def key_vk(vk: int, down: bool) -> None:
    _require_windows()
    inp = INPUT(type=INPUT_KEYBOARD)
    inp.u.ki = KEYBDINPUT(vk, 0, 0 if down else KEYEVENTF_KEYUP, 0, 0)
    _send([inp])


def is_key_pressed(vk: int) -> bool:
    if not IS_WINDOWS:
        return False
    return bool(_GetAsyncKeyState(vk) & 0x8000)


# --------------------------------------------------------------------------- monitors


def _rect(r: "wintypes.RECT") -> Rect:
    return Rect(r.left, r.top, r.right, r.bottom)


def _monitor_dpi(hmon: int) -> int:
    if shcore is None:
        return 96
    dpi_x = ctypes.c_uint()
    dpi_y = ctypes.c_uint()
    try:
        if shcore.GetDpiForMonitor(wintypes.HMONITOR(hmon), 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0:
            return int(dpi_x.value)
    except OSError:
        pass
    return 96


def list_monitors() -> list[MonitorInfo]:
    _require_windows()
    handles: list[int] = []

    def _cb(hmon, _hdc, _rect_ptr, _lparam):  # type: ignore[no-untyped-def]
        handles.append(hmon)
        return True

    _EnumDisplayMonitors(None, None, MONITORENUMPROC(_cb), 0)
    monitors = []
    for index, hmon in enumerate(handles):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        _GetMonitorInfoW(hmon, ctypes.byref(info))
        monitors.append(
            MonitorInfo(
                index=index,
                rect=_rect(info.rcMonitor),
                work_area=_rect(info.rcWork),
                primary=bool(info.dwFlags & MONITORINFOF_PRIMARY),
                dpi=_monitor_dpi(hmon),
                device=info.szDevice,
            )
        )
    return monitors


def monitor_for_point(x: int, y: int) -> MonitorInfo | None:
    for monitor in list_monitors():
        if monitor.rect.contains(x, y):
            return monitor
    return None


def virtual_screen_rect() -> Rect:
    _require_windows()
    left = _GetSystemMetrics(SM_XVIRTUALSCREEN)
    top = _GetSystemMetrics(SM_YVIRTUALSCREEN)
    return Rect(left, top, left + _GetSystemMetrics(SM_CXVIRTUALSCREEN), top + _GetSystemMetrics(SM_CYVIRTUALSCREEN))


# --------------------------------------------------------------------------- windows


def foreground_window() -> int:
    _require_windows()
    return int(_GetForegroundWindow() or 0)


def set_foreground_window(hwnd: int) -> bool:
    """Bring a window to the foreground, working around the foreground lock."""
    _require_windows()
    if _IsIconic(hwnd):
        _ShowWindow(hwnd, 9)  # SW_RESTORE
    if _SetForegroundWindow(hwnd):
        return True
    fg = _GetForegroundWindow()
    fg_thread = _GetWindowThreadProcessId(fg, None) if fg else 0
    this_thread = _GetCurrentThreadId()
    attached = bool(fg_thread) and _AttachThreadInput(this_thread, fg_thread, True)
    try:
        _BringWindowToTop(hwnd)
        ok = bool(_SetForegroundWindow(hwnd))
    finally:
        if attached:
            _AttachThreadInput(this_thread, fg_thread, False)
    time.sleep(0.05)
    return ok or foreground_window() == hwnd


def window_text(hwnd: int) -> str:
    length = _GetWindowTextLengthW(hwnd)
    buffer = ctypes.create_unicode_buffer(length + 1)
    _GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def window_class(hwnd: int) -> str:
    buffer = ctypes.create_unicode_buffer(256)
    _GetClassNameW(hwnd, buffer, 256)
    return buffer.value


def window_rect(hwnd: int) -> Rect:
    r = wintypes.RECT()
    if not _GetWindowRect(hwnd, ctypes.byref(r)):
        raise ctypes.WinError(ctypes.get_last_error())
    return _rect(r)


def client_rect_on_screen(hwnd: int) -> Rect:
    r = wintypes.RECT()
    if not _GetClientRect(hwnd, ctypes.byref(r)):
        raise ctypes.WinError(ctypes.get_last_error())
    origin = wintypes.POINT(0, 0)
    _ClientToScreen(hwnd, ctypes.byref(origin))
    return Rect(origin.x, origin.y, origin.x + r.right, origin.y + r.bottom)


def window_pid(hwnd: int) -> int:
    pid = wintypes.DWORD()
    _GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def is_window_visible(hwnd: int) -> bool:
    return bool(_IsWindowVisible(hwnd))


def is_window(hwnd: int) -> bool:
    return bool(_IsWindow(hwnd))


def enum_top_windows(visible_only: bool = True) -> list[int]:
    _require_windows()
    result: list[int] = []

    def _cb(hwnd, _lparam):  # type: ignore[no-untyped-def]
        if not visible_only or _IsWindowVisible(hwnd):
            result.append(int(hwnd))
        return True

    _EnumWindows(WNDENUMPROC(_cb), 0)
    return result


def enum_child_windows(parent: int) -> list[int]:
    _require_windows()
    result: list[int] = []

    def _cb(hwnd, _lparam):  # type: ignore[no-untyped-def]
        result.append(int(hwnd))
        return True

    _EnumChildWindows(parent, WNDENUMPROC(_cb), 0)
    return result


# --------------------------------------------------------------------------- clipboard


def _open_clipboard(retries: int = 20) -> None:
    for _ in range(retries):
        if _OpenClipboard(None):
            return
        time.sleep(0.025)
    raise OSError("Could not open the Windows clipboard (in use by another application)")


def clipboard_get_text() -> str | None:
    """Return the clipboard's Unicode text, or None when it holds no text."""
    _require_windows()
    _open_clipboard()
    try:
        if not _IsClipboardFormatAvailable(CF_UNICODETEXT):
            return None
        handle = _GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return None
        pointer = _GlobalLock(handle)
        try:
            return ctypes.wstring_at(pointer)
        finally:
            _GlobalUnlock(handle)
    finally:
        _CloseClipboard()


def clipboard_set_text(text: str | None) -> None:
    """Replace the clipboard with ``text``; ``None`` empties it."""
    _require_windows()
    _open_clipboard()
    try:
        _EmptyClipboard()
        if text is None:
            return
        data = ctypes.create_unicode_buffer(text)
        size = ctypes.sizeof(data)
        handle = _GlobalAlloc(GMEM_MOVEABLE, size)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        pointer = _GlobalLock(handle)
        ctypes.memmove(pointer, data, size)
        _GlobalUnlock(handle)
        if not _SetClipboardData(CF_UNICODETEXT, handle):
            _GlobalFree(handle)
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        _CloseClipboard()


# --------------------------------------------------------------------------- session


class SessionMutex:
    """Named mutex in the ``Local\\`` namespace: unique per interactive session."""

    def __init__(self, name: str) -> None:
        self.name = name
        self._handle: int | None = None

    def acquire(self) -> bool:
        _require_windows()
        handle = _CreateMutexW(None, True, f"Local\\{self.name}")
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
            _CloseHandle(handle)
            return False
        self._handle = handle
        return True

    def release(self) -> None:
        if self._handle:
            _ReleaseMutex(self._handle)
            _CloseHandle(self._handle)
            self._handle = None


def is_input_desktop_available() -> bool:
    """False when the workstation is locked or no interactive desktop is attached."""
    if not IS_WINDOWS:
        return False
    handle = _OpenInputDesktop(0, False, 0x0001)  # DESKTOP_READOBJECTS
    if not handle:
        return False
    _CloseDesktop(handle)
    return True


def process_name(pid: int) -> str:
    """Executable file name of a process ('' if it cannot be queried)."""
    if not IS_WINDOWS:
        return ""
    handle = _OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buffer = ctypes.create_unicode_buffer(size.value)
        if _QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return buffer.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        _CloseHandle(handle)


def is_workstation_locked() -> bool:
    """True when the input desktop is unavailable or the lock screen is in the foreground."""
    if not is_input_desktop_available():
        return True
    hwnd = foreground_window()
    return bool(hwnd) and process_name(window_pid(hwnd)).lower() == "lockapp.exe"


def is_remote_session() -> bool:
    return IS_WINDOWS and bool(_GetSystemMetrics(SM_REMOTESESSION))
