"""
System Tray Icon (pure white + gray border) + Minimalist Pure-White Main Control Window.
- Opens cleanly on launch so user can toggle activation, customize DPI scale, candidate count,
  hotkeys, engine mode, and built-in API settings.
- Closing window minimizes to system tray; re-launching MinimalIME brings it back to front.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
import sys
import threading
import winreg
from pathlib import Path
from typing import Callable, Optional

from ime_hook import WM_APP_EXIT, WM_APP_PREVIEW, WM_APP_SET_ACTIVE
from ui_candidate import (
    BITMAPINFO,
    BITMAPINFOHEADER,
    DIB_RGB_COLORS,
    FontStyleBold,
    SmoothingModeAntiAlias,
    TextRenderingHintAntiAliasGridFit,
    UnitPixel,
    _argb,
    _create_round_rect_path,
    _draw_text,
    _measure_text,
    gdi32,
    gdiplus,
    get_dpi_scale_at,
    init_gdiplus,
    user32,
)

shell32 = ctypes.windll.shell32

WM_TRAYICON = 0x8010
WM_LBUTTONUP = 0x0202
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004

MF_STRING = 0x0000
MF_SEPARATOR = 0x0800
MF_CHECKED = 0x0008
MF_UNCHECKED = 0x0000
TPM_RETURNCMD = 0x0100
TPM_RIGHTBUTTON = 0x0002

CMD_OPEN_MAIN = 1000
CMD_TOGGLE_ACTIVE = 1001
CMD_MODE_LOCAL = 1002
CMD_MODE_DICT = 1003
CMD_MODE_API = 1004
CMD_OPEN_SLANG = 1006
CMD_AUTOSTART = 1007
CMD_EXIT = 1008

RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "MinimalIME"


class ICONINFO(ctypes.Structure):
    _fields_ = [
        ("fIcon", wintypes.BOOL),
        ("xHotspot", wintypes.DWORD),
        ("yHotspot", wintypes.DWORD),
        ("hbmMask", wintypes.HBITMAP),
        ("hbmColor", wintypes.HBITMAP),
    ]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
    ]


user32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
user32.CreateIconIndirect.restype = wintypes.HICON
user32.DestroyIcon.argtypes = [wintypes.HICON]
user32.DestroyIcon.restype = wintypes.BOOL
user32.CreatePopupMenu.argtypes = []
user32.CreatePopupMenu.restype = wintypes.HMENU
user32.AppendMenuW.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
user32.AppendMenuW.restype = wintypes.BOOL
user32.TrackPopupMenu.argtypes = [wintypes.HMENU, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND, ctypes.c_void_p]
user32.TrackPopupMenu.restype = wintypes.BOOL
user32.DestroyMenu.argtypes = [wintypes.HMENU]
user32.DestroyMenu.restype = wintypes.BOOL
shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
shell32.Shell_NotifyIconW.restype = wintypes.BOOL


def is_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, RUN_VALUE_NAME)
            return bool(val)
    except Exception:
        return False


def set_autostart(enabled: bool, exe_cmd: str) -> None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, RUN_VALUE_NAME, 0, winreg.REG_SZ, exe_cmd)
            else:
                try:
                    winreg.DeleteValue(key, RUN_VALUE_NAME)
                except FileNotFoundError:
                    pass
    except Exception:
        pass


def get_exe_launch_cmd() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}" --minimized'
    return f'"{sys.executable}" "{Path(__file__).resolve().parent / "main.py"}" --minimized'


def create_badge_icon(label: str, active: bool) -> int:
    init_gdiplus()
    size = 32
    screen_dc = user32.GetDC(None)
    mem_dc = gdi32.CreateCompatibleDC(screen_dc)

    bmi = BITMAPINFO()
    bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bmi.bmiHeader.biWidth = size
    bmi.bmiHeader.biHeight = -size
    bmi.bmiHeader.biPlanes = 1
    bmi.bmiHeader.biBitCount = 32
    bits = ctypes.c_void_p()
    hbm_color = gdi32.CreateDIBSection(screen_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits), None, 0)
    old_bm = gdi32.SelectObject(mem_dc, hbm_color)

    g = ctypes.c_void_p()
    gdiplus.GdipCreateFromHDC(mem_dc, ctypes.byref(g))
    gdiplus.GdipSetSmoothingMode(g, SmoothingModeAntiAlias)
    gdiplus.GdipSetTextRenderingHint(g, TextRenderingHintAntiAliasGridFit)
    gdiplus.GdipGraphicsClear(g, 0)

    bg_brush = ctypes.c_void_p()
    txt_brush = ctypes.c_void_p()
    pen = ctypes.c_void_p()
    bg_argb = _argb(255, 255, 255, 255) if active else _argb(255, 244, 244, 245)
    txt_argb = _argb(255, 24, 24, 27) if active else _argb(255, 130, 130, 140)
    border_argb = _argb(255, 150, 150, 160) if active else _argb(255, 212, 212, 216)

    gdiplus.GdipCreateSolidFill(bg_argb, ctypes.byref(bg_brush))
    gdiplus.GdipCreateSolidFill(txt_argb, ctypes.byref(txt_brush))
    gdiplus.GdipCreatePen1(border_argb, ctypes.c_float(2.0), UnitPixel, ctypes.byref(pen))

    path = _create_round_rect_path(2, 2, size - 4, size - 4, 7.0)
    gdiplus.GdipFillPath(g, bg_brush, path)
    gdiplus.GdipDrawPath(g, pen, path)
    gdiplus.GdipDeletePath(path)

    fam = ctypes.c_void_p()
    if gdiplus.GdipCreateFontFamilyFromName(ctypes.c_wchar_p("Microsoft YaHei UI"), None, ctypes.byref(fam)) != 0:
        gdiplus.GdipCreateFontFamilyFromName(ctypes.c_wchar_p("Segoe UI"), None, ctypes.byref(fam))
    fnt = ctypes.c_void_p()
    fsize = 18.0 if len(label) == 1 else 13.0
    gdiplus.GdipCreateFont(fam, ctypes.c_float(fsize), FontStyleBold, UnitPixel, ctypes.byref(fnt))
    fmt = ctypes.c_void_p()
    gdiplus.GdipStringFormatGetGenericTypographic(ctypes.byref(fmt))

    tw, th = _measure_text(g, label, fnt, fmt)
    _draw_text(g, label, fnt, txt_brush, (size - tw) / 2.0, (size - th) / 2.0 - 0.5, fmt)

    gdiplus.GdipDeleteFont(fnt)
    gdiplus.GdipDeleteFontFamily(fam)
    gdiplus.GdipDeletePen(pen)
    gdiplus.GdipDeleteBrush(bg_brush)
    gdiplus.GdipDeleteBrush(txt_brush)
    gdiplus.GdipDeleteGraphics(g)

    gdi32.SelectObject(mem_dc, old_bm)
    gdi32.DeleteDC(mem_dc)
    user32.ReleaseDC(None, screen_dc)

    hbm_mask = gdi32.CreateBitmap(size, size, 1, 1, None)
    ii = ICONINFO(True, 0, 0, hbm_mask, hbm_color)
    hicon = user32.CreateIconIndirect(ctypes.byref(ii))
    gdi32.DeleteObject(hbm_color)
    gdi32.DeleteObject(hbm_mask)
    return hicon


class TrayManager:
    def __init__(
        self,
        hwnd: int,
        app_root: Path,
        get_service_active: Callable[[], bool],
        get_cn_enabled: Callable[[], bool],
        get_mode: Callable[[], str],
        on_toggle_active: Callable[[], None],
        on_set_mode: Callable[[str], None],
        on_open_main: Callable[[], None],
        on_exit: Callable[[], None],
    ) -> None:
        self.hwnd = hwnd
        self.app_root = app_root
        self.get_service_active = get_service_active
        self.get_cn_enabled = get_cn_enabled
        self.get_mode = get_mode
        self.on_toggle_active = on_toggle_active
        self.on_set_mode = on_set_mode
        self.on_open_main = on_open_main
        self.on_exit = on_exit

        self._icon_cn = create_badge_icon("中", True)
        self._icon_en = create_badge_icon("EN", False)
        self._icon_idle = create_badge_icon("休", False)
        self._added = False

    def add(self) -> None:
        self._update(NIM_ADD)
        self._added = True

    def update(self) -> None:
        if self._added:
            self._update(NIM_MODIFY)

    def remove(self) -> None:
        if self._added:
            nid = NOTIFYICONDATAW()
            nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
            nid.hWnd = self.hwnd
            nid.uID = 1
            shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))
            self._added = False
        user32.DestroyIcon(self._icon_cn)
        user32.DestroyIcon(self._icon_en)
        user32.DestroyIcon(self._icon_idle)

    def _update(self, cmd: int) -> None:
        active = self.get_service_active()
        cn = self.get_cn_enabled()
        mode_map = {"local_qwen3": "Qwen3 本地", "dict_only": "纯词库", "custom_api": "自定义 API"}
        mode_label = mode_map.get(self.get_mode(), self.get_mode())
        if not active:
            icon = self._icon_idle
            state_txt = "待机未启用"
        elif cn:
            icon = self._icon_cn
            state_txt = "已启用 · 中文"
        else:
            icon = self._icon_en
            state_txt = "已启用 · 英文"

        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = icon
        nid.szTip = f"极简输入法 · {state_txt} ({mode_label})"
        shell32.Shell_NotifyIconW(cmd, ctypes.byref(nid))

    def handle_tray_message(self, lparam: int) -> None:
        msg = lparam & 0xFFFF
        if msg in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
            self.on_open_main()
        elif msg == WM_RBUTTONUP:
            self._show_menu()

    def _show_menu(self) -> None:
        menu = user32.CreatePopupMenu()
        active = self.get_service_active()
        mode = self.get_mode()
        autostart = is_autostart_enabled()

        user32.AppendMenuW(menu, MF_STRING, CMD_OPEN_MAIN, "打开极简输入法主界面")
        user32.AppendMenuW(
            menu,
            MF_STRING | (MF_CHECKED if active else MF_UNCHECKED),
            CMD_TOGGLE_ACTIVE,
            "暂停输入法（恢复系统原输入法）" if active else "启用极简输入法",
        )
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if mode == "local_qwen3" else MF_UNCHECKED), CMD_MODE_LOCAL, "引擎：本地 Qwen3 + 100万词库")
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if mode == "dict_only" else MF_UNCHECKED), CMD_MODE_DICT, "引擎：纯词库极速 (0 显存)")
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if mode == "custom_api" else MF_UNCHECKED), CMD_MODE_API, "引擎：自定义 API")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, CMD_OPEN_SLANG, "编辑自定义热词")
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if autostart else MF_UNCHECKED), CMD_AUTOSTART, "开机自动启动（待机）")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, CMD_EXIT, "彻底退出")

        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        cmd = user32.TrackPopupMenu(menu, TPM_RETURNCMD | TPM_RIGHTBUTTON, pt.x, pt.y, 0, self.hwnd, None)
        user32.DestroyMenu(menu)

        if cmd == CMD_OPEN_MAIN:
            self.on_open_main()
        elif cmd == CMD_TOGGLE_ACTIVE:
            self.on_toggle_active()
        elif cmd == CMD_MODE_LOCAL:
            self.on_set_mode("local_qwen3")
        elif cmd == CMD_MODE_DICT:
            self.on_set_mode("dict_only")
        elif cmd == CMD_MODE_API:
            self.on_set_mode("custom_api")
        elif cmd == CMD_OPEN_SLANG:
            slang = self.app_root / "dicts" / "hot_slang.dict.yaml"
            if slang.exists():
                os.startfile(str(slang))
        elif cmd == CMD_AUTOSTART:
            set_autostart(not autostart, get_exe_launch_cmd())
        elif cmd == CMD_EXIT:
            self.on_exit()


class MainDashboard:
    """
    Pure-White (#FFFFFF) + Gray-Border (#D4D4D8) Main Control & Customization Window.
    Runs in its own Tkinter UI thread and communicates safely with the Win32 message thread via PostMessageW.
    """

    def __init__(self, msg_hwnd: int, engine, controller, on_state_sync: Callable[[], None]) -> None:
        self.msg_hwnd = msg_hwnd
        self.engine = engine
        self.controller = controller
        self.on_state_sync = on_state_sync
        self._lock = threading.Lock()
        self._root = None
        self._status_lbl = None
        self._toggle_btn = None
        self._open = False

    def show(self) -> None:
        with self._lock:
            if self._open and self._root is not None:
                try:
                    self._root.after(0, self._bring_to_front)
                    return
                except Exception:
                    pass
            self._open = True
        threading.Thread(target=self._run_ui, daemon=True).start()

    def refresh_status(self) -> None:
        with self._lock:
            root = self._root
        if root is not None:
            try:
                root.after(0, self._update_status_widgets)
            except Exception:
                pass

    def _bring_to_front(self) -> None:
        if self._root is not None:
            self._root.deiconify()
            self._root.lift()
            self._root.focus_force()
            self._update_status_widgets()

    def _update_status_widgets(self) -> None:
        if self._status_lbl is None or self._toggle_btn is None:
            return
        if not self.controller.service_active:
            self._status_lbl.config(text="当前状态：待机未启用（不干扰系统原输入法）", fg="#71717A")
            self._toggle_btn.config(text="启用极简输入法", bg="#18181B", fg="#FFFFFF", activebackground="#27272A", activeforeground="#FFFFFF")
        elif self.controller.enabled:
            self._status_lbl.config(text="当前状态：已启用 · 中文输入中", fg="#18181B")
            self._toggle_btn.config(text="暂停输入法（切回系统原输入法）", bg="#FFFFFF", fg="#18181B", activebackground="#F4F4F5", activeforeground="#18181B")
        else:
            self._status_lbl.config(text="当前状态：已启用 · 英文直出（按 Shift 切中文）", fg="#52525B")
            self._toggle_btn.config(text="暂停输入法（切回系统原输入法）", bg="#FFFFFF", fg="#18181B", activebackground="#F4F4F5", activeforeground="#18181B")

    def _run_ui(self) -> None:
        import tkinter as tk

        try:
            root = tk.Tk()
            with self._lock:
                self._root = root

            dpi_scale = get_dpi_scale_at(100, 100)
            dpi_pct = int(round(dpi_scale * 100))

            root.title("极简输入法 · 控制台与设置")
            root.configure(bg="#FFFFFF")
            win_w = int(540 * max(1.0, min(1.35, dpi_scale * 0.9)))
            win_h = int(680 * max(1.0, min(1.35, dpi_scale * 0.9)))
            root.geometry(f"{win_w}x{win_h}")
            root.minsize(500, 620)

            FONT_T = ("Microsoft YaHei UI", 13, "bold")
            FONT_B = ("Microsoft YaHei UI", 10, "bold")
            FONT_N = ("Microsoft YaHei UI", 9)
            FONT_S = ("Microsoft YaHei UI", 8)

            def make_card(parent):
                outer = tk.Frame(parent, bg="#D4D4D8", padx=1, pady=1)
                inner = tk.Frame(outer, bg="#FFFFFF", padx=14, pady=12)
                inner.pack(fill="both", expand=True)
                return outer, inner

            def make_btn(parent, text, cmd, dark=False):
                box = tk.Frame(parent, bg="#D4D4D8" if not dark else "#18181B", padx=1, pady=1)
                btn = tk.Button(
                    box, text=text, command=cmd,
                    bg="#18181B" if dark else "#FFFFFF",
                    fg="#FFFFFF" if dark else "#18181B",
                    activebackground="#27272A" if dark else "#F4F4F5",
                    activeforeground="#FFFFFF" if dark else "#18181B",
                    relief="flat", font=FONT_N, padx=12, pady=5, cursor="hand2"
                )
                btn.pack(fill="x")
                return box, btn

            wrap = tk.Frame(root, bg="#FFFFFF", padx=22, pady=18)
            wrap.pack(fill="both", expand=True)

            # Header
            hdr = tk.Frame(wrap, bg="#FFFFFF")
            hdr.pack(fill="x", pady=(0, 12))
            tk.Label(hdr, text="极简输入法", bg="#FFFFFF", fg="#18181B", font=FONT_T).pack(side="left")
            tk.Label(
                hdr,
                text=f"词库 {self.engine.word_dict.total_entries // 10000} 万条 · 屏幕缩放 {dpi_pct}%",
                bg="#FFFFFF", fg="#9CA3AF", font=FONT_S
            ).pack(side="right", pady=(4, 0))

            # Card 1: Master Activation Switch (Default Standby!)
            c1_out, c1 = make_card(wrap)
            c1_out.pack(fill="x", pady=(0, 12))
            self._status_lbl = tk.Label(c1, text="", bg="#FFFFFF", fg="#18181B", font=FONT_B)
            self._status_lbl.pack(anchor="w", pady=(0, 8))

            def _toggle_active():
                new_val = 0 if self.controller.service_active else 1
                user32.PostMessageW(self.msg_hwnd, WM_APP_SET_ACTIVE, new_val, 0)

            tbtn_box, self._toggle_btn = make_btn(c1, "启用极简输入法", _toggle_active, dark=True)
            tbtn_box.pack(fill="x", pady=(0, 8))

            hk_row = tk.Frame(c1, bg="#FFFFFF")
            hk_row.pack(fill="x")
            shift_var = tk.BooleanVar(value=bool(self.engine.config.data.get("shift_toggle", True)))
            ctrlsp_var = tk.BooleanVar(value=bool(self.engine.config.data.get("ctrl_space_toggle", True)))
            start_en_var = tk.BooleanVar(value=bool(self.engine.config.data.get("start_enabled", False)))

            for var, lbl in [
                (shift_var, "单击 Shift 切中/英"),
                (ctrlsp_var, "Ctrl+Space 切中/英"),
                (start_en_var, "启动软件时自动启用"),
            ]:
                tk.Checkbutton(
                    hk_row, text=lbl, variable=var, bg="#FFFFFF", fg="#52525B",
                    activebackground="#FFFFFF", selectcolor="#FFFFFF", font=FONT_S
                ).pack(side="left", padx=(0, 10))

            # Card 2: Candidate Box Appearance & Scaling
            c2_out, c2 = make_card(wrap)
            c2_out.pack(fill="x", pady=(0, 12))
            tk.Label(c2, text="候选框缩放与显示（已自动适配系统 DPI 缩放）", bg="#FFFFFF", fg="#18181B", font=FONT_B).pack(anchor="w", pady=(0, 8))

            scale_var = tk.DoubleVar(value=float(self.engine.config.data.get("ui_scale", 1.15)))
            scale_row = tk.Frame(c2, bg="#FFFFFF")
            scale_row.pack(fill="x", pady=(0, 8))
            tk.Label(scale_row, text="大小倍率：", bg="#FFFFFF", fg="#52525B", font=FONT_N).pack(side="left")

            scale_btns = {}

            def _pick_scale(val: float):
                scale_var.set(val)
                self.engine.config.data["ui_scale"] = val
                self.engine.config.save()
                for v, b in scale_btns.items():
                    active_b = abs(v - val) < 0.01
                    b.config(bg="#F4F4F5" if active_b else "#FFFFFF", font=FONT_B if active_b else FONT_S)
                user32.PostMessageW(self.msg_hwnd, WM_APP_PREVIEW, 0, 0)

            for val, txt in [(0.85, "85%"), (1.0, "100%"), (1.15, "115%"), (1.3, "130%"), (1.5, "150%")]:
                b_out, b_in = make_btn(scale_row, txt, lambda v=val: _pick_scale(v))
                b_out.pack(side="left", padx=3)
                scale_btns[val] = b_in
                if abs(val - scale_var.get()) < 0.01:
                    b_in.config(bg="#F4F4F5", font=FONT_B)

            pv_out, _ = make_btn(scale_row, "预览大小", lambda: user32.PostMessageW(self.msg_hwnd, WM_APP_PREVIEW, 0, 0))
            pv_out.pack(side="right")

            disp_row = tk.Frame(c2, bg="#FFFFFF")
            disp_row.pack(fill="x")
            tk.Label(disp_row, text="候选词数量：", bg="#FFFFFF", fg="#52525B", font=FONT_N).pack(side="left")
            topk_var = tk.IntVar(value=int(self.engine.config.data.get("top_k", 6)))
            for n in (5, 6, 7, 8, 9):
                tk.Radiobutton(
                    disp_row, text=str(n), variable=topk_var, value=n,
                    bg="#FFFFFF", fg="#18181B", activebackground="#FFFFFF",
                    selectcolor="#FFFFFF", font=FONT_S
                ).pack(side="left", padx=2)

            lat_var = tk.BooleanVar(value=bool(self.engine.config.data.get("show_latency", True)))
            tk.Checkbutton(
                disp_row, text="显示耗时(ms)", variable=lat_var,
                bg="#FFFFFF", fg="#52525B", activebackground="#FFFFFF",
                selectcolor="#FFFFFF", font=FONT_S
            ).pack(side="right")

            ctx_row = tk.Frame(c2, bg="#FFFFFF")
            ctx_row.pack(fill="x", pady=(6, 0))
            sent_reset_var = tk.BooleanVar(value=bool(self.engine.config.data.get("reset_on_sentence_end", True)))
            tk.Checkbutton(
                ctx_row, text="句号/问号/感叹号后开启新语境（逗号保留语境）", variable=sent_reset_var,
                bg="#FFFFFF", fg="#52525B", activebackground="#FFFFFF",
                selectcolor="#FFFFFF", font=FONT_S
            ).pack(side="left")

            mem_cnt = self.engine.user_memory.total_entries()
            mem_lbl = tk.Label(ctx_row, text=f"个人记忆：{mem_cnt} 词", bg="#FFFFFF", fg="#71717A", font=FONT_S)
            mem_lbl.pack(side="right", padx=(6, 0))

            def _clear_mem():
                self.engine.user_memory.clear()
                self.engine.reload_config()
                mem_lbl.config(text="个人记忆：0 词")

            cm_out, _ = make_btn(ctx_row, "清空记忆", _clear_mem)
            cm_out.pack(side="right")

            # Card 3: Prediction Engine & Built-in API
            c3_out, c3 = make_card(wrap)
            c3_out.pack(fill="x", pady=(0, 12))
            tk.Label(c3, text="预选词预测引擎 / 内置 API", bg="#FFFFFF", fg="#18181B", font=FONT_B).pack(anchor="w", pady=(0, 6))

            mode_var = tk.StringVar(value=self.engine.mode)
            for val, txt in [
                ("local_qwen3", "本地 Qwen3-0.6B-Base + 100万开源词库（推荐，~25ms）"),
                ("dict_only", "纯原生词库极速模式（0 显存，~1ms）"),
                ("custom_api", "自定义 API 接口（OpenAI / llama.cpp 兼容）"),
            ]:
                tk.Radiobutton(
                    c3, text=txt, variable=mode_var, value=val,
                    bg="#FFFFFF", fg="#18181B", activebackground="#FFFFFF",
                    selectcolor="#FFFFFF", font=FONT_S
                ).pack(anchor="w", pady=1)

            def _entry(label: str, default: str, show: str = "") -> tk.Entry:
                r = tk.Frame(c3, bg="#FFFFFF")
                r.pack(fill="x", pady=(5, 0))
                tk.Label(r, text=label, bg="#FFFFFF", fg="#52525B", font=FONT_S, width=10, anchor="w").pack(side="left")
                box = tk.Frame(r, bg="#D4D4D8", padx=1, pady=1)
                box.pack(side="left", fill="x", expand=True)
                e = tk.Entry(box, bg="#FFFFFF", fg="#18181B", relief="flat", font=FONT_S, show=show, insertbackground="#18181B")
                e.insert(0, default)
                e.pack(fill="x", ipady=3, padx=5)
                return e

            url_ent = _entry("API 地址", str(self.engine.config.data.get("custom_api_url", "")))
            key_ent = _entry("API Key", str(self.engine.config.data.get("custom_api_key", "")), show="*")
            mod_ent = _entry("模型名称", str(self.engine.config.data.get("custom_api_model", "")))

            # Card 4: System & Actions
            foot = tk.Frame(wrap, bg="#FFFFFF")
            foot.pack(fill="x", pady=(2, 0))

            autostart_var = tk.BooleanVar(value=is_autostart_enabled())
            tk.Checkbutton(
                foot, text="开机自动启动", variable=autostart_var,
                bg="#FFFFFF", fg="#52525B", activebackground="#FFFFFF",
                selectcolor="#FFFFFF", font=FONT_S
            ).pack(side="left")

            saved_lbl = tk.Label(foot, text="", bg="#FFFFFF", fg="#52525B", font=FONT_S)
            saved_lbl.pack(side="left", padx=(10, 0))

            def _save_all():
                self.engine.config.data["mode"] = mode_var.get()
                self.engine.config.data["ui_scale"] = float(scale_var.get())
                self.engine.config.data["top_k"] = int(topk_var.get())
                self.engine.config.data["show_latency"] = bool(lat_var.get())
                self.engine.config.data["reset_on_sentence_end"] = bool(sent_reset_var.get())
                self.engine.config.data["shift_toggle"] = bool(shift_var.get())
                self.engine.config.data["ctrl_space_toggle"] = bool(ctrlsp_var.get())
                self.engine.config.data["start_enabled"] = bool(start_en_var.get())
                self.engine.config.data["custom_api_url"] = url_ent.get().strip()
                self.engine.config.data["custom_api_key"] = key_ent.get().strip()
                self.engine.config.data["custom_api_model"] = mod_ent.get().strip()
                self.engine.config.save()
                self.engine.reload_config()
                set_autostart(bool(autostart_var.get()), get_exe_launch_cmd())
                self.on_state_sync()
                saved_lbl.config(text="已保存生效")
                root.after(2000, lambda: saved_lbl.config(text=""))

            def _open_slang():
                slang = self.engine.root / "dicts" / "hot_slang.dict.yaml"
                if slang.exists():
                    os.startfile(str(slang))

            def _hide_to_tray():
                root.withdraw()

            def _quit_app():
                root.destroy()
                user32.PostMessageW(self.msg_hwnd, WM_APP_EXIT, 0, 0)

            btn_row = tk.Frame(wrap, bg="#FFFFFF")
            btn_row.pack(fill="x", pady=(12, 0))
            make_btn(btn_row, "编辑热词", _open_slang)[0].pack(side="left")
            make_btn(btn_row, "彻底退出", _quit_app)[0].pack(side="left", padx=(8, 0))
            make_btn(btn_row, "保存设置", _save_all, dark=True)[0].pack(side="right")
            make_btn(btn_row, "最小化到托盘", _hide_to_tray)[0].pack(side="right", padx=(0, 8))

            root.protocol("WM_DELETE_WINDOW", _hide_to_tray)
            self._update_status_widgets()
            root.mainloop()
        finally:
            with self._lock:
                self._root = None
                self._status_lbl = None
                self._toggle_btn = None
                self._open = False
