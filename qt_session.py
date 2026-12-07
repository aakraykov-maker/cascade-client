"""Qt-side tunnel session. Helper I/O only; GUI never sees the Clash secret."""

from __future__ import annotations

import os
import threading
import time
from typing import Callable

from client_log import gui_logger
from connection import ConnState, apply_status_poll, health_lost
from redact import redact_text
from engine import (
    ProfileError,
    check_config,
    ensure_engine,
    measure_tcp_rtt_ms,
    parse_profile_text,
    process_names,
    probe_server,
    write_runtime_config,
)
from engine_helper import helper_call, teardown_vpn_session
from i18n import t
from store import active_profile, get_language, runtime_config_path


CONNECT_CANCEL_LOCK_SEC = 10.0


def skip_live_tun() -> bool:
    return os.environ.get("CASCADE_SKIP_TUN", "").strip().lower() in {"1", "true", "yes"}


class QtSession:
    def __init__(self, post: Callable[[Callable[[], None]], None]) -> None:
        self._post = post
        self.conn = ConnState.DISCONNECTED
        self._busy = False
        self._run_id = 0
        self._lock_until = 0.0
        self.connected_since = 0.0
        self.last_error = ""
        self.last_error_detail = ""
        self.on_changed: Callable[[], None] | None = None

    def connected(self) -> bool:
        return self.conn is ConnState.CONNECTED

    def connecting(self) -> bool:
        return self._busy and self.conn is ConnState.CONNECTING

    def lock_active(self) -> bool:
        return (
            self._busy
            and self.conn is not ConnState.CONNECTED
            and time.monotonic() < self._lock_until
        )

    def _notify(self) -> None:
        if self.on_changed is not None:
            self.on_changed()

    def toggle(self, settings: dict) -> None:
        if self._busy and not self.connected():
            if self.lock_active():
                return
            self.cancel()
            return
        if self.connected():
            self.disconnect()
            return
        self.connect(settings)

    def connect(self, settings: dict) -> None:
        if self._busy or self.connected():
            return
        item = active_profile(settings)
        if item is None:
            self.last_error = t("add_config_first", get_language())
            self.last_error_detail = self.last_error
            self.conn = ConnState.ERROR
            self._notify()
            return
        if skip_live_tun():
            self.last_error = t("skip_tun", get_language())
            self.last_error_detail = self.last_error
            self._notify()
            return
        self._busy = True
        self.conn = ConnState.CONNECTING
        self._run_id += 1
        run_id = self._run_id
        self._lock_until = time.monotonic() + CONNECT_CANCEL_LOCK_SEC
        self._notify()
        bypass = list(settings.get("bypass_exes") or [])
        lan_direct = bool(settings.get("lan_direct", False))
        threading.Thread(
            target=self._connect_worker,
            args=(item, bypass, lan_direct, run_id),
            daemon=True,
        ).start()

    def _connect_worker(
        self, item: dict, bypass: list, lan_direct: bool, run_id: int
    ) -> None:
        try:
            ensure_engine()
            if run_id != self._run_id:
                return
            profile = parse_profile_text(str(item.get("body") or ""))
            cfg = runtime_config_path()
            write_runtime_config(
                profile, cfg, bypass, steal_default=False, lan_direct=lan_direct
            )
            check_config(cfg)
            reply = helper_call(
                {
                    "op": "start",
                    "host": profile.host,
                    "port": int(profile.port),
                    "uuid": profile.uuid,
                    "bypass": process_names(bypass),
                    "lan_direct": bool(lan_direct),
                }
            )
            if run_id != self._run_id:
                teardown_vpn_session(timeout=20.0)
                return
            if not reply.get("ok"):
                raise RuntimeError(str(reply.get("error") or t("conn_engine_exited", get_language())))
        except ProfileError as exc:
            self._post(lambda e=exc, rid=run_id: self._fail(str(e), rid))
            return
        except Exception as exc:
            teardown_vpn_session(timeout=20.0)
            self._post(lambda e=exc, rid=run_id: self._fail(str(e)[:400], rid))
            return
        self._post(lambda rid=run_id: self._ok(rid))

    def _ok(self, run_id: int) -> None:
        if run_id != self._run_id:
            return
        self.conn = ConnState.CONNECTED
        self._busy = False
        self._lock_until = 0.0
        self.connected_since = time.time()
        self.last_error = ""
        self.last_error_detail = ""
        self._notify()

    def _fail(self, message: str, run_id: int) -> None:
        if run_id != self._run_id:
            return
        self._busy = False
        self.conn = ConnState.ERROR
        self._lock_until = 0.0
        self.last_error = message
        self.last_error_detail = message
        self._notify()

    def cancel(self) -> None:
        if not self._busy or self.connected():
            return
        self._run_id += 1
        self._lock_until = 0.0
        threading.Thread(target=teardown_vpn_session, kwargs={"timeout": 20.0}, daemon=True).start()
        self._busy = False
        self.conn = ConnState.DISCONNECTED
        self._notify()

    def disconnect(self) -> None:
        self._run_id += 1
        self.conn = ConnState.DISCONNECTED
        self._busy = True
        self._notify()
        threading.Thread(target=self._disconnect_worker, daemon=True).start()

    def _disconnect_worker(self) -> None:
        teardown_vpn_session(timeout=20.0)
        cfg = runtime_config_path()
        if cfg.is_file():
            try:
                cfg.unlink()
            except OSError:
                gui_logger().exception("runtime config unlink")
        self._post(self._disconnect_done)

    def _disconnect_done(self) -> None:
        self.conn = ConnState.DISCONNECTED
        self._busy = False
        self.connected_since = 0.0
        self._notify()

    def poll_status(self) -> None:
        if self.conn is not ConnState.CONNECTED:
            return

        def work() -> None:
            try:
                reply = helper_call({"op": "status"}, timeout=3.0, retry=False)
            except Exception as exc:
                self._post(lambda e=exc: self._fail(str(e)[:400], self._run_id))
                return
            nxt = apply_status_poll(self.conn, str(reply.get("state") or ""))
            if nxt is ConnState.ERROR:
                self._post(lambda: self._fail(t("conn_engine_exited", get_language()), self._run_id))

        threading.Thread(target=work, daemon=True).start()

    def poll_health(self, settings: dict) -> None:
        if self.conn is not ConnState.CONNECTED:
            return
        item = active_profile(settings)
        if item is None:
            self._fail(t("conn_health_lost", get_language()), self._run_id)
            return
        try:
            profile = parse_profile_text(str(item.get("body") or ""))
        except Exception:
            self._fail(t("conn_health_lost", get_language()), self._run_id)
            return
        host, port = profile.host, profile.port

        def work() -> None:
            ok = probe_server(host, port)
            if not ok and health_lost(self.conn) is ConnState.ERROR:
                self._post(
                    lambda: self._fail(t("conn_health_lost", get_language()), self._run_id)
                )

        threading.Thread(target=work, daemon=True).start()

    def stats(self) -> dict:
        zeros = {"ok": False, "up_bps": 0, "down_bps": 0, "up_total": 0, "down_total": 0}
        try:
            reply = helper_call({"op": "stats"}, timeout=3.0, retry=False)
        except Exception as exc:
            gui_logger().error(
                "helper stats failed: %s",
                redact_text(f"{type(exc).__name__}: {exc}"),
            )
            return zeros
        if not isinstance(reply, dict):
            return zeros
        return reply

    def rtt_ms(self, host: str, port: int) -> int | None:
        return measure_tcp_rtt_ms(host, port)
