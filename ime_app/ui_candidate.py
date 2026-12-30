"""
Native Win32 + GDI+ Layered Floating Candidate Window & Mode Toast.
Design:
  - Pure White (#FFFFFF) + Crisp Gray Border (#D4D4D8), Zero Focus Stealing.
  - Full Per-Monitor DPI Awareness (100%-200%) + User Scale Multiplier.
  - Follows the active text input caret (via TSF ITfContextView::GetTextExt or Win32
    GetGUIThreadInfo caret/focus box — NEVER follows the mouse pointer!), positioned
    comfortably BELOW the text line so it never covers what you're typing.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Callable, Dict, List, Optional, Tuple

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
gdiplus = ctypes.windll.gdiplus
kernel32 = ctypes.windll.kernel32
try:
    shcore = ctypes.windll.shcore
except Exception:
    shcore = None

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

SW_SHOWNOACTIVATE = 4
SW_HIDE = 0
HWND_TOPMOST = -1
SWP_NOACTIVATE = 0x0010
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002

WM_LBUTTONDOWN = 0x0201
WM_MOUSEACTIVATE = 0x0021
WM_NCHITTEST = 0x0084
MA_NOACTIVATE = 3
HTCLIENT = 1

AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
ULW_ALPHA = 0x02
DIB_RGB_COLORS = 0

SmoothingModeAntiAlias = 4
TextRenderingHintAntiAliasGridFit = 3
FontStyleRegular = 0
FontStyleBold = 1
UnitPixel = 2

WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ("GdiplusVersion", wintypes.UINT),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", wintypes.BOOL),
        ("SuppressExternalCodecs", wintypes.BOOL),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HICON),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class RectF(ctypes.Structure):
    _fields_ = [("X", ctypes.c_float), ("Y", ctypes.c_float), ("Width", ctypes.c_float), ("Height", ctypes.c_float)]


class GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("hwndActive", wintypes.HWND),
        ("hwndFocus", wintypes.HWND),
        ("hwndCapture", wintypes.HWND),
        ("hwndMenuOwner", wintypes.HWND),
        ("hwndMoveSize", wintypes.HWND),
        ("hwndCaret", wintypes.HWND),
        ("rcCaret", wintypes.RECT),
    ]


class MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", wintypes.RECT),
        ("rcWork", wintypes.RECT),
        ("dwFlags", wintypes.DWORD),
    ]


kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.CreateMutexW.restype = wintypes.HANDLE

user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.DefWindowProcW.restype = ctypes.c_ssize_t
user32.CreateWindowExW.argtypes = [
    wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
    ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
    wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
]
user32.CreateWindowExW.restype = wintypes.HWND
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT]
user32.SetWindowPos.restype = wintypes.BOOL
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.DestroyWindow.restype = wintypes.BOOL
user32.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostMessageW.restype = wintypes.BOOL
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.GetForegroundWindow.argtypes = []
user32.GetForegroundWindow.restype = wintypes.HWND
user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetGUIThreadInfo.argtypes = [wintypes.DWORD, ctypes.POINTER(GUITHREADINFO)]
user32.GetGUIThreadInfo.restype = wintypes.BOOL
user32.ClientToScreen.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.POINT)]
user32.ClientToScreen.restype = wintypes.BOOL
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
user32.GetCursorPos.restype = wintypes.BOOL
user32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MONITORINFO)]
user32.GetMonitorInfoW.restype = wintypes.BOOL
user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
    wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD
]
user32.UpdateLayeredWindow.restype = wintypes.BOOL
user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
user32.MonitorFromPoint.restype = wintypes.HANDLE

if shcore is not None:
    try:
        shcore.GetDpiForMonitor.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.POINTER(wintypes.UINT), ctypes.POINTER(wintypes.UINT)]
        shcore.GetDpiForMonitor.restype = ctypes.c_long
    except Exception:
        pass

gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
gdi32.CreateBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL

gdiplus.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_ulonglong), ctypes.POINTER(GdiplusStartupInput), ctypes.c_void_p]
gdiplus.GdiplusShutdown.argtypes = [ctypes.c_ulonglong]
gdiplus.GdipCreateFromHDC.argtypes = [wintypes.HDC, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipDeleteGraphics.argtypes = [ctypes.c_void_p]
gdiplus.GdipSetSmoothingMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdiplus.GdipSetTextRenderingHint.argtypes = [ctypes.c_void_p, ctypes.c_int]
gdiplus.GdipGraphicsClear.argtypes = [ctypes.c_void_p, wintypes.DWORD]
gdiplus.GdipCreatePath.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipAddPathArc.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float]
gdiplus.GdipClosePathFigure.argtypes = [ctypes.c_void_p]
gdiplus.GdipDeletePath.argtypes = [ctypes.c_void_p]
gdiplus.GdipFillPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
gdiplus.GdipDrawPath.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
gdiplus.GdipDrawLine.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_float, ctypes.c_float, ctypes.c_float, ctypes.c_float]
gdiplus.GdipCreateSolidFill.argtypes = [wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipDeleteBrush.argtypes = [ctypes.c_void_p]
gdiplus.GdipCreatePen1.argtypes = [wintypes.DWORD, ctypes.c_float, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipDeletePen.argtypes = [ctypes.c_void_p]
gdiplus.GdipCreateFontFamilyFromName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipDeleteFontFamily.argtypes = [ctypes.c_void_p]
gdiplus.GdipCreateFont.argtypes = [ctypes.c_void_p, ctypes.c_float, ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipDeleteFont.argtypes = [ctypes.c_void_p]
gdiplus.GdipStringFormatGetGenericTypographic.argtypes = [ctypes.POINTER(ctypes.c_void_p)]
gdiplus.GdipMeasureString.argtypes = [
    ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_int, ctypes.c_void_p,
    ctypes.POINTER(RectF), ctypes.c_void_p, ctypes.POINTER(RectF), ctypes.c_void_p, ctypes.c_void_p,
]
gdiplus.GdipDrawString.argtypes = [
    ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_int, ctypes.c_void_p,
    ctypes.POINTER(RectF), ctypes.c_void_p, ctypes.c_void_p,
]

_gdip_token = ctypes.c_ulonglong(0)


def init_gdiplus() -> None:
    if _gdip_token.value != 0:
        return
    try:
        user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        pass
    si = GdiplusStartupInput(1, None, False, False)
    gdiplus.GdiplusStartup(ctypes.byref(_gdip_token), ctypes.byref(si), None)


def shutdown_gdiplus() -> None:
    if _gdip_token.value != 0:
        gdiplus.GdiplusShutdown(_gdip_token)
        _gdip_token.value = 0


def _argb(a: int, r: int, g: int, b: int) -> int:
    return ((a & 0xFF) << 24) | ((r & 0xFF) << 16) | ((g & 0xFF) << 8) | (b & 0xFF)


def get_dpi_scale_at(x: int, y: int) -> float:
    pt = wintypes.POINT(x, y)
    hmon = user32.MonitorFromPoint(pt, 2)
    if shcore is not None and hmon:
        dpi_x = wintypes.UINT(96)
        dpi_y = wintypes.UINT(96)
        try:
            if shcore.GetDpiForMonitor(hmon, 0, ctypes.byref(dpi_x), ctypes.byref(dpi_y)) == 0 and dpi_x.value >= 72:
                return dpi_x.value / 96.0
        except Exception:
            pass
    try:
        sys_dpi = user32.GetDpiForSystem()
        if sys_dpi >= 72:
            return sys_dpi / 96.0
    except Exception:
        pass
    return 1.0


def get_monitor_work_area(x: int, y: int) -> Tuple[int, int, int, int]:
    pt = wintypes.POINT(x, y)
    hmon = user32.MonitorFromPoint(pt, 2)
    mi = MONITORINFO()
    mi.cbSize = ctypes.sizeof(MONITORINFO)
    if hmon and user32.GetMonitorInfoW(hmon, ctypes.byref(mi)):
        wr = mi.rcWork
        return wr.left, wr.top, wr.right, wr.bottom
    return 0, 0, 1920, 1040


def get_input_box_caret_rect() -> Tuple[int, int, int]:
    """
    Locate active text input caret / focused input box in screen coordinates:
    returns (left, top, bottom). NEVER falls back to mouse cursor!
    """
    fg = user32.GetForegroundWindow()
    if fg:
        tid = user32.GetWindowThreadProcessId(fg, None)
        gui = GUITHREADINFO()
        gui.cbSize = ctypes.sizeof(GUITHREADINFO)
        if user32.GetGUIThreadInfo(tid, ctypes.byref(gui)):
            # 1. Native Win32 caret
            if gui.hwndCaret and (gui.rcCaret.right > gui.rcCaret.left or gui.rcCaret.bottom > gui.rcCaret.top):
                p1 = wintypes.POINT(gui.rcCaret.left, gui.rcCaret.top)
                p2 = wintypes.POINT(gui.rcCaret.left, gui.rcCaret.bottom)
                if user32.ClientToScreen(gui.hwndCaret, ctypes.byref(p1)) and user32.ClientToScreen(gui.hwndCaret, ctypes.byref(p2)):
                    if p1.x > -2000 and p2.y > -2000:
                        return p1.x, p1.y, p2.y
            # 2. Focused child input control bounding box (e.g. search bar / edit control)
            if gui.hwndFocus and gui.hwndFocus != fg:
                frect = wintypes.RECT()
                if user32.GetWindowRect(gui.hwndFocus, ctypes.byref(frect)):
                    if frect.right > frect.left and frect.bottom > frect.top and (frect.bottom - frect.top) < 260:
                        return frect.left, frect.top, frect.bottom

        # 3. Foreground window bottom-left safe fallback (for apps without exposed caret)
        wrect = wintypes.RECT()
        if user32.GetWindowRect(fg, ctypes.byref(wrect)):
            cx = wrect.left + max(40, (wrect.right - wrect.left) // 6)
            cy = max(wrect.top + 80, wrect.bottom - 130)
            return cx, cy - 24, cy

    wl, wt, wr, wb = get_monitor_work_area(100, 100)
    return wl + (wr - wl) // 2 - 160, wb - 140, wb - 110


def position_below_caret(
    caret_rect: Tuple[int, int, int],
    card_w: int,
    card_h: int,
    pad_shadow: int,
    dpi_scale: float,
) -> Tuple[int, int]:
    """
    Place candidate card comfortably BELOW the text input line so it never covers typed text.
    Only flips cleanly ABOVE `caret_top` if placing below would clip off the bottom of the screen.
    """
    c_left, c_top, c_bottom = caret_rect
    wl, wt, wr, wb = get_monitor_work_area(c_left, c_bottom)
    bmp_w = card_w + pad_shadow * 2
    bmp_h = card_h + pad_shadow * 2

    # Generous vertical gap below the underlined input text
    gap_below = int(round(16 * dpi_scale))
    gap_above = int(round(14 * dpi_scale))

    card_x = c_left
    card_y = c_bottom + gap_below

    # Flip above text line cleanly if near bottom of monitor
    if card_y + card_h > wb - 8:
        above_y = c_top - gap_above - card_h
        if above_y >= wt + 8:
            card_y = above_y
        else:
            card_y = max(wt + 8, wb - card_h - 8)

    if card_x + card_w > wr - 8:
        card_x = wr - card_w - 8
    if card_x < wl + 8:
        card_x = wl + 8

    return card_x - pad_shadow, card_y - pad_shadow


def _create_round_rect_path(x: float, y: float, w: float, h: float, r: float) -> ctypes.c_void_p:
    path = ctypes.c_void_p()
    gdiplus.GdipCreatePath(0, ctypes.byref(path))
    d = max(2.0, r * 2.0)
    gdiplus.GdipAddPathArc(path, ctypes.c_float(x), ctypes.c_float(y), ctypes.c_float(d), ctypes.c_float(d), ctypes.c_float(180), ctypes.c_float(90))
    gdiplus.GdipAddPathArc(path, ctypes.c_float(x + w - d), ctypes.c_float(y), ctypes.c_float(d), ctypes.c_float(d), ctypes.c_float(270), ctypes.c_float(90))
    gdiplus.GdipAddPathArc(path, ctypes.c_float(x + w - d), ctypes.c_float(y + h - d), ctypes.c_float(d), ctypes.c_float(d), ctypes.c_float(0), ctypes.c_float(90))
    gdiplus.GdipAddPathArc(path, ctypes.c_float(x), ctypes.c_float(y + h - d), ctypes.c_float(d), ctypes.c_float(d), ctypes.c_float(90), ctypes.c_float(90))
    gdiplus.GdipClosePathFigure(path)
    return path


def _measure_text(graphics: ctypes.c_void_p, text: str, font: ctypes.c_void_p, fmt: ctypes.c_void_p) -> Tuple[float, float]:
    layout = RectF(0.0, 0.0, 4000.0, 400.0)
    bbox = RectF()
    gdiplus.GdipMeasureString(
        graphics, ctypes.c_wchar_p(text), ctypes.c_int(len(text)),
        font, ctypes.byref(layout), fmt, ctypes.byref(bbox), None, None,
    )
    return bbox.Width, bbox.Height


def _draw_text(graphics: ctypes.c_void_p, text: str, font: ctypes.c_void_p, brush: ctypes.c_void_p, x: float, y: float, fmt: ctypes.c_void_p) -> None:
    rect = RectF(x, y, 4000.0, 400.0)
    gdiplus.GdipDrawString(
        graphics, ctypes.c_wchar_p(text), ctypes.c_int(len(text)),
        font, ctypes.byref(rect), fmt, brush,
    )


class CandidateWindow:
    """
    Pure-White (#FFFFFF) + Crisp Gray Border (#D4D4D8) Floating Candidate Bar.
    Follows the active input box / TSF text caret with generous vertical clearance below text.
    """

    CLASS_NAME = "MinimalIME_CandidatePopup"

    def __init__(
        self,
        on_click_candidate: Callable[[int], None],
        get_user_scale: Optional[Callable[[], float]] = None,
    ) -> None:
        init_gdiplus()
        self.on_click_candidate = on_click_candidate
        self.get_user_scale = get_user_scale or (lambda: 1.15)
        self.hit_rects: List[Tuple[int, int, int, int]] = []
        self._visible = False
        self._last_card_size = (240, 80, 9)
        self._hwnd = self._create_window()

        self._family = ctypes.c_void_p()
        if gdiplus.GdipCreateFontFamilyFromName(ctypes.c_wchar_p("Microsoft YaHei UI"), None, ctypes.byref(self._family)) != 0:
            gdiplus.GdipCreateFontFamilyFromName(ctypes.c_wchar_p("Segoe UI"), None, ctypes.byref(self._family))

        self._fmt = ctypes.c_void_p()
        gdiplus.GdipStringFormatGetGenericTypographic(ctypes.byref(self._fmt))
        self._font_cache: Dict[int, Tuple[ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]] = {}

        self._brush_bg = ctypes.c_void_p()
        self._brush_active = ctypes.c_void_p()
        self._brush_text = ctypes.c_void_p()
        self._brush_muted = ctypes.c_void_p()
        self._brush_shadow = ctypes.c_void_p()
        gdiplus.GdipCreateSolidFill(_argb(255, 255, 255, 255), ctypes.byref(self._brush_bg))
        gdiplus.GdipCreateSolidFill(_argb(255, 244, 244, 245), ctypes.byref(self._brush_active))
        gdiplus.GdipCreateSolidFill(_argb(255, 24, 24, 27), ctypes.byref(self._brush_text))
        gdiplus.GdipCreateSolidFill(_argb(255, 148, 155, 166), ctypes.byref(self._brush_muted))
        gdiplus.GdipCreateSolidFill(_argb(16, 0, 0, 0), ctypes.byref(self._brush_shadow))

    def _get_fonts(self, scale: float):
        key = int(round(scale * 20))
        if key not in self._font_cache:
            s = max(0.75, min(3.5, scale))
            f_py = ctypes.c_void_p()
            f_cand = ctypes.c_void_p()
            f_cand_b = ctypes.c_void_p()
            f_idx = ctypes.c_void_p()
            f_meta = ctypes.c_void_p()
            gdiplus.GdipCreateFont(self._family, ctypes.c_float(14.5 * s), FontStyleRegular, UnitPixel, ctypes.byref(f_py))
            gdiplus.GdipCreateFont(self._family, ctypes.c_float(17.5 * s), FontStyleRegular, UnitPixel, ctypes.byref(f_cand))
            gdiplus.GdipCreateFont(self._family, ctypes.c_float(17.5 * s), FontStyleBold, UnitPixel, ctypes.byref(f_cand_b))
            gdiplus.GdipCreateFont(self._family, ctypes.c_float(13.5 * s), FontStyleRegular, UnitPixel, ctypes.byref(f_idx))
            gdiplus.GdipCreateFont(self._family, ctypes.c_float(12.0 * s), FontStyleRegular, UnitPixel, ctypes.byref(f_meta))
            self._font_cache[key] = (f_py, f_cand, f_cand_b, f_idx, f_meta)
        return self._font_cache[key]

    def _create_window(self) -> int:
        hinst = kernel32.GetModuleHandleW(None)
        self._wndproc_ref = WNDPROC(self._wndproc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self.CLASS_NAME
        user32.RegisterClassExW(ctypes.byref(wc))
        ex_style = WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        return user32.CreateWindowExW(ex_style, self.CLASS_NAME, "", WS_POPUP, 0, 0, 10, 10, None, None, hinst, None)

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        if msg == WM_NCHITTEST:
            return HTCLIENT
        if msg == WM_LBUTTONDOWN:
            lx = lparam & 0xFFFF
            ly = (lparam >> 16) & 0xFFFF
            if lx >= 0x8000:
                lx -= 0x10000
            if ly >= 0x8000:
                ly -= 0x10000
            for idx, (x1, y1, x2, y2) in enumerate(self.hit_rects):
                if x1 <= lx <= x2 and y1 <= ly <= y2:
                    self.on_click_candidate(idx)
                    break
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def hide(self) -> None:
        if self._visible:
            user32.ShowWindow(self._hwnd, SW_HIDE)
            self._visible = False
            self.hit_rects = []

    def move_to_caret(self, caret_rect: Tuple[int, int, int]) -> None:
        """Reposition already-visible candidate window smoothly below an updated TSF caret rect."""
        if not self._visible:
            return
        card_w, card_h, pad_shadow = self._last_card_size
        dpi_scale = get_dpi_scale_at(caret_rect[0], caret_rect[2])
        px, py = position_below_caret(caret_rect, card_w, card_h, pad_shadow, dpi_scale)
        user32.SetWindowPos(self._hwnd, HWND_TOPMOST, px, py, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE)

    def show_candidates(
        self,
        pinyin_text: str,
        candidates: List[str],
        active_index: int,
        latency_label: str = "",
        caret_rect: Optional[Tuple[int, int, int]] = None,
    ) -> None:
        if not pinyin_text:
            self.hide()
            return

        rect = caret_rect if caret_rect is not None else get_input_box_caret_rect()
        dpi_scale = get_dpi_scale_at(rect[0], rect[2])
        user_scale = max(0.75, min(2.0, float(self.get_user_scale())))
        s = dpi_scale * user_scale

        f_py, f_cand, f_cand_b, f_idx, f_meta = self._get_fonts(s)

        screen_dc = user32.GetDC(None)
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        scratch_bmp = gdi32.CreateCompatibleBitmap(screen_dc, 1, 1)
        old_scratch = gdi32.SelectObject(mem_dc, scratch_bmp)
        g_meas = ctypes.c_void_p()
        gdiplus.GdipCreateFromHDC(mem_dc, ctypes.byref(g_meas))

        pad_shadow = int(round(9 * dpi_scale))
        pad_x = int(round(14 * s))
        top_h = int(round(34 * s))
        bot_h = int(round(46 * s))
        pill_gap = int(round(7 * s))
        pill_pad_x = int(round(11 * s))
        idx_gap = int(round(6 * s))
        radius = 8.0 * s
        pill_radius = 6.0 * s
        stroke_w = max(1.0, round(dpi_scale))

        py_w, py_h = _measure_text(g_meas, pinyin_text, f_py, self._fmt)
        meta_w, meta_h = _measure_text(g_meas, latency_label, f_meta, self._fmt) if latency_label else (0.0, 0.0)
        header_w = pad_x + py_w + (28 * s + meta_w if latency_label else 0) + pad_x

        cand_widths: List[Tuple[float, float, float, float, float]] = []
        cands_total_w = float(pad_x)
        for i, ctext in enumerate(candidates):
            idx_s = str(i + 1)
            iw, ih = _measure_text(g_meas, idx_s, f_idx, self._fmt)
            fnt = f_cand_b if i == active_index else f_cand
            tw, th = _measure_text(g_meas, ctext, fnt, self._fmt)
            pw = pill_pad_x + iw + idx_gap + tw + pill_pad_x
            cand_widths.append((iw, ih, tw, th, pw))
            cands_total_w += pw + pill_gap
        if candidates:
            cands_total_w -= pill_gap
        else:
            cands_total_w += 90 * s
        cands_total_w += pad_x

        gdiplus.GdipDeleteGraphics(g_meas)
        gdi32.SelectObject(mem_dc, old_scratch)
        gdi32.DeleteObject(scratch_bmp)

        card_w = int(max(240 * s, header_w, cands_total_w))
        card_h = top_h + bot_h
        bmp_w = card_w + pad_shadow * 2
        bmp_h = card_h + pad_shadow * 2
        self._last_card_size = (card_w, card_h, pad_shadow)

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = bmp_w
        bmi.bmiHeader.biHeight = -bmp_h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bits = ctypes.c_void_p()
        hbm = gdi32.CreateDIBSection(screen_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        old_bm = gdi32.SelectObject(mem_dc, hbm)

        g = ctypes.c_void_p()
        gdiplus.GdipCreateFromHDC(mem_dc, ctypes.byref(g))
        gdiplus.GdipSetSmoothingMode(g, SmoothingModeAntiAlias)
        gdiplus.GdipSetTextRenderingHint(g, TextRenderingHintAntiAliasGridFit)
        gdiplus.GdipGraphicsClear(g, 0)

        pen_border = ctypes.c_void_p()
        pen_divider = ctypes.c_void_p()
        gdiplus.GdipCreatePen1(_argb(255, 212, 212, 216), ctypes.c_float(stroke_w), UnitPixel, ctypes.byref(pen_border))
        gdiplus.GdipCreatePen1(_argb(255, 240, 240, 242), ctypes.c_float(max(1.0, stroke_w * 0.8)), UnitPixel, ctypes.byref(pen_divider))

        for offset in (3, 2, 1):
            off = offset * dpi_scale
            sp = _create_round_rect_path(pad_shadow - off + dpi_scale, pad_shadow + off, card_w + (off - dpi_scale) * 2, card_h, radius)
            gdiplus.GdipFillPath(g, self._brush_shadow, sp)
            gdiplus.GdipDeletePath(sp)

        card_path = _create_round_rect_path(pad_shadow, pad_shadow, card_w, card_h, radius)
        gdiplus.GdipFillPath(g, self._brush_bg, card_path)
        gdiplus.GdipDrawPath(g, pen_border, card_path)
        gdiplus.GdipDeletePath(card_path)

        div_y = float(pad_shadow + top_h)
        gdiplus.GdipDrawLine(
            g, pen_divider,
            ctypes.c_float(pad_shadow + stroke_w), ctypes.c_float(div_y),
            ctypes.c_float(pad_shadow + card_w - stroke_w), ctypes.c_float(div_y),
        )

        _draw_text(g, pinyin_text, f_py, self._brush_text, pad_shadow + pad_x, pad_shadow + (top_h - py_h) / 2.0, self._fmt)
        if latency_label:
            _draw_text(g, latency_label, f_meta, self._brush_muted, pad_shadow + card_w - pad_x - meta_w, pad_shadow + (top_h - meta_h) / 2.0, self._fmt)

        self.hit_rects = []
        cur_x = float(pad_shadow + pad_x)
        pill_margin_y = 6.0 * s
        pill_y = float(pad_shadow + top_h) + pill_margin_y
        pill_h = float(bot_h) - pill_margin_y * 2.0

        if not candidates:
            _draw_text(g, "…", f_cand, self._brush_muted, cur_x, pill_y + (pill_h - 17.5 * s) / 2.0, self._fmt)
        else:
            for i, ctext in enumerate(candidates):
                iw, ih, tw, th, pw = cand_widths[i]
                if i == active_index:
                    pp = _create_round_rect_path(cur_x, pill_y, pw, pill_h, pill_radius)
                    gdiplus.GdipFillPath(g, self._brush_active, pp)
                    gdiplus.GdipDrawPath(g, pen_border, pp)
                    gdiplus.GdipDeletePath(pp)
                _draw_text(g, str(i + 1), f_idx, self._brush_muted, cur_x + pill_pad_x, pill_y + (pill_h - ih) / 2.0 + 0.5 * s, self._fmt)
                fnt = f_cand_b if i == active_index else f_cand
                _draw_text(g, ctext, fnt, self._brush_text, cur_x + pill_pad_x + iw + idx_gap, pill_y + (pill_h - th) / 2.0, self._fmt)
                self.hit_rects.append((int(cur_x), int(pill_y), int(cur_x + pw), int(pill_y + pill_h)))
                cur_x += pw + pill_gap

        gdiplus.GdipDeletePen(pen_border)
        gdiplus.GdipDeletePen(pen_divider)
        gdiplus.GdipDeleteGraphics(g)

        px, py = position_below_caret(rect, card_w, card_h, pad_shadow, dpi_scale)

        pt_dst = wintypes.POINT(px, py)
        sz = wintypes.SIZE(bmp_w, bmp_h)
        pt_src = wintypes.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)

        user32.UpdateLayeredWindow(
            self._hwnd, screen_dc, ctypes.byref(pt_dst), ctypes.byref(sz),
            mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(blend), ULW_ALPHA
        )
        if not self._visible:
            user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)
            self._visible = True
        else:
            user32.SetWindowPos(self._hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)

        gdi32.SelectObject(mem_dc, old_bm)
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(None, screen_dc)


class ModeToast:
    """DPI-aware pure-white + gray-border pill anchored cleanly below the active input caret."""

    CLASS_NAME = "MinimalIME_ModeToast"

    def __init__(self, get_user_scale: Optional[Callable[[], float]] = None) -> None:
        init_gdiplus()
        self.get_user_scale = get_user_scale or (lambda: 1.15)
        self._hwnd = self._create_window()
        self._family = ctypes.c_void_p()
        if gdiplus.GdipCreateFontFamilyFromName(ctypes.c_wchar_p("Microsoft YaHei UI"), None, ctypes.byref(self._family)) != 0:
            gdiplus.GdipCreateFontFamilyFromName(ctypes.c_wchar_p("Segoe UI"), None, ctypes.byref(self._family))
        self._fmt = ctypes.c_void_p()
        gdiplus.GdipStringFormatGetGenericTypographic(ctypes.byref(self._fmt))
        self._brush_bg = ctypes.c_void_p()
        self._brush_text = ctypes.c_void_p()
        gdiplus.GdipCreateSolidFill(_argb(250, 255, 255, 255), ctypes.byref(self._brush_bg))
        gdiplus.GdipCreateSolidFill(_argb(255, 24, 24, 27), ctypes.byref(self._brush_text))

    def _create_window(self) -> int:
        hinst = kernel32.GetModuleHandleW(None)
        self._wndproc_ref = WNDPROC(self._wndproc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self.CLASS_NAME
        user32.RegisterClassExW(ctypes.byref(wc))
        return user32.CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
            self.CLASS_NAME, "", WS_POPUP, 0, 0, 10, 10, None, None, hinst, None
        )

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_MOUSEACTIVATE:
            return MA_NOACTIVATE
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def show(self, label: str, caret_rect: Optional[Tuple[int, int, int]] = None) -> None:
        rect = caret_rect if caret_rect is not None else get_input_box_caret_rect()
        dpi_scale = get_dpi_scale_at(rect[0], rect[2])
        s = dpi_scale * max(0.85, min(1.8, float(self.get_user_scale())))
        w = int(round(72 * s))
        h = int(round(36 * s))
        stroke_w = max(1.0, round(dpi_scale))

        screen_dc = user32.GetDC(None)
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bits = ctypes.c_void_p()
        hbm = gdi32.CreateDIBSection(screen_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
        old_bm = gdi32.SelectObject(mem_dc, hbm)

        g = ctypes.c_void_p()
        gdiplus.GdipCreateFromHDC(mem_dc, ctypes.byref(g))
        gdiplus.GdipSetSmoothingMode(g, SmoothingModeAntiAlias)
        gdiplus.GdipSetTextRenderingHint(g, TextRenderingHintAntiAliasGridFit)
        gdiplus.GdipGraphicsClear(g, 0)

        pen = ctypes.c_void_p()
        fnt = ctypes.c_void_p()
        gdiplus.GdipCreatePen1(_argb(255, 212, 212, 216), ctypes.c_float(stroke_w), UnitPixel, ctypes.byref(pen))
        gdiplus.GdipCreateFont(self._family, ctypes.c_float(15.5 * s), FontStyleBold, UnitPixel, ctypes.byref(fnt))

        p = _create_round_rect_path(stroke_w, stroke_w, w - stroke_w * 2, h - stroke_w * 2, 7.0 * s)
        gdiplus.GdipFillPath(g, self._brush_bg, p)
        gdiplus.GdipDrawPath(g, pen, p)
        gdiplus.GdipDeletePath(p)

        tw, th = _measure_text(g, label, fnt, self._fmt)
        _draw_text(g, label, fnt, self._brush_text, (w - tw) / 2.0, (h - th) / 2.0, self._fmt)

        gdiplus.GdipDeleteFont(fnt)
        gdiplus.GdipDeletePen(pen)
        gdiplus.GdipDeleteGraphics(g)

        px, py = position_below_caret(rect, w, h, 0, dpi_scale)
        pt_dst = wintypes.POINT(px, py)
        sz = wintypes.SIZE(w, h)
        pt_src = wintypes.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(self._hwnd, screen_dc, ctypes.byref(pt_dst), ctypes.byref(sz), mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(blend), ULW_ALPHA)
        user32.ShowWindow(self._hwnd, SW_SHOWNOACTIVATE)

        gdi32.SelectObject(mem_dc, old_bm)
        gdi32.DeleteObject(hbm)
        gdi32.DeleteDC(mem_dc)
        user32.ReleaseDC(None, screen_dc)

    def hide(self) -> None:
        user32.ShowWindow(self._hwnd, SW_HIDE)
