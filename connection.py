"""Pure connection state. No Tk, no sockets, no TUN."""

from __future__ import annotations

import json
from enum import Enum

from i18n import t

STATUS_INTERVAL_SEC = 5.0
HEALTH_INTERVAL_SEC = 60.0
PROBE_INTERVAL_SEC = 45.0
STATS_INTERVAL_SEC = 1.0
PROBE_HICCUP_LIMIT = 3

_LOSS_KEYS = {
    "path_down",
    "health_engine_dead",
    "health_api_lost",
    "health_adapter_gone",
}


class Phase(Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    DISCONNECTING = "disconnecting"
    ERROR = "error"


class HealthVerdict:
    def __init__(self, healthy: bool, reason: str) -> None:
        self.healthy = healthy
        self.reason = reason


def judge_health(*, engine_alive: bool, api_ok: bool, adapter_present: bool) -> HealthVerdict:
    """Health the helper can answer without opening a TUN in a unit test."""
    if not engine_alive:
        return HealthVerdict(False, "health_engine_dead")
    if not api_ok:
        return HealthVerdict(False, "health_api_lost")
    if not adapter_present:
        return HealthVerdict(False, "health_adapter_gone")
    return HealthVerdict(True, "")


def combine_rates(
    *,
    stream: tuple[int, int] | None,
    delta: tuple[int, int] | None,
) -> tuple[int, int, bool]:
    """(up bytes/s, down bytes/s, known). A zero stream sample does not hide bytes that moved."""
    if stream is None and delta is None:
        return (0, 0, False)
    stream_up, stream_down = stream if stream is not None else (0, 0)
    delta_up, delta_down = delta if delta is not None else (0, 0)
    return (max(stream_up, delta_up), max(stream_down, delta_down), True)


def rate_from_totals(
    *,
    previous_down: int,
    previous_up: int,
    down: int,
    up: int,
    elapsed: float,
) -> tuple[int, int] | None:
    """Bytes/s since the previous sample. None until two samples exist."""
    if elapsed <= 0 or previous_down < 0 or previous_up < 0:
        return None
    return (
        int(max(0.0, (up - previous_up) / elapsed)),
        int(max(0.0, (down - previous_down) / elapsed)),
    )


def should_probe_idle(*, window_visible: bool, busy: bool, tunnel_up: bool) -> bool:
    """Idle server probe runs only while the window is on screen and the tunnel is down."""
    return bool(window_visible) and not busy and not tunnel_up


def _nonneg(value: object) -> int:
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0
    if number < 0 or number != number:
        return 0
    return int(number)


def _json_objects(payload: bytes | str) -> list[dict]:
    if isinstance(payload, bytes):
        text = payload.decode("utf-8", errors="replace")
    else:
        text = payload
    decoder = json.JSONDecoder()
    found: list[dict] = []
    index = 0
    length = len(text)
    while index < length:
        while index < length and text[index] != "{":
            index += 1
        if index >= length:
            break
        try:
            obj, end = decoder.raw_decode(text, index)
        except json.JSONDecodeError:
            index += 1
            continue
        if isinstance(obj, dict):
            found.append(obj)
        index = end
    return found


def parse_clash_traffic(payload: bytes | str) -> tuple[int, int] | None:
    """Latest Clash /traffic sample as (up bytes/s, down bytes/s). None if nothing parsed."""
    last: dict | None = None
    for obj in _json_objects(payload):
        if "up" in obj or "down" in obj:
            last = obj
    if last is None:
        return None
    return (_nonneg(last.get("up")), _nonneg(last.get("down")))


def parse_clash_connections(payload: bytes | str) -> tuple[int, int] | None:
    """Clash /connections totals as (download bytes, upload bytes). None if nothing parsed."""
    last: dict | None = None
    for obj in _json_objects(payload):
        if "downloadTotal" in obj or "uploadTotal" in obj:
            last = obj
    if last is None:
        return None
    return (_nonneg(last.get("downloadTotal")), _nonneg(last.get("uploadTotal")))


def format_duration(seconds: int) -> str:
    total = max(0, int(seconds))
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes:02d}:{secs:02d}"


