r"""
Win32 Named Pipe IPC Server (`\\.\pipe\MinimalIME_TSF_v1`) for Native C++ TSF COM DLL.
Includes Low-Integrity + ALL APPLICATION PACKAGES (AppContainer) SDDL so Windows 11
Notepad, Edge, Chrome, VS Code, WeChat, and UWP apps can all talk to MinimalIME.exe.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
import threading
from typing import Callable, Dict, Any

kernel32 = ctypes.windll.kernel32
advapi32 = ctypes.windll.advapi32

PIPE_NAME = r"\\.\pipe\MinimalIME_TSF_v1"
PIPE_ACCESS_DUPLEX = 0x00000003
PIPE_TYPE_BYTE = 0x00000000
PIPE_READMODE_BYTE = 0x00000000
PIPE_WAIT = 0x00000000
PIPE_UNLIMITED_INSTANCES = 255
INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value
ERROR_PIPE_CONNECTED = 535


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [
        ("nLength", wintypes.DWORD),
        ("lpSecurityDescriptor", ctypes.c_void_p),
        ("bInheritHandle", wintypes.BOOL),
    ]


advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.ULONG)
]
advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW.restype = wintypes.BOOL
kernel32.LocalFree.argtypes = [ctypes.c_void_p]
kernel32.LocalFree.restype = ctypes.c_void_p
kernel32.CreateNamedPipeW.argtypes = [
    wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(SECURITY_ATTRIBUTES)
]
kernel32.CreateNamedPipeW.restype = wintypes.HANDLE
kernel32.ConnectNamedPipe.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
kernel32.ConnectNamedPipe.restype = wintypes.BOOL
kernel32.ReadFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.ReadFile.restype = wintypes.BOOL
kernel32.WriteFile.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
kernel32.WriteFile.restype = wintypes.BOOL
kernel32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
kernel32.FlushFileBuffers.restype = wintypes.BOOL
kernel32.DisconnectNamedPipe.argtypes = [wintypes.HANDLE]
kernel32.DisconnectNamedPipe.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL


class TSFPipeServer:
    """Fast local Named Pipe server handling JSON-line requests from MinimalIME_TSF.dll."""

    def __init__(self, handler: Callable[[Dict[str, Any]], Dict[str, Any]]) -> None:
        self.handler = handler
        self._stop = threading.Event()
        self._sd = ctypes.c_void_p()
        # Allow Everyone + ALL APPLICATION PACKAGES (UWP/Win11 Notepad/Edge) + Low Integrity
        sddl = "D:(A;;GRGW;;;WD)(A;;GRGW;;;AC)S:(ML;;NW;;;LW)"
        ok = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(self._sd), None)
        if not ok:
            self._sd = ctypes.c_void_p(0)
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        # Unblock ConnectNamedPipe by briefly touching the pipe
        try:
            with open(PIPE_NAME, "r+b", buffering=0) as f:
                f.write(b'{"op":"ping"}\n')
        except Exception:
            pass
        if self._sd.value:
            kernel32.LocalFree(self._sd)
            self._sd = ctypes.c_void_p(0)

    def _create_pipe(self) -> int:
        sa = SECURITY_ATTRIBUTES()
        sa.nLength = ctypes.sizeof(SECURITY_ATTRIBUTES)
        sa.lpSecurityDescriptor = self._sd.value if self._sd.value else None
        sa.bInheritHandle = False
        return kernel32.CreateNamedPipeW(
            PIPE_NAME,
            PIPE_ACCESS_DUPLEX,
            PIPE_TYPE_BYTE | PIPE_READMODE_BYTE | PIPE_WAIT,
            PIPE_UNLIMITED_INSTANCES,
            8192,
            8192,
            0,
            ctypes.byref(sa) if self._sd.value else None,
        )

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            hpipe = self._create_pipe()
            if hpipe == INVALID_HANDLE_VALUE or not hpipe:
                self._stop.wait(0.2)
                continue
            connected = kernel32.ConnectNamedPipe(hpipe, None)
            if not connected and kernel32.GetLastError() != ERROR_PIPE_CONNECTED:
                kernel32.CloseHandle(hpipe)
                continue
            if self._stop.is_set():
                kernel32.DisconnectNamedPipe(hpipe)
                kernel32.CloseHandle(hpipe)
                break
            threading.Thread(target=self._handle_client, args=(hpipe,), daemon=True).start()

    def _handle_client(self, hpipe: int) -> None:
        buf = ctypes.create_string_buffer(4096)
        read_bytes = wintypes.DWORD(0)
        written = wintypes.DWORD(0)
        pending = b""
        try:
            while not self._stop.is_set():
                ok = kernel32.ReadFile(hpipe, buf, 4096, ctypes.byref(read_bytes), None)
                if not ok or read_bytes.value == 0:
                    break
                pending += buf.raw[: read_bytes.value]
                while b"\n" in pending:
                    line, pending = pending.split(b"\n", 1)
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        req = json.loads(line.decode("utf-8"))
                        if req.get("op") == "ping":
                            resp = {"ok": True}
                        else:
                            resp = self.handler(req)
                    except Exception as exc:
                        resp = {"action": "noop", "error": str(exc)}
                    out = (json.dumps(resp, ensure_ascii=False) + "\n").encode("utf-8")
                    kernel32.WriteFile(hpipe, out, len(out), ctypes.byref(written), None)
                    kernel32.FlushFileBuffers(hpipe)
        finally:
            kernel32.DisconnectNamedPipe(hpipe)
            kernel32.CloseHandle(hpipe)
