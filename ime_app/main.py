"""
MinimalIME — Standalone Native Windows Input Method Software.
- Starts cleanly into its minimalist pure-white + gray-border control window (standby by default).
- Re-launching MinimalIME while already running brings the existing control window to the foreground.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from engine import APP_ROOT, IMEEngine
from ime_hook import (
    IMEController,
    WM_APP_ACTION,
    WM_APP_EXIT,
    WM_APP_HIDE_PREVIEW,
    WM_APP_HIDE_TOAST,
    WM_APP_PREDICT_DONE,
    WM_APP_PREVIEW,
    WM_APP_SET_ACTIVE,
    WM_APP_SHOW_MAIN,
    WM_APP_TSF_UI,
)
from tray_settings import MainDashboard, TrayManager, WM_TRAYICON
from tsf_bridge import TSFPipeServer
from ui_candidate import WNDCLASSEXW, WNDPROC, init_gdiplus, shutdown_gdiplus, user32, kernel32

WM_DESTROY = 0x0002
ERROR_ALREADY_EXISTS = 183


class MinimalIMEApp:
    CLASS_NAME = "MinimalIME_MessageHost"

    def __init__(self) -> None:
        init_gdiplus()
        self.engine = IMEEngine(APP_ROOT)
        self.hwnd = self._create_message_window()
        self.controller = IMEController(
            msg_hwnd=self.hwnd,
            engine=self.engine,
            on_state_changed=self._on_state_changed,
        )
        self.dashboard = MainDashboard(
            msg_hwnd=self.hwnd,
            engine=self.engine,
            controller=self.controller,
            on_state_sync=self._on_state_changed,
        )
        self.tray = TrayManager(
            hwnd=self.hwnd,
            app_root=APP_ROOT,
            get_service_active=lambda: self.controller.service_active,
            get_cn_enabled=lambda: self.controller.enabled,
            get_mode=lambda: self.engine.mode,
            on_toggle_active=lambda: self.controller.set_service_active(not self.controller.service_active, show_toast=True),
            on_set_mode=self._on_set_mode,
            on_open_main=self.dashboard.show,
            on_exit=self._on_exit,
        )
        self.tsf_pipe = TSFPipeServer(handler=self.controller.handle_tsf_request)

    def _create_message_window(self) -> int:
        hinst = kernel32.GetModuleHandleW(None)
        self._wndproc_ref = WNDPROC(self._wndproc)
        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = self.CLASS_NAME
        user32.RegisterClassExW(ctypes.byref(wc))
        return user32.CreateWindowExW(0, self.CLASS_NAME, "MinimalIME", 0, 0, 0, 0, 0, None, None, hinst, None)

    def _on_state_changed(self) -> None:
        self.tray.update()
        self.dashboard.refresh_status()

    def _on_set_mode(self, mode: str) -> None:
        self.engine.set_mode(mode)
        self._on_state_changed()

    def _on_exit(self) -> None:
        user32.DestroyWindow(self.hwnd)

    def _wndproc(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int:
        if msg == WM_APP_ACTION:
            self.controller.handle_actions()
            return 0
        if msg == WM_APP_PREDICT_DONE:
            self.controller.handle_predict_done()
            return 0
        if msg == WM_APP_HIDE_TOAST:
            self.controller.handle_hide_toast()
            return 0
        if msg == WM_APP_SHOW_MAIN:
            self.dashboard.show()
            return 0
        if msg == WM_APP_PREVIEW:
            self.controller.show_preview()
            return 0
        if msg == WM_APP_HIDE_PREVIEW:
            self.controller.handle_hide_preview()
            return 0
        if msg == WM_APP_SET_ACTIVE:
            self.controller.set_service_active(bool(wparam), show_toast=True)
            return 0
        if msg == WM_APP_TSF_UI:
            self.controller.handle_tsf_ui_update()
            return 0
        if msg == WM_APP_EXIT:
            self._on_exit()
            return 0
        if msg == WM_TRAYICON:
            self.tray.handle_tray_message(lparam)
            return 0
        if msg == WM_DESTROY:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def run(self, show_main_on_start: bool = True) -> None:
        self.tray.add()
        self.tsf_pipe.start()
        if show_main_on_start:
            self.dashboard.show()
        msg = wintypes.MSG()
        try:
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            self.tsf_pipe.stop()
            self.controller.uninstall_hook()
            self.tray.remove()
            self.engine.shutdown()
            shutdown_gdiplus()


def main() -> None:
    mutex = kernel32.CreateMutexW(None, False, "Local\\MinimalIME_SingleInstance_Mutex_v1")
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        # Bring existing instance's main control window to the front!
        existing = user32.FindWindowW(MinimalIMEApp.CLASS_NAME, "MinimalIME")
        if existing:
            user32.PostMessageW(existing, WM_APP_SHOW_MAIN, 0, 0)
        return
    try:
        silent = "--minimized" in sys.argv
        app = MinimalIMEApp()
        app.run(show_main_on_start=not silent)
    finally:
        if mutex:
            kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    main()
