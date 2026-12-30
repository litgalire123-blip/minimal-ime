"""
Unified Input Method Controller supporting BOTH:
  1. Native Windows TSF COM DLL mode (`MinimalIME_TSF.dll` over Named Pipe — Win+Space system IME!)
  2. Optional Legacy Fallback Hook mode (manual toggle in dashboard if TSF not yet registered)

Includes:
  - Fixed user-draggable pure-white + gray-border candidate popup (hidden when not typing)
  - Personal word frequency & bigram memory recording on every commit
  - Smart sentence-boundary context (keeps after commas, resets after 。？！\\n)
  - Partial commit (`consumed_len`) & native lexicon fallback for long/mistyped pinyin
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

from engine import IMECandidate, IMEEngine, PredictResult
from ui_candidate import CandidateWindow, ModeToast

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
LLKHF_INJECTED = 0x10

VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_CAPITAL = 0x14
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_LEFT = 0x25
VK_RIGHT = 0x27
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5
VK_OEM_1 = 0xBA
VK_OEM_PLUS = 0xBB
VK_OEM_COMMA = 0xBC
VK_OEM_MINUS = 0xBD
VK_OEM_PERIOD = 0xBE
VK_OEM_2 = 0xBF
VK_OEM_4 = 0xDB
VK_OEM_6 = 0xDD
VK_OEM_7 = 0xDE

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WM_APP_ACTION = 0x8001
WM_APP_PREDICT_DONE = 0x8002
WM_APP_HIDE_TOAST = 0x8003
WM_APP_SHOW_MAIN = 0x8004
WM_APP_PREVIEW = 0x8005
WM_APP_HIDE_PREVIEW = 0x8006
WM_APP_SET_ACTIVE = 0x8007
WM_APP_EXIT = 0x8008
WM_APP_TSF_UI = 0x8009

HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_void_p),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [("ki", KEYBDINPUT), ("_pad", ctypes.c_byte * 32)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUT_UNION)]


user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
user32.SendInput.restype = wintypes.UINT
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
user32.GetKeyState.argtypes = [ctypes.c_int]
user32.GetKeyState.restype = ctypes.c_short


def send_unicode_text(text: str) -> None:
    if not text:
        return
    utf16 = text.encode("utf-16-le")
    code_units = [int.from_bytes(utf16[i : i + 2], "little") for i in range(0, len(utf16), 2)]
    inputs = (INPUT * (len(code_units) * 2))()
    idx = 0
    for cu in code_units:
        inputs[idx].type = INPUT_KEYBOARD
        inputs[idx].u.ki = KEYBDINPUT(0, cu, KEYEVENTF_UNICODE, 0, None)
        idx += 1
        inputs[idx].type = INPUT_KEYBOARD
        inputs[idx].u.ki = KEYBDINPUT(0, cu, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP, 0, None)
        idx += 1
    user32.SendInput(len(inputs), inputs, ctypes.sizeof(INPUT))


def send_vk_tap(vk: int) -> None:
    """Send a synthetic virtual key press (used to trigger TSF commit when user clicks a candidate)."""
    inputs = (INPUT * 2)()
    inputs[0].type = INPUT_KEYBOARD
    inputs[0].u.ki = KEYBDINPUT(vk, 0, 0, 0, None)
    inputs[1].type = INPUT_KEYBOARD
    inputs[1].u.ki = KEYBDINPUT(vk, 0, KEYEVENTF_KEYUP, 0, None)
    user32.SendInput(2, inputs, ctypes.sizeof(INPUT))


def _is_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


def _caps_lock_on() -> bool:
    return bool(user32.GetKeyState(VK_CAPITAL) & 0x0001)


def _strip_consumed_pinyin(buf: str, consumed_alpha: int) -> str:
    if consumed_alpha <= 0:
        return ""
    rem_alpha = consumed_alpha
    idx = 0
    n = len(buf)
    while idx < n and rem_alpha > 0:
        if buf[idx] != "'":
            rem_alpha -= 1
        idx += 1
    while idx < n and buf[idx] == "'":
        idx += 1
    return buf[idx:]


class IMEController:
    def __init__(
        self,
        msg_hwnd: int,
        engine: IMEEngine,
        on_state_changed: Callable[[], None],
    ) -> None:
        self.msg_hwnd = msg_hwnd
        self.engine = engine
        self.on_state_changed = on_state_changed

        # Legacy global hook state (OFF by default — TSF handles Win+Space natively!)
        self.service_active: bool = False
        self.enabled: bool = True
        # Tracks whether the current composition originated from native Windows TSF DLL
        self.tsf_active_session: bool = False

        self._state_lock = threading.Lock()
        self.pinyin_buf: str = ""
        self.candidates: List[IMECandidate] = []
        self.active_index: int = 0
        self.seg_display: str = ""
        self.caret_rect: Optional[Tuple[int, int, int]] = None

        self._contexts: Dict[int, str] = {}
        self._last_fg_hwnd: int = 0
        self._shift_down_only: bool = False
        self._quote_toggle: bool = False

        self._seq: int = 0
        self._pending_lock = threading.Lock()
        self._pending_actions: List[Tuple[str, object]] = []
        self._latest_result: Optional[Tuple[int, PredictResult]] = None
        self._tsf_ui_payload: Optional[Tuple[str, List[str], int, str, Optional[Tuple[int, int, int]]]] = None
        self._tsf_caret_move: Optional[Tuple[int, int, int]] = None
        self._debounce_timer: Optional[threading.Timer] = None
        self._toast_timer: Optional[threading.Timer] = None
        self._preview_timer: Optional[threading.Timer] = None

        get_scale = lambda: float(self.engine.config.data.get("ui_scale", 1.15))
        self.cand_win = CandidateWindow(
            on_click_candidate=self._on_click_candidate,
            get_user_scale=get_scale,
        )
        self.toast = ModeToast(get_user_scale=get_scale)
        self._hook_handle: Optional[int] = None
        self._hook_proc_ref: Optional[HOOKPROC] = None

        if bool(engine.config.data.get("start_enabled", False)):
            self.set_service_active(True, show_toast=False)

    # ------------------------------------------------------------------
    # Native Windows TSF Pipe Handler (called from TSFPipeServer thread)
    # ------------------------------------------------------------------
    def handle_tsf_request(self, req: Dict[str, Any]) -> Dict[str, Any]:
        op = req.get("op", "")
        hwnd = int(req.get("hwnd", 0))

        if op == "caret":
            cx = int(req.get("x", 0))
            ct = int(req.get("top", 0))
            cb = int(req.get("bottom", 0))
            if cb > ct or cx > 0:
                with self._state_lock:
                    self.caret_rect = (cx, ct, cb)
                with self._pending_lock:
                    self._tsf_caret_move = (cx, ct, cb)
                user32.PostMessageW(self.msg_hwnd, WM_APP_TSF_UI, 0, 0)
            return {"action": "noop"}

        if op in ("deactivate", "blur", "cancel"):
            with self._state_lock:
                self._cancel_state_locked()
                self.caret_rect = None
                self.tsf_active_session = False
            self._post_tsf_ui("", [], 0, "")
            return {"action": "cancel"}

        if op == "mode":
            cn = bool(req.get("cn", True))
            with self._state_lock:
                if not cn:
                    self._cancel_state_locked()
            self._post_tsf_ui("", [], 0, "")
            self._show_mode_toast_async("中" if cn else "EN")
            return {"action": "noop"}

        if op == "backspace_ctx":
            self._backspace_context(hwnd)
            return {"action": "noop"}

        if op != "key":
            return {"action": "noop"}

        vk = int(req.get("vk", 0))
        shift = bool(req.get("shift", False))

        with self._state_lock:
            self.tsf_active_session = True
            if "cx" in req and "ct" in req and "cb" in req:
                self.caret_rect = (int(req["cx"]), int(req["ct"]), int(req["cb"]))
            if hwnd and hwnd != self._last_fg_hwnd:
                self._cancel_state_locked()
                self._last_fg_hwnd = hwnd

            composing = bool(self.pinyin_buf)

            # 1. Letters a-z
            if 0x41 <= vk <= 0x5A and not shift:
                if len(self.pinyin_buf) < 40:
                    self.pinyin_buf += chr(vk + 32)
                return self._tsf_predict_and_reply_locked(hwnd)

            # 2. Keys while composing
            if composing:
                if vk == VK_BACK:
                    self.pinyin_buf = self.pinyin_buf[:-1]
                    if not self.pinyin_buf:
                        self._cancel_state_locked()
                        self._post_tsf_ui("", [], 0, "")
                        return {"action": "cancel"}
                    return self._tsf_predict_and_reply_locked(hwnd)

                if vk == VK_ESCAPE:
                    self._cancel_state_locked()
                    self._post_tsf_ui("", [], 0, "")
                    return {"action": "cancel"}

                if vk == VK_RETURN:
                    raw = self.pinyin_buf
                    self._cancel_state_locked()
                    self._post_tsf_ui("", [], 0, "")
                    self._append_context(raw, hwnd)
                    return {"action": "commit", "text": raw, "remain": ""}

                if vk == VK_SPACE:
                    return self._tsf_commit_index_locked(self.active_index, hwnd)

                if 0x31 <= vk <= 0x39 and not shift:
                    idx = vk - 0x31
                    if idx < len(self.candidates):
                        return self._tsf_commit_index_locked(idx, hwnd)
                    return {"action": "noop"}

                if vk == VK_RIGHT or vk == VK_TAB or (vk == VK_OEM_PLUS and not shift):
                    if self.candidates:
                        self.active_index = (self.active_index + 1) % len(self.candidates)
                        self._post_tsf_ui(self.seg_display or self.pinyin_buf, [c.text for c in self.candidates], self.active_index, "")
                    return {"action": "noop"}

                if vk == VK_LEFT or (vk == VK_OEM_MINUS and not shift):
                    if self.candidates:
                        self.active_index = (self.active_index - 1) % len(self.candidates)
                        self._post_tsf_ui(self.seg_display or self.pinyin_buf, [c.text for c in self.candidates], self.active_index, "")
                    return {"action": "noop"}

                if vk == VK_OEM_7 and not shift:
                    self.pinyin_buf += "'"
                    return self._tsf_predict_and_reply_locked(hwnd)

            # 3. Smart Chinese punctuation
            punct = self._map_chinese_punct(vk, shift)
            if punct is not None:
                if composing:
                    return self._tsf_commit_index_locked(self.active_index, hwnd, extra_suffix=punct)
                self._append_context(punct, hwnd)
                return {"action": "commit", "text": punct, "remain": ""}

        return {"action": "pass"}

    def _tsf_predict_and_reply_locked(self, hwnd: int) -> Dict[str, Any]:
        ctx = self._contexts.get(hwnd, "")
        fast = self.engine.predict_fast_dict_only(self.pinyin_buf, context=ctx)
        self.candidates = fast.candidates
        self.active_index = 0
        self.seg_display = fast.seg_display or self.pinyin_buf

        show_lat = bool(self.engine.config.data.get("show_latency", True))
        lat_lbl = self._format_latency(fast.latency_ms) if self.engine.mode == "dict_only" else ("…" if show_lat else "")
        self._post_tsf_ui(self.seg_display, [c.text for c in self.candidates], self.active_index, lat_lbl)

        if self.engine.mode != "dict_only":
            self._schedule_bg_predict_locked(ctx, self.pinyin_buf)
        return {"action": "compose", "text": self.seg_display}

    def _tsf_commit_index_locked(self, idx: int, hwnd: int, extra_suffix: str = "") -> Dict[str, Any]:
        py_snapshot = self.pinyin_buf
        py_alpha_len = len(py_snapshot.replace("'", ""))
        if 0 <= idx < len(self.candidates):
            cand = self.candidates[idx]
            text = cand.text
            consumed = cand.consumed_len if cand.consumed_len > 0 else py_alpha_len
        else:
            text = py_snapshot
            consumed = py_alpha_len

        consumed_py = py_snapshot[: len(py_snapshot) - len(_strip_consumed_pinyin(py_snapshot, consumed))] if consumed < py_alpha_len else py_snapshot
        remaining = _strip_consumed_pinyin(py_snapshot, consumed) if not extra_suffix else ""
        prev_ctx = self._contexts.get(hwnd, "")

        # Record personal frequency memory!
        if text and consumed_py and text != consumed_py:
            self.engine.record_user_commit(consumed_py, text, prev_ctx)

        final_text = text + extra_suffix
        self._append_context(final_text, hwnd)

        if remaining:
            self.pinyin_buf = remaining
            self.candidates = []
            self.active_index = 0
            rep = self._tsf_predict_and_reply_locked(hwnd)
            return {"action": "commit", "text": final_text, "remain": rep.get("text", remaining)}

        self._cancel_state_locked()
        self._post_tsf_ui("", [], 0, "")
        return {"action": "commit", "text": final_text, "remain": ""}

    def _post_tsf_ui(self, py_text: str, cands: List[str], active_idx: int, lat_lbl: str) -> None:
        crect = self.caret_rect
        with self._pending_lock:
            self._tsf_ui_payload = (py_text, cands, active_idx, lat_lbl, crect)
        user32.PostMessageW(self.msg_hwnd, WM_APP_TSF_UI, 0, 0)

    def handle_tsf_ui_update(self) -> None:
        with self._pending_lock:
            payload = self._tsf_ui_payload
            self._tsf_ui_payload = None
            move_rect = self._tsf_caret_move
            self._tsf_caret_move = None
        if payload is not None:
            py_text, cands, active_idx, lat_lbl, crect = payload
            if not py_text:
                self.cand_win.hide()
            else:
                self.cand_win.show_candidates(py_text, cands, active_idx, latency_label=lat_lbl, caret_rect=move_rect or crect)
        elif move_rect is not None:
            self.cand_win.move_to_caret(move_rect)

    # ------------------------------------------------------------------
    # Legacy Global Hook Mode (optional fallback)
    # ------------------------------------------------------------------
    def set_service_active(self, active: bool, show_toast: bool = True) -> None:
        if self.service_active == active:
            return
        if active:
            self._hook_proc_ref = HOOKPROC(self._ll_keyboard_proc)
            self._hook_handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._hook_proc_ref, None, 0)
            if not self._hook_handle:
                return
            self.service_active = True
            self.enabled = True
            if show_toast:
                self._show_mode_toast("中")
        else:
            self._cancel_composition()
            if self._hook_handle:
                user32.UnhookWindowsHookEx(self._hook_handle)
                self._hook_handle = None
            self.service_active = False
            if show_toast:
                self._show_mode_toast("暂停")
        self.on_state_changed()

    def uninstall_hook(self) -> None:
        self._cancel_composition()
        if self._hook_handle:
            user32.UnhookWindowsHookEx(self._hook_handle)
            self._hook_handle = None
        self.service_active = False
        self.cand_win.hide()
        self.toast.hide()

    def _enqueue(self, action: str, payload: object = None) -> None:
        with self._pending_lock:
            self._pending_actions.append((action, payload))
        user32.PostMessageW(self.msg_hwnd, WM_APP_ACTION, 0, 0)

    def _on_click_candidate(self, idx: int) -> None:
        if not self.pinyin_buf:
            self.cand_win.hide()
            return
        if self.tsf_active_session and not self.service_active:
            # Trigger native TSF commit via digit key tap (1-9)
            if 0 <= idx < 9:
                send_vk_tap(0x31 + idx)
        else:
            self._commit_index(idx)

    def set_enabled(self, enabled: bool, show_toast: bool = True) -> None:
        if not self.service_active:
            if enabled:
                self.set_service_active(True, show_toast=show_toast)
            return
        if self.enabled == enabled:
            return
        self.enabled = enabled
        if not enabled:
            self._cancel_composition()
        self.on_state_changed()
        if show_toast:
            self._show_mode_toast("中" if self.enabled else "EN")

    def toggle_cn_en(self) -> None:
        if not self.service_active:
            self.set_service_active(True, show_toast=True)
        else:
            self.set_enabled(not self.enabled, show_toast=True)

    def show_preview(self) -> None:
        if self.pinyin_buf:
            return
        top_k = int(self.engine.config.data.get("top_k", 6))
        sample = ["方案", "反感", "显眼包", "草台班子", "松弛感", "情绪价值", "输入法", "火锅", "巧克力"][:top_k]
        show_lat = bool(self.engine.config.data.get("show_latency", True))
        self.cand_win.show_candidates(
            "fang an",
            sample,
            0,
            latency_label="22ms · 跟随输入框下方" if show_lat else "",
        )
        if self._preview_timer is not None:
            self._preview_timer.cancel()
        self._preview_timer = threading.Timer(
            3.5, lambda: user32.PostMessageW(self.msg_hwnd, WM_APP_HIDE_PREVIEW, 0, 0)
        )
        self._preview_timer.daemon = True
        self._preview_timer.start()

    def handle_hide_preview(self) -> None:
        if not self.pinyin_buf:
            self.cand_win.hide()

    def _show_mode_toast_async(self, label: str) -> None:
        self._enqueue("toast", label)

    def _show_mode_toast(self, label: str) -> None:
        self.toast.show(label)
        if self._toast_timer is not None:
            self._toast_timer.cancel()
        self._toast_timer = threading.Timer(
            0.75, lambda: user32.PostMessageW(self.msg_hwnd, WM_APP_HIDE_TOAST, 0, 0)
        )
        self._toast_timer.daemon = True
        self._toast_timer.start()

    def handle_hide_toast(self) -> None:
        self.toast.hide()

    def _get_current_context(self, hwnd: int = 0) -> str:
        fg = hwnd or user32.GetForegroundWindow()
        if fg != self._last_fg_hwnd:
            self._last_fg_hwnd = fg
        return self._contexts.get(fg, "")

    def _append_context(self, text: str, hwnd: int = 0) -> None:
        fg = hwnd or user32.GetForegroundWindow()
        self._last_fg_hwnd = fg
        prev = self._contexts.get(fg, "")
        updated = (prev + text)[-120:]
        self._contexts[fg] = updated
        if len(self._contexts) > 32:
            oldest = next(iter(self._contexts))
            if oldest != fg:
                del self._contexts[oldest]
        self.engine.prefetch_async(updated)

    def _backspace_context(self, hwnd: int = 0) -> None:
        fg = hwnd or user32.GetForegroundWindow()
        prev = self._contexts.get(fg, "")
        if prev:
            self._contexts[fg] = prev[:-1]

    def _cancel_state_locked(self) -> None:
        self._seq += 1
        if self._debounce_timer is not None:
            self._debounce_timer.cancel()
            self._debounce_timer = None
        self.pinyin_buf = ""
        self.candidates = []
        self.active_index = 0
        self.seg_display = ""

    def _cancel_composition(self) -> None:
        with self._state_lock:
            self._cancel_state_locked()
        self.cand_win.hide()

    def _commit_index(self, idx: int, extra_suffix: str = "") -> None:
        py_snapshot = self.pinyin_buf
        py_alpha_len = len(py_snapshot.replace("'", ""))
        if 0 <= idx < len(self.candidates):
            cand = self.candidates[idx]
            text = cand.text
            consumed = cand.consumed_len if cand.consumed_len > 0 else py_alpha_len
        else:
            text = py_snapshot
            consumed = py_alpha_len

        consumed_py = py_snapshot[: len(py_snapshot) - len(_strip_consumed_pinyin(py_snapshot, consumed))] if consumed < py_alpha_len else py_snapshot
        remaining = _strip_consumed_pinyin(py_snapshot, consumed) if not extra_suffix else ""
        prev_ctx = self._get_current_context()
        if text and consumed_py and text != consumed_py:
            self.engine.record_user_commit(consumed_py, text, prev_ctx)

        final_text = text + extra_suffix
        if remaining:
            with self._state_lock:
                self._seq += 1
                if self._debounce_timer is not None:
                    self._debounce_timer.cancel()
                    self._debounce_timer = None
            if final_text:
                send_unicode_text(final_text)
                self._append_context(final_text)
            self.pinyin_buf = remaining
            self.candidates = []
            self.active_index = 0
            self._trigger_predict()
        else:
            self._cancel_composition()
            if final_text:
                send_unicode_text(final_text)
                self._append_context(final_text)

    def _commit_raw(self) -> None:
        raw = self.pinyin_buf
        self._cancel_composition()
        if raw:
            send_unicode_text(raw)
            self._append_context(raw)

    def _format_latency(self, ms: float) -> str:
        if not bool(self.engine.config.data.get("show_latency", True)):
            return ""
        return f"{ms:.0f}ms"

    def _schedule_bg_predict_locked(self, my_ctx: str, my_py: str) -> None:
        self._seq += 1
        my_seq = self._seq
        if self._debounce_timer is not None:
            self._debounce_timer.cancel()

        def _run_bg() -> None:
            if my_seq != self._seq:
                return
            res = self.engine.predict(my_ctx, my_py)
            if my_seq != self._seq:
                return
            with self._pending_lock:
                self._latest_result = (my_seq, res)
            user32.PostMessageW(self.msg_hwnd, WM_APP_PREDICT_DONE, 0, 0)

        self._debounce_timer = threading.Timer(0.02, _run_bg)
        self._debounce_timer.daemon = True
        self._debounce_timer.start()

    def _trigger_predict(self) -> None:
        if not self.pinyin_buf:
            self._cancel_composition()
            return
        ctx = self._get_current_context()
        fast = self.engine.predict_fast_dict_only(self.pinyin_buf, context=ctx)
        if fast.candidates:
            self.candidates = fast.candidates
            self.active_index = 0
        self.seg_display = fast.seg_display or self.pinyin_buf
        show_lat = bool(self.engine.config.data.get("show_latency", True))
        lat_lbl = self._format_latency(fast.latency_ms) if self.engine.mode == "dict_only" else ("…" if show_lat else "")
        self.cand_win.show_candidates(
            self.seg_display,
            [c.text for c in self.candidates],
            self.active_index,
            latency_label=lat_lbl,
        )
        if self.engine.mode == "dict_only":
            return
        with self._state_lock:
            self._schedule_bg_predict_locked(ctx, self.pinyin_buf)

    def handle_predict_done(self) -> None:
        with self._pending_lock:
            item = self._latest_result
            self._latest_result = None
        if item is None:
            return
        seq, res = item
        with self._state_lock:
            if seq != self._seq or not self.pinyin_buf:
                return
            if res.candidates:
                self.candidates = res.candidates
                self.active_index = 0
            self.seg_display = res.seg_display or self.pinyin_buf
            cands_txt = [c.text for c in self.candidates]
            seg_d = self.seg_display
            aidx = self.active_index
            crect = self.caret_rect
        self.cand_win.show_candidates(seg_d, cands_txt, aidx, latency_label=self._format_latency(res.latency_ms), caret_rect=crect)

    def handle_actions(self) -> None:
        with self._pending_lock:
            batch = list(self._pending_actions)
            self._pending_actions.clear()
        for action, payload in batch:
            if action == "toast":
                self._show_mode_toast(str(payload))
            elif action == "toggle":
                self.toggle_cn_en()
            elif action == "char":
                fg = user32.GetForegroundWindow()
                if fg != self._last_fg_hwnd:
                    self._cancel_composition()
                    self._last_fg_hwnd = fg
                if len(self.pinyin_buf) < 40:
                    self.pinyin_buf += str(payload)
                    self._trigger_predict()
            elif action == "backspace":
                if self.pinyin_buf:
                    self.pinyin_buf = self.pinyin_buf[:-1]
                    if self.pinyin_buf:
                        self._trigger_predict()
                    else:
                        self._cancel_composition()
            elif action == "backspace_ctx":
                self._backspace_context()
            elif action == "commit":
                self._commit_index(int(payload))
            elif action == "commit_active":
                self._commit_index(self.active_index)
            elif action == "commit_raw":
                self._commit_raw()
            elif action == "cancel":
                self._cancel_composition()
            elif action == "move":
                if self.candidates:
                    delta = int(payload)
                    self.active_index = (self.active_index + delta) % len(self.candidates)
                    self.cand_win.show_candidates(
                        self.seg_display or self.pinyin_buf,
                        [c.text for c in self.candidates],
                        self.active_index,
                    )
            elif action == "punct":
                pchar = str(payload)
                if self.pinyin_buf:
                    self._commit_index(self.active_index, extra_suffix=pchar)
                else:
                    send_unicode_text(pchar)
                    self._append_context(pchar)

    def _map_chinese_punct(self, vk: int, shift: bool) -> Optional[str]:
        if not shift:
            if vk == VK_OEM_COMMA:
                return "，"
            if vk == VK_OEM_PERIOD:
                return "。"
            if vk == VK_OEM_1:
                return "；"
            if vk == VK_OEM_4:
                return "【"
            if vk == VK_OEM_6:
                return "】"
        else:
            if vk == 0x31:
                return "！"
            if vk == 0x39:
                return "（"
            if vk == 0x30:
                return "）"
            if vk == VK_OEM_1:
                return "："
            if vk == VK_OEM_2:
                return "？"
            if vk == VK_OEM_COMMA:
                return "《"
            if vk == VK_OEM_PERIOD:
                return "》"
            if vk == VK_OEM_7:
                self._quote_toggle = not self._quote_toggle
                return "“" if self._quote_toggle else "”"
        return None

    def _ll_keyboard_proc(self, nCode: int, wParam: int, lParam: int) -> int:
        if nCode < 0 or not self.service_active:
            return user32.CallNextHookEx(self._hook_handle, nCode, wParam, lParam)
        kb = ctypes.cast(lParam, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        if kb.flags & LLKHF_INJECTED:
            return user32.CallNextHookEx(self._hook_handle, nCode, wParam, lParam)

        vk = kb.vkCode
        is_down = wParam in (WM_KEYDOWN, WM_SYSKEYDOWN)
        is_up = wParam in (WM_KEYUP, WM_SYSKEYUP)

        if vk in (VK_LSHIFT, VK_RSHIFT, VK_SHIFT):
            if bool(self.engine.config.data.get("shift_toggle", True)):
                if is_down:
                    if not _is_down(VK_CONTROL) and not _is_down(VK_MENU) and not _is_down(VK_LWIN) and not _is_down(VK_RWIN):
                        self._shift_down_only = True
                elif is_up:
                    if self._shift_down_only:
                        self._shift_down_only = False
                        self._enqueue("toggle")
            return user32.CallNextHookEx(self._hook_handle, nCode, wParam, lParam)

        if is_down:
            self._shift_down_only = False

        ctrl = _is_down(VK_CONTROL) or _is_down(VK_LCONTROL) or _is_down(VK_RCONTROL)
        alt = _is_down(VK_MENU) or _is_down(VK_LMENU) or _is_down(VK_RMENU)
        win = _is_down(VK_LWIN) or _is_down(VK_RWIN)
        shift = _is_down(VK_SHIFT) or _is_down(VK_LSHIFT) or _is_down(VK_RSHIFT)

        if is_down and ctrl and not alt and not win and vk == VK_SPACE:
            if bool(self.engine.config.data.get("ctrl_space_toggle", True)):
                self._enqueue("toggle")
                return 1

        if ctrl or alt or win:
            if is_down and self.pinyin_buf:
                self._enqueue("cancel")
            return user32.CallNextHookEx(self._hook_handle, nCode, wParam, lParam)

        if not self.enabled or not is_down:
            return user32.CallNextHookEx(self._hook_handle, nCode, wParam, lParam)

        composing = bool(self.pinyin_buf)
        if 0x41 <= vk <= 0x5A and not shift and not _caps_lock_on():
            self._enqueue("char", chr(vk + 32))
            return 1

        if composing:
            if vk == VK_BACK:
                self._enqueue("backspace")
                return 1
            if vk == VK_SPACE:
                self._enqueue("commit_active")
                return 1
            if vk == VK_RETURN:
                self._enqueue("commit_raw")
                return 1
            if vk == VK_ESCAPE:
                self._enqueue("cancel")
                return 1
            if vk == VK_RIGHT or vk == VK_TAB or (vk == VK_OEM_PLUS and not shift):
                self._enqueue("move", 1)
                return 1
            if vk == VK_LEFT or (vk == VK_OEM_MINUS and not shift):
                self._enqueue("move", -1)
                return 1
            if 0x31 <= vk <= 0x39 and not shift:
                idx = vk - 0x31
                if idx < len(self.candidates):
                    self._enqueue("commit", idx)
                    return 1
            if vk == VK_OEM_7 and not shift:
                self._enqueue("char", "'")
                return 1
        else:
            if vk == VK_BACK:
                self._enqueue("backspace_ctx")
                return user32.CallNextHookEx(self._hook_handle, nCode, wParam, lParam)

        punct = self._map_chinese_punct(vk, shift)
        if punct is not None:
            self._enqueue("punct", punct)
            return 1

        return user32.CallNextHookEx(self._hook_handle, nCode, wParam, lParam)
