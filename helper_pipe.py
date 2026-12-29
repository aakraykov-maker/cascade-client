"""Secured local named pipe between the GUI and the elevated helper."""

from __future__ import annotations

import _winapi
import ctypes
import json
import threading
import time
from ctypes import wintypes
from multiprocessing.connection import PipeConnection

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_adv = ctypes.WinDLL("advapi32", use_last_error=True)

_PIPE_ACCESS_DUPLEX = 0x3
_FILE_FLAG_OVERLAPPED = 0x40000000
_FILE_FLAG_FIRST_PIPE_INSTANCE = 0x00080000
_PIPE_MODE = 0x4 | 0x2 | 0x8  # MESSAGE | READMODE_MESSAGE | REJECT_REMOTE_CLIENTS
_CLIENT_ACCESS = 0x0012019B  # чтение и запись без права создавать экземпляры канала
_SQOS_IDENTIFY = 0x00100000 | 0x00010000
_BUF = 65536

_k32.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR] + [wintypes.DWORD] * 6 + [ctypes.c_void_p]
_k32.CreateNamedPipeW.restype = wintypes.HANDLE
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.GetCurrentProcess.restype = wintypes.HANDLE
_k32.GetNamedPipeServerProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
_k32.GetNamedPipeClientProcessId.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.ULONG)]
_k32.CancelIoEx.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
_k32.CancelIoEx.restype = wintypes.BOOL
_k32.LocalFree.argtypes = [ctypes.c_void_p]
_adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
_adv.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
_adv.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(wintypes.LPWSTR)]
_adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
_adv.GetSecurityInfo.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
_adv.GetSecurityInfo.restype = wintypes.DWORD

_INVALID = wintypes.HANDLE(-1).value


class _SecurityAttributes(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]


def current_user_sid() -> str:
    token = wintypes.HANDLE()
    if not _adv.OpenProcessToken(_k32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        size = wintypes.DWORD()
        _adv.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))
        buf = ctypes.create_string_buffer(size.value)
        if not _adv.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        return _sid_text(ctypes.c_void_p.from_buffer(buf).value)
    finally:
        _winapi.CloseHandle(token.value)


