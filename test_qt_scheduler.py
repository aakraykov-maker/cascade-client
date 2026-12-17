"""QtScheduler checks. Run from cascade-client: py -3.14 test_qt_scheduler.py"""

from __future__ import annotations

import os
import sys

os.environ["QT_QPA_PLATFORM"] = "offscreen"

from PySide6.QtCore import QElapsedTimer, QTimer
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from qt_scheduler import QtScheduler


def _wait_until(predicate, timeout_ms: int) -> bool:
    clock = QElapsedTimer()
    clock.start()
    while clock.elapsed() < timeout_ms:
        if predicate():
            return True
        QTest.qWait(5)
    return bool(predicate())


def _check(condition: bool, message: str) -> None:
    if not condition:
        print(message, file=sys.stderr)
        raise SystemExit(1)


def main() -> int:
    _check(os.environ.get("QT_QPA_PLATFORM") == "offscreen", "platform is not offscreen")
    app = QApplication.instance() or QApplication([])

    sched = QtScheduler()
    drain = sched._drain_timer
    _check(drain.interval() == 30, f"drain interval {drain.interval()} != 30")
    _check(drain.isSingleShot() is False, "drain timer is single-shot")
    _check(drain.isActive(), "drain timer is not running")
    _check(drain.parent() is sched, "drain timer is not parented to the scheduler")

    posted: list[str] = []
    sched.post(lambda: posted.append("once"))
    _check(posted == [], "post ran inside post()")
    _check(_wait_until(lambda: posted == ["once"], 500), f"posted callback did not run: {posted}")
    QTest.qWait(70)
    _check(posted == ["once"], f"posted callback ran more than once: {posted}")

    zeros: list[str] = []
    zero = sched.after(0, lambda: zeros.append("zero"))
    _check(zero is not drain, "after(0) returned the drain timer")
    _check(zero.isSingleShot() is True, "after(0) timer is not single-shot")
    _check(zero.interval() == 0, f"after(0) interval is {zero.interval()}")
    _check(zero.parent() is sched, "after timer is not parented to the scheduler")
    _check(drain.interval() == 30, "after(0) changed the drain interval")
    _check(_wait_until(lambda: zeros == ["zero"], 500), f"after(0) did not run: {zeros}")

    cancelled: list[str] = []
    job = sched.after(40, lambda: cancelled.append("late"))
    sched.after_cancel(job)
    _check(job.isActive() is False, "after_cancel left the timer active")
    QTest.qWait(80)
    _check(cancelled == [], f"cancelled after still ran: {cancelled}")

    idle: list[str] = []
    idle_job = sched.after_idle(lambda: idle.append("idle"))
    _check(idle_job is not drain, "after_idle returned the drain timer")
    _check(_wait_until(lambda: idle == ["idle"], 500), f"after_idle did not run: {idle}")

    idle_stopped: list[str] = []
    idle_to_stop = sched.after_idle(lambda: idle_stopped.append("idle"))
    _check(isinstance(idle_to_stop, QTimer), "after_idle did not return a timer")
    _check(idle_to_stop is not drain, "after_idle cancel target is the drain timer")
    _check(idle_to_stop.isSingleShot() is True, "after_idle timer is not single-shot")
    _check(idle_to_stop.interval() == 0, f"after_idle interval is {idle_to_stop.interval()}")
    _check(idle_to_stop.parent() is sched, "after_idle timer is not parented to the scheduler")
    _check(drain.interval() == 30, "after_idle changed the drain interval")
    sched.after_cancel(idle_to_stop)
    QTest.qWait(50)
    _check(idle_stopped == [], f"after_cancel left after_idle running: {idle_stopped}")

    idle_cleared: list[str] = []
    idle_to_clear = sched.after_idle(lambda: idle_cleared.append("idle"))
    _check(idle_to_clear is not drain, "after_idle cancel_all target is the drain timer")
    sched.cancel_all()
    QTest.qWait(50)
    _check(idle_cleared == [], f"cancel_all left after_idle running: {idle_cleared}")

    dropped: list[str] = []
    sched.post(lambda: dropped.append("queued"))
    sched.after(30, lambda: dropped.append("timer"))
    sched.cancel_all()
    QTest.qWait(80)
    _check(dropped == [], f"cancel_all left work: {dropped}")
    _check(drain.isActive(), "cancel_all stopped the drain")
    _check(drain.interval() == 30, "cancel_all changed the drain interval")

    again: list[str] = []
    sched.post(lambda: again.append("alive"))
    _check(_wait_until(lambda: again == ["alive"], 500), "drain did not resume after cancel_all")

    survived: list[str] = []

    def boom() -> None:
        raise RuntimeError("callback failed")

    sched.post(boom)
    sched.post(lambda: survived.append("next"))
    _check(_wait_until(lambda: survived == ["next"], 500), "a failed callback stopped the drain")

    app.processEvents()
    print("ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
