"""Click highlight overlay for Windows.

A borderless, per-pixel-alpha layered window (``UpdateLayeredWindow``) draws an
expanding, fading circle around the click point. Extended styles make it:

* ``WS_EX_TRANSPARENT`` - mouse input passes through (never intercepts clicks);
* ``WS_EX_NOACTIVATE`` + ``SW_SHOWNOACTIVATE`` - never takes keyboard focus;
* ``WS_EX_TOPMOST`` - above browser and desktop windows;
* ``WS_EX_TOOLWINDOW`` - no taskbar button.

The window lives on its own thread with a message loop. It is visible to OBS
*Display Capture* (not to single-window capture). The radius is scaled by the
DPI of the monitor under the click, so it looks identical on mixed-DPI setups.
"""

from __future__ import annotations

import ctypes
import queue
import threading
import time
from ctypes import wintypes

import numpy as np

from tutorial_generator.utils import win32
from tutorial_generator.utils.logging import get_logger

__all__ = ["Win32ClickHighlighter", "render_frame"]

log = get_logger("automation.overlay")


def _parse_color(color: str) -> tuple[int, int, int, float]:
    color = color.lstrip("#")
    r, g, b = int(color[0:2], 16), int(color[2:4], 16), int(color[4:6], 16)
    a = int(color[6:8], 16) / 255 if len(color) == 8 else 1.0
    return r, g, b, a


def render_frame(size: int, radius: float, progress: float, color: tuple[int, int, int, float], scale: float) -> np.ndarray:
    """Premultiplied BGRA image of the highlight at ``progress`` (0..1)."""
    r_col, g_col, b_col, base_alpha = color
    center = (size - 1) / 2.0
    yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)
    dist = np.sqrt((xx - center) ** 2 + (yy - center) ** 2)
    current = radius * (0.35 + 0.65 * progress)
    fade = (1.0 - progress) ** 1.3 * base_alpha
    thickness = max(1.5, 3.0 * scale)
    ring = np.clip(1.0 - np.abs(dist - current) / thickness, 0.0, 1.0)
    disc = np.clip(current - dist + 0.5, 0.0, 1.0) * 0.30
    alpha = np.maximum(ring * 0.95, disc) * fade
    image = np.empty((size, size, 4), dtype=np.uint8)
    image[..., 0] = (b_col * alpha).astype(np.uint8)
    image[..., 1] = (g_col * alpha).astype(np.uint8)
    image[..., 2] = (r_col * alpha).astype(np.uint8)
    image[..., 3] = (alpha * 255).astype(np.uint8)
    return image