def _sid_text(sid: int | None) -> str:
    text = wintypes.LPWSTR()
    if not _adv.ConvertSidToStringSidW(sid, ctypes.byref(text)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return str(text.value)
    finally:
        _k32.LocalFree(text)


def pipe_name() -> str:
    return rf"\\.\pipe\DarkMCascade-{current_user_sid()}"


def pipe_sddl(sid: str, *, create_instance: bool = False) -> str:
    # Пользователю — connect/read/write без FILE_CREATE_PIPE_INSTANCE; SY/BA создают экземпляры.
    # Средний IL, чтобы обычный GUI мог писать в канал повышенного helper.
    rights = "0x12019f" if create_instance else "0x12019b"
    return f"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;{rights};;;{sid})S:(ML;;NW;;;ME)"


class Pipe:
    def __init__(self, handle: int, limit: int) -> None:
        self.handle = handle
        self._conn = PipeConnection(handle)
        self._limit = limit
        self._send_lock = threading.Lock()

    def send(self, payload: dict) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        with self._send_lock:
            try:
                self._conn.send_bytes(raw)
            except (EOFError, ValueError) as exc:
                raise OSError("helper closed") from exc

    def recv(self) -> dict:
        try:
            raw = self._conn.recv_bytes(self._limit)
        except EOFError as exc:
            raise OSError("helper closed") from exc
        data = json.loads(raw.decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("helper reply is not an object")
        return data

    def close(self) -> None:
        try:
            self._conn.close()
        except OSError:
            pass


class PipeServer:
    def __init__(self, name: str, limit: int) -> None:
        self.name = name
        self._limit = limit
        sid = current_user_sid()
        sddl = pipe_sddl(sid)
        self._closed = False
        self._lock = threading.Lock()
        try:
            self._use_sddl("O:BA" + sddl)
            self._pending: int | None = self._new(first=True)
        except OSError:
            # Без повышения нет ACE BA: нужен FILE_CREATE_PIPE_INSTANCE на SID пользователя.
            self._use_sddl(pipe_sddl(sid, create_instance=True))
            self._pending = self._new(first=True)

    def _use_sddl(self, sddl: str) -> None:
        sd = ctypes.c_void_p()
        if not _adv.ConvertStringSecurityDescriptorToSecurityDescriptorW(sddl, 1, ctypes.byref(sd), None):
            raise ctypes.WinError(ctypes.get_last_error())
        self._sa = _SecurityAttributes(ctypes.sizeof(_SecurityAttributes), sd, False)

    def _new(self, first: bool = False) -> int:
        flags = _PIPE_ACCESS_DUPLEX | _FILE_FLAG_OVERLAPPED | (_FILE_FLAG_FIRST_PIPE_INSTANCE if first else 0)
        handle = _k32.CreateNamedPipeW(self.name, flags, _PIPE_MODE, 16, _BUF, _BUF, 0, ctypes.byref(self._sa))
        if not handle or handle == _INVALID:
            raise ctypes.WinError(ctypes.get_last_error())
        return handle

    def accept(self, timeout: float = 1.0) -> Pipe | None:
        if self._closed:
            return None
        if self._pending is None:
            raise OSError("pipe server closed")
        handle = self._pending
        try:
            ov = _winapi.ConnectNamedPipe(handle, overlapped=True)
        except OSError as exc:
            if self._closed or exc.winerror == _winapi.ERROR_NO_DATA:
                return None
            raise
        else:
            if _winapi.WaitForSingleObject(ov.event, int(timeout * 1000)) != _winapi.WAIT_OBJECT_0:
                try:
                    ov.cancel()
                except OSError:
                    pass
            try:
                _, err = ov.GetOverlappedResult(True)
            except OSError:
                return None
            if err == _winapi.ERROR_OPERATION_ABORTED or self._closed:
                return None
            if err:
                raise ctypes.WinError(err)
        with self._lock:
            if self._closed:
                if self._pending is handle:
                    self._pending = None
                    try:
                        _winapi.CloseHandle(handle)
                    except OSError:
                        pass
                return None
            self._pending = None
            try:
                self._pending = self._new()
            except OSError:
                try:
                    _winapi.CloseHandle(handle)
                except OSError:
                    pass
                if self._closed:
                    return None
                raise
            return Pipe(handle, self._limit)

    def close(self) -> None:
        with self._lock:
            self._closed = True
            pending = self._pending
            self._pending = None
        if pending is not None:
            try:
                _k32.CancelIoEx(pending, None)
            except OSError:
                pass
            try:
                _winapi.CloseHandle(pending)
            except OSError:
                pass


def pipe_exists(name: str) -> bool:
    try:
        _winapi.WaitNamedPipe(name, 1)
        return True
    except OSError as exc:
        return exc.winerror == _winapi.ERROR_SEM_TIMEOUT


def connect_pipe(name: str, limit: int, timeout: float = 1.0) -> Pipe:
    deadline = time.monotonic() + timeout
    while True:
        handle = _k32.CreateFileW(name, _CLIENT_ACCESS, 0, None, 3, _FILE_FLAG_OVERLAPPED | _SQOS_IDENTIFY, None)
        if handle and handle != _INVALID:
            break
        err = ctypes.get_last_error()
        if err != _winapi.ERROR_PIPE_BUSY or time.monotonic() >= deadline:
            raise ctypes.WinError(err)
        try:
            _winapi.WaitNamedPipe(name, 100)
        except OSError:
            pass
    try:
        _winapi.SetNamedPipeHandleState(handle, _winapi.PIPE_READMODE_MESSAGE, None, None)
    except OSError:
        _winapi.CloseHandle(handle)
        raise
    return Pipe(handle, limit)


def owned_by_admin(pipe: Pipe) -> bool:
    """True when only an elevated process could have created this pipe."""
    owner = ctypes.c_void_p()
    sd = ctypes.c_void_p()
    if _adv.GetSecurityInfo(pipe.handle, 6, 1, ctypes.byref(owner), None, None, None, ctypes.byref(sd)):
        return False
    try:
        return _sid_text(owner.value) in {"S-1-5-32-544", "S-1-5-18"}
    finally:
        _k32.LocalFree(sd)


def server_pid(pipe: Pipe) -> int:
    pid = wintypes.ULONG()
    if not _k32.GetNamedPipeServerProcessId(pipe.handle, ctypes.byref(pid)):
        return 0
    return int(pid.value)


def client_pid(pipe: Pipe) -> int:
    pid = wintypes.ULONG()
    if not _k32.GetNamedPipeClientProcessId(pipe.handle, ctypes.byref(pid)):
        return 0
    return int(pid.value)
