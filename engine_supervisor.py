"""Job-object supervisor for the sing-box process. Does not start a tunnel by itself."""

from __future__ import annotations

import ctypes
import subprocess
import threading
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path

JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000
JobObjectExtendedLimitInformation = 9
INFINITE = 0xFFFFFFFF


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [("unused", ctypes.c_uint64 * 6)]


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", wintypes.DWORD),
        ("SchedulingClass", wintypes.DWORD),
    ]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


@dataclass
class EngineEvent:
    kind: str
    code: int | None = None
    detail: str = ""


class EngineSupervisor:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None
        self.job = None
        self.last_error = ""
        self.last_ok_check: bytes | None = None
        self.event: EngineEvent | None = None
        self._stderr_tail: list[str] = []
        self._lock = threading.Lock()

    def attach(self, proc: subprocess.Popen) -> None:
        self.proc = proc
        self._assign_job(proc)
        threading.Thread(target=self._wait_exit, args=(proc,), daemon=True).start()
        if proc.stderr is not None:
            threading.Thread(target=self._read_stderr, args=(proc,), daemon=True).start()

    def _assign_job(self, proc: subprocess.Popen) -> None:
        kernel32 = ctypes.windll.kernel32
        job = kernel32.CreateJobObjectW(None, None)
        if not job:
            raise OSError("CreateJobObjectW failed")
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        ok = kernel32.SetInformationJobObject(
            job,
            JobObjectExtendedLimitInformation,
            ctypes.byref(info),
            ctypes.sizeof(info),
        )
        if not ok:
            kernel32.CloseHandle(job)
            raise OSError("SetInformationJobObject failed")
        handle = int(proc._handle)  # type: ignore[attr-defined]
        if not kernel32.AssignProcessToJobObject(job, handle):
            kernel32.CloseHandle(job)
            raise OSError("AssignProcessToJobObject failed")
        self.job = job

    def _read_stderr(self, proc: subprocess.Popen) -> None:
        stream = proc.stderr
        if stream is None:
            return
        while True:
            line = stream.readline()
            if not line:
                break
            text = line.decode("utf-8", errors="replace").strip()
            if text:
                with self._lock:
                    self._stderr_tail.append(text)
                    self._stderr_tail = self._stderr_tail[-20:]
                    self.last_error = text[:300]

    def _wait_exit(self, proc: subprocess.Popen) -> None:
        handle = int(proc._handle)  # type: ignore[attr-defined]
        ctypes.windll.kernel32.WaitForSingleObject(handle, INFINITE)
        code = proc.poll()
        with self._lock:
            self.event = EngineEvent(
                kind="exited",
                code=code,
                detail=self.last_error,
            )

    def close_job(self) -> None:
        job = self.job
        self.job = None
        if job:
            ctypes.windll.kernel32.CloseHandle(job)

    def fail_text(self) -> str:
        return self.last_error.strip() or "engine exited before ready"


def tun_alias_exists(name: str = "cascade") -> bool:
    iphlpapi = ctypes.windll.iphlpapi
    luid = ctypes.c_uint64(0)
    if iphlpapi.ConvertInterfaceAliasToLuid(ctypes.c_wchar_p(name), ctypes.byref(luid)) == 0:
        return True
    return False