if win32.IS_WINDOWS:
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [
            ("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
            ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
            ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
            ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON),
        ]

    class BITMAPINFOHEADER(ctypes.Structure):
        _fields_ = [
            ("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
            ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
            ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
            ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD),
        ]

    class BLENDFUNCTION(ctypes.Structure):
        _fields_ = [("BlendOp", ctypes.c_byte), ("BlendFlags", ctypes.c_byte),
                    ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_byte)]

    class SIZE(ctypes.Structure):
        _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]

    def _sig(func, restype, *argtypes):  # type: ignore[no-untyped-def]
        func.restype, func.argtypes = restype, list(argtypes)
        return func

    _DefWindowProcW = _sig(_user32.DefWindowProcW, LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    _RegisterClassExW = _sig(_user32.RegisterClassExW, wintypes.ATOM, ctypes.POINTER(WNDCLASSEXW))
    _UnregisterClassW = _sig(_user32.UnregisterClassW, wintypes.BOOL, wintypes.LPCWSTR, wintypes.HINSTANCE)
    _CreateWindowExW = _sig(
        _user32.CreateWindowExW, wintypes.HWND, wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE,
        wintypes.LPVOID,
    )
    _DestroyWindow = _sig(_user32.DestroyWindow, wintypes.BOOL, wintypes.HWND)
    _ShowWindow = _sig(_user32.ShowWindow, wintypes.BOOL, wintypes.HWND, ctypes.c_int)
    _SetWindowPos = _sig(_user32.SetWindowPos, wintypes.BOOL, wintypes.HWND, wintypes.HWND, ctypes.c_int,
                         ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT)
    _UpdateLayeredWindow = _sig(
        _user32.UpdateLayeredWindow, wintypes.BOOL, wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
        ctypes.POINTER(SIZE), wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
        ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
    )
    _PeekMessageW = _sig(_user32.PeekMessageW, wintypes.BOOL, ctypes.POINTER(wintypes.MSG), wintypes.HWND,
                         wintypes.UINT, wintypes.UINT, wintypes.UINT)
    _TranslateMessage = _sig(_user32.TranslateMessage, wintypes.BOOL, ctypes.POINTER(wintypes.MSG))
    _DispatchMessageW = _sig(_user32.DispatchMessageW, LRESULT, ctypes.POINTER(wintypes.MSG))
    _GetDC = _sig(_user32.GetDC, wintypes.HDC, wintypes.HWND)
    _ReleaseDC = _sig(_user32.ReleaseDC, ctypes.c_int, wintypes.HWND, wintypes.HDC)
    _CreateCompatibleDC = _sig(_gdi32.CreateCompatibleDC, wintypes.HDC, wintypes.HDC)
    _DeleteDC = _sig(_gdi32.DeleteDC, wintypes.BOOL, wintypes.HDC)
    _CreateDIBSection = _sig(_gdi32.CreateDIBSection, wintypes.HBITMAP, wintypes.HDC, ctypes.c_void_p,
                             wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD)
    _SelectObject = _sig(_gdi32.SelectObject, wintypes.HGDIOBJ, wintypes.HDC, wintypes.HGDIOBJ)
    _DeleteObject = _sig(_gdi32.DeleteObject, wintypes.BOOL, wintypes.HGDIOBJ)
    _GetModuleHandleW = _sig(_kernel32.GetModuleHandleW, wintypes.HMODULE, wintypes.LPCWSTR)

    WS_POPUP = 0x80000000
    WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOPMOST = 0x00080000, 0x00000020, 0x00000008
    WS_EX_TOOLWINDOW, WS_EX_NOACTIVATE = 0x00000080, 0x08000000
    SW_HIDE, SW_SHOWNOACTIVATE = 0, 4
    HWND_TOPMOST = wintypes.HWND(-1)
    SWP_NOSIZE, SWP_NOMOVE, SWP_NOACTIVATE, SWP_SHOWWINDOW = 0x0001, 0x0002, 0x0010, 0x0040
    ULW_ALPHA = 0x02
    PM_REMOVE = 0x0001


class Win32ClickHighlighter:
    """Thread-backed overlay; :meth:`flash` returns immediately."""

    CLASS_NAME = "TutorialGeneratorClickHighlight"
    FPS = 60

    def __init__(self, color: str = "#FFCC00", radius: int = 24, duration: float = 0.4) -> None:
        if not win32.IS_WINDOWS:
            raise OSError("the click overlay requires Windows")
        self.color = _parse_color(color)
        self.radius = radius
        self.duration = duration
        self._queue: queue.Queue[tuple[int, int] | None] = queue.Queue()
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self._error: BaseException | None = None

    def flash(self, x: int, y: int) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="click-overlay", daemon=True)
            self._thread.start()
            self._ready.wait(2.0)
            if self._error:
                log.warning("Click overlay unavailable: %s", self._error)
        if self._error is None:
            self._queue.put((int(x), int(y)))

    def close(self) -> None:
        if self._thread is not None:
            self._queue.put(None)
            self._thread.join(timeout=2.0)
            self._thread = None

    # ------------------------------------------------------------------ overlay thread
    def _run(self) -> None:
        hinstance = _GetModuleHandleW(None)
        self._wndproc = WNDPROC(lambda h, m, w, l: _DefWindowProcW(h, m, w, l))
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = hinstance
        wc.lpszClassName = self.CLASS_NAME
        _RegisterClassExW(ctypes.byref(wc))  # may fail harmlessly if already registered
        ex_style = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        hwnd = _CreateWindowExW(ex_style, self.CLASS_NAME, "", WS_POPUP, 0, 0, 1, 1, None, None, hinstance, None)
        if not hwnd:
            self._error = ctypes.WinError(ctypes.get_last_error())
            self._ready.set()
            return
        screen_dc = _GetDC(None)
        memory_dc = _CreateCompatibleDC(screen_dc)
        self._ready.set()
        try:
            while True:
                try:
                    item = self._queue.get(timeout=0.05)
                except queue.Empty:
                    self._pump()
                    continue
                if item is None:
                    break
                try:
                    self._animate(hwnd, screen_dc, memory_dc, *item)
                except Exception as exc:  # noqa: BLE001 - overlay must never break a run
                    log.warning("Click highlight failed: %s", exc)
                finally:
                    _ShowWindow(hwnd, SW_HIDE)
        finally:
            _ShowWindow(hwnd, SW_HIDE)
            _DeleteDC(memory_dc)
            _ReleaseDC(None, screen_dc)
            _DestroyWindow(hwnd)
            _UnregisterClassW(self.CLASS_NAME, hinstance)

    @staticmethod
    def _pump() -> None:
        msg = wintypes.MSG()
        while _PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
            _TranslateMessage(ctypes.byref(msg))
            _DispatchMessageW(ctypes.byref(msg))

    def _animate(self, hwnd: int, screen_dc: int, memory_dc: int, x: int, y: int) -> None:
        monitor = win32.monitor_for_point(x, y)
        scale = monitor.scale if monitor else 1.0
        radius = self.radius * scale
        size = int(radius * 2 + 12 * scale) | 1
        header = BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        header.biWidth, header.biHeight = size, -size  # top-down
        header.biPlanes, header.biBitCount, header.biCompression = 1, 32, 0
        bits = ctypes.c_void_p()
        bitmap = _CreateDIBSection(screen_dc, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        if not bitmap:
            raise ctypes.WinError(ctypes.get_last_error())
        previous = _SelectObject(memory_dc, bitmap)
        try:
            position = wintypes.POINT(x - size // 2, y - size // 2)
            dimensions = SIZE(size, size)
            source = wintypes.POINT(0, 0)
            blend = BLENDFUNCTION(0, 0, 255, 1)  # AC_SRC_OVER, AC_SRC_ALPHA
            frames = max(2, int(self.duration * self.FPS))
            start = time.perf_counter()
            shown = False
            for frame in range(frames + 1):
                progress = frame / frames
                image = render_frame(size, radius, progress, self.color, scale)
                ctypes.memmove(bits, image.ctypes.data, image.nbytes)
                _UpdateLayeredWindow(hwnd, screen_dc, ctypes.byref(position), ctypes.byref(dimensions),
                                     memory_dc, ctypes.byref(source), 0, ctypes.byref(blend), ULW_ALPHA)
                if not shown:
                    _SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                                  SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_SHOWWINDOW)
                    _ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                    shown = True
                self._pump()
                target = start + (frame + 1) / self.FPS
                delay = target - time.perf_counter()
                if delay > 0:
                    time.sleep(delay)
        finally:
            _SelectObject(memory_dc, previous)
            _DeleteObject(bitmap)