def _units(lang: str) -> tuple[tuple[str, ...], tuple[str, ...], bool]:
    code = (lang or "ru").strip().lower()
    if code == "en":
        return (("B/s", "KB/s", "MB/s", "GB/s"), ("B", "KB", "MB", "GB"), False)
    return (("Б/с", "КБ/с", "МБ/с", "ГБ/с"), ("Б", "КБ", "МБ", "ГБ"), True)


def _quantity(value: int, units: tuple[str, ...], *, comma: bool) -> str:
    amount = float(max(0, int(value)))
    index = 0
    while amount >= 1024.0 and index < len(units) - 1:
        amount /= 1024.0
        index += 1
    if index == 0:
        shown = str(int(amount))
    else:
        shown = f"{amount:.1f}"
        if shown.endswith(".0"):
            shown = shown[:-2]
        if comma:
            shown = shown.replace(".", ",")
    return f"{shown} {units[index]}"


def format_speed_line(down_bps: int, up_bps: int, lang: str) -> str:
    rates, _sizes, comma = _units(lang)
    down = _quantity(down_bps, rates, comma=comma)
    up = _quantity(up_bps, rates, comma=comma)
    return f"↓ {down}    ↑ {up}"


def format_session_line(down: int, up: int, seconds: int, lang: str) -> str:
    _rates, sizes, comma = _units(lang)
    caption = t("session_caption", lang)
    left = _quantity(down, sizes, comma=comma)
    right = _quantity(up, sizes, comma=comma)
    return f"{caption}: ↓ {left} · ↑ {right} · {format_duration(seconds)}"


