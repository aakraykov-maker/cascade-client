"""Job object attach. Does not start sing-box with auto_route."""

from __future__ import annotations

import subprocess
from types import SimpleNamespace

import engine_supervisor


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


class FakeKernel:
    def __init__(self) -> None:
        self.jobs = 0
        self.assigned = []
        self.limit_flags = 0

    def CreateJobObjectW(self, _sa, _name):
        self.jobs += 1
        return 77

    def SetInformationJobObject(self, job, _cls, info, _size):
        self.limit_flags = engine_supervisor.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        return 1

    def AssignProcessToJobObject(self, job, handle):
        self.assigned.append((job, handle))
        return 1

    def CloseHandle(self, _h):
        return 1

    def WaitForSingleObject(self, _h, _ms):
        return 0


def main() -> int:
    fake = FakeKernel()
    orig = engine_supervisor.ctypes.windll.kernel32
    engine_supervisor.ctypes.windll.kernel32 = fake
    try:
        sup = engine_supervisor.EngineSupervisor()
        proc = SimpleNamespace(_handle=99, stderr=None, poll=lambda: None)
        sup.attach(proc)
        expect(fake.jobs == 1, "job created")
        expect(fake.assigned == [(77, 99)], "process assigned")
        expect(
            fake.limit_flags == engine_supervisor.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE,
            "kill on job close",
        )
        expect(sup.proc is proc, "supervisor owns proc")
        expect(sup.job == 77, "job handle kept")
    finally:
        engine_supervisor.ctypes.windll.kernel32 = orig
    expect(engine_supervisor.EngineSupervisor is type(sup), "exported")
    print("engine supervisor tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
