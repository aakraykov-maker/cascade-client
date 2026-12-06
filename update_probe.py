"""Import update only inside a Tk worker thread, like the client UI."""

from __future__ import annotations

import threading
import traceback
import urllib.error


def report_exc(prefix: str, exc: BaseException) -> None:
    log(prefix + " error_type " + type(exc).__name__)
    log(prefix + " msg " + str(exc)[:160])
    cause = exc.__cause__
    if cause is not None:
        log(prefix + " cause_type " + type(cause).__name__)
        log(prefix + " cause " + str(cause)[:160])
        if isinstance(cause, urllib.error.HTTPError):
            log(prefix + " http_status " + str(cause.code))


LOG = None


def log(msg: str) -> None:
    print(msg)
    if LOG is not None:
        LOG.write(msg + "\n")
        LOG.flush()


def main() -> int:
    global LOG
    from pathlib import Path

    log_path = Path.home() / "AppData" / "Local" / "Temp" / "update-probe-log.txt"
    LOG = log_path.open("w", encoding="utf-8")
    log("probe_start_lazy")
    import tkinter as tk

    root = tk.Tk()
    root.withdraw()
    done = threading.Event()

    def work() -> None:
        try:
            import update as update_mod
            from update import LATEST_URL

            log("lazy_imported " + LATEST_URL)
            status = update_mod.check_for_update_status("0.0.2fix4")
            log(
                "lazy_tk_thread failed "
                + str(status.failed)
                + " offer "
                + str(None if status.offer is None else status.offer.version)
            )
        except Exception as exc:
            report_exc("lazy_tk_thread", exc)
            traceback.print_exc()
        finally:
            done.set()

    threading.Thread(target=work, name="upd", daemon=True).start()
    done.wait(60)
    root.destroy()
    log("probe_done")
    LOG.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