class ConnectionMachine:
    """Button phases and the hiccup-versus-drop rules. The app applies the result."""

    def __init__(self) -> None:
        self.phase = Phase.DISCONNECTED
        self.pending: str | None = None
        self.generation = 0
        self.detail_key = ""
        self.recovery_key = ""
        self.down_bps = 0
        self.up_bps = 0
        self.session_down = 0
        self.session_up = 0
        self.connected_at: float | None = None
        self._probe_misses = 0

    def button_state(self) -> str:
        if self.phase is Phase.CONNECTED:
            return "on"
        if self.phase is Phase.CONNECTING:
            return "connecting"
        if self.phase is Phase.DISCONNECTING:
            if self.pending == "connect":
                return "switching"
            return "stopping"
        return "off"

    def status_key(self) -> str:
        state = self.button_state()
        if state == "on":
            return "status_on"
        if state == "connecting":
            return "status_connecting"
        if state == "stopping":
            return "status_stopping"
        if state == "switching":
            return "status_switching"
        return "status_off"

    def request_connect(self) -> str:
        if self.phase is Phase.DISCONNECTING:
            return "stop_busy"
        if self.phase is Phase.CONNECTING or self.phase is Phase.CONNECTED:
            return "ignored"
        self.phase = Phase.CONNECTING
        self.generation += 1
        self.detail_key = ""
        self.recovery_key = ""
        self._reset_counters()
        return "start"

    def connect_succeeded(self, now: float) -> None:
        if self.phase is not Phase.CONNECTING:
            return
        self.phase = Phase.CONNECTED
        self.connected_at = float(now)
        self._probe_misses = 0
        self.detail_key = ""
        self.recovery_key = ""

    def connect_failed(self, reason_key: str) -> None:
        if self.phase is not Phase.CONNECTING:
            return
        self.phase = Phase.ERROR
        self.detail_key = reason_key
        self.recovery_key = ""
        self._reset_counters()

    def request_disconnect(self) -> str:
        """Tray or button disconnect. Connecting cancels. Disconnecting does not bump."""
        if self.phase is Phase.DISCONNECTING:
            return "stop_busy"
        if self.phase is Phase.CONNECTING:
            return self.cancel_attempt()
        if self.phase is not Phase.CONNECTED:
            return "ignored"
        self.pending = None
        self.phase = Phase.DISCONNECTING
        self.generation += 1
        return "stop"

    def begin_server_switch(self) -> str:
        if self.phase is not Phase.CONNECTED:
            return "idle"
        self.pending = "connect"
        self.phase = Phase.DISCONNECTING
        self.generation += 1
        return "switch"

    def cancel_attempt(self) -> str:
        """Drop any reconnect the user no longer asked for."""
        self.pending = None
        if self.phase is Phase.CONNECTING:
            self.phase = Phase.DISCONNECTING
            self.generation += 1
            return "cancel"
        return "cleared"

    def stop_finished(self) -> str:
        if self.phase is not Phase.DISCONNECTING:
            return "ignored"
        pending = self.pending
        self.pending = None
        self._reset_counters()
        if pending == "connect":
            self.phase = Phase.DISCONNECTED
            self.detail_key = ""
            return "reconnect"
        self.phase = Phase.DISCONNECTED
        if self.detail_key not in _LOSS_KEYS:
            self.detail_key = ""
        return "idle"

    def status_sample(self, *, reached: bool, engine_running: bool | None) -> str:
        if self.phase is not Phase.CONNECTED:
            return "ignored"
        if not reached:
            return "hiccup"
        if engine_running is False:
            self._fail("health_engine_dead")
            return "error"
        return "ok"

    def note_traffic_gap(self) -> str:
        if self.phase is not Phase.CONNECTED:
            return "ignored"
        return "hiccup"

    def note_probe(self, kind: str) -> str:
        """`up`, `hiccup`, or `unreachable`. One miss stays connected; three drop."""
        if kind not in {"up", "hiccup", "unreachable"}:
            kind = "hiccup"
        if self.phase is Phase.CONNECTED:
            if kind == "up":
                self._probe_misses = 0
                return "ok"
            self._probe_misses += 1
            if self._probe_misses >= PROBE_HICCUP_LIMIT:
                self._fail("path_down")
                return "error"
            return "hiccup"
        if self.phase is Phase.DISCONNECTED or self.phase is Phase.ERROR:
            if kind == "up":
                if self.detail_key == "path_down":
                    self.phase = Phase.DISCONNECTED
                    self.detail_key = ""
                    self.recovery_key = "path_recovered"
                    return "recovered"
                return "ok"
            self.phase = Phase.ERROR
            self.detail_key = "path_down"
            self.recovery_key = ""
            return "error"
        return "ignored"

    def health_check(self, *, engine_alive: bool, api_ok: bool, adapter_present: bool) -> str:
        if self.phase is not Phase.CONNECTED:
            return "ignored"
        verdict = judge_health(
            engine_alive=engine_alive,
            api_ok=api_ok,
            adapter_present=adapter_present,
        )
        if verdict.healthy:
            return "ok"
        self._fail(verdict.reason)
        return "error"

    def apply_stats(self, down_bps: int, up_bps: int, session_down: int, session_up: int) -> None:
        if self.phase is not Phase.CONNECTED:
            return
        self.down_bps = _nonneg(down_bps)
        self.up_bps = _nonneg(up_bps)
        self.session_down = _nonneg(session_down)
        self.session_up = _nonneg(session_up)

    def session_seconds(self, now: float) -> int:
        if self.phase is not Phase.CONNECTED or self.connected_at is None:
            return 0
        return max(0, int(now - self.connected_at))

    def clear_stats(self) -> None:
        self._reset_counters()

    def _fail(self, key: str) -> None:
        self.phase = Phase.ERROR
        self.detail_key = key
        self.recovery_key = ""
        self.pending = None
        self._reset_counters()
        self.generation += 1

    def _reset_counters(self) -> None:
        self.down_bps = 0
        self.up_bps = 0
        self.session_down = 0
        self.session_up = 0
        self.connected_at = None
        self._probe_misses = 0
