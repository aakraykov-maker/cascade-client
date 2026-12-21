"""Pure connection state. No Tk, no sockets, no TUN."""

from __future__ import annotations

import json
import random
from enum import Enum

from i18n import t

STATUS_INTERVAL_SEC = 5.0
HEALTH_INTERVAL_SEC = 60.0
PROBE_INTERVAL_SEC = 45.0
STATS_INTERVAL_SEC = 1.0
PROBE_HICCUP_LIMIT = 3
PATH_DOWN_STREAK_SEC = 30.0
HEALTH_API_LOST_LIMIT = 2
HELPER_MISS_LIMIT = 2
DEGRADED_PATH_MISSES = PROBE_HICCUP_LIMIT
DEGRADED_API_HICCUPS = 1
DEGRADED_DNS_FAILS = 2
RETRY_BACKOFF_SEC = (2, 5, 10, 20, 30)
RETRY_STEADY_SEC = 60
RETRY_JITTER_SEC = 12.0
RESUME_GRACE_SEC = 30.0
RECONNECT_WAIT_KEY = "reconnect_wait"
DEGRADED_KEY = "link_degraded"
IFACE_GONE_REASON = "health_iface_gone"

_LOSS_KEYS = {
    "path_down",
    "health_engine_dead",
    "health_api_lost",
    "health_adapter_gone",
    "health_iface_gone",
}

_IFACE_GONE_MARKERS = (
    "no such network interface",
    "an invalid argument was supplied",
)
_DNS_FAIL_MARKERS = (
    "context deadline exceeded",
    "i/o timeout",
    "dns: exchange failed",
    "lookup failed",
)
_DNS_OK_MARKERS = (
    "dns: exchanged",
    "lookup succeed",
)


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


def stderr_iface_gone(lines: list[str] | tuple[str, ...]) -> bool:
    """True when engine stderr reports the TUN path lost its Windows interface."""
    for line in lines:
        folded = str(line).casefold()
        if any(marker in folded for marker in _IFACE_GONE_MARKERS):
            return True
    return False


def dns_health_from_lines(lines: list[str] | tuple[str, ...]) -> str:
    """`ok`, `fail`, or `unknown` from engine stderr already captured locally."""
    saw_ok = False
    saw_fail = False
    for line in lines:
        folded = str(line).casefold()
        if any(marker in folded for marker in _DNS_FAIL_MARKERS):
            saw_fail = True
        if any(marker in folded for marker in _DNS_OK_MARKERS):
            saw_ok = True
        if "dns" in folded and ("deadline" in folded or "timeout" in folded):
            saw_fail = True
    if saw_fail and not saw_ok:
        return "fail"
    if saw_ok and not saw_fail:
        return "ok"
    if saw_fail:
        return "fail"
    return "unknown"


def clash_dns_recent(payload: bytes | str) -> bool | None:
    """True when Clash /connections shows a recent DNS answer. None if unknown."""
    text = payload.decode("utf-8", errors="replace") if isinstance(payload, bytes) else payload
    found_dns = False
    found_ok = False
    for obj in _json_objects(text):
        rows = obj.get("connections")
        if not isinstance(rows, list):
            continue
        for item in rows:
            if not isinstance(item, dict):
                continue
            meta = item.get("metadata")
            if not isinstance(meta, dict):
                meta = {}
            port = str(meta.get("destinationPort") or meta.get("destination_port") or "")
            kind = str(meta.get("type") or meta.get("network") or "").casefold()
            rule = str(item.get("rule") or "").casefold()
            is_dns = port == "53" or "dns" in kind or "dns" in rule
            if not is_dns:
                continue
            found_dns = True
            download = _nonneg(item.get("download"))
            if download > 0:
                found_ok = True
    if found_ok:
        return True
    if found_dns:
        return False
    return None


def local_health_ok(*, api_ok: bool, dns_state: str) -> bool:
    """Clash API plus recent DNS. Unknown DNS stays fail-open."""
    if not api_ok:
        return False
    return dns_state != "fail"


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


class RetryDecision:
    """What the app should do about an automatic retry. Never a modal."""

    def __init__(self, action: str, detail_key: str = "", delay_sec: float | None = None) -> None:
        self.action = action
        self.detail_key = detail_key
        self.delay_sec = delay_sec


def backoff_delay(
    index: int,
    jitter: float | None = None,
    *,
    rng: random.Random | None = None,
) -> float:
    """Seconds to wait before the next automatic attempt. No sleep here."""
    step = index if index >= 0 else 0
    if step < len(RETRY_BACKOFF_SEC):
        return float(RETRY_BACKOFF_SEC[step])
    if jitter is None:
        source = rng if rng is not None else random
        jitter = float(source.uniform(-RETRY_JITTER_SEC, RETRY_JITTER_SEC))
    return max(0.0, float(RETRY_STEADY_SEC) + float(jitter))


class ConnectionMachine:
    """Button phases and the hiccup-versus-drop rules. The app applies the result."""

    def __init__(self, rng: random.Random | None = None) -> None:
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
        self.want_connected = False
        self.retry_delay_sec: float | None = None
        self.retry_due_at: float | None = None
        self._probe_misses = 0
        self._probe_miss_since: float | None = None
        self._helper_misses = 0
        self._api_hiccups = 0
        self._dns_fails = 0
        self.degraded = False
        self._retry_index = 0
        self._retry_pending = False
        self._attempt_automatic = False
        self._resume_grace_until: float | None = None
        self._rng = rng

    @property
    def helper_miss_count(self) -> int:
        return int(self._helper_misses)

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
        """User Connect. Sets want_connected. A failed manual attempt does not arm backoff."""
        return self._request_connect(automatic=False)

    def request_autoconnect(self) -> str:
        """Autoconnect. Sets want_connected. A failed attempt arms backoff."""
        return self._request_connect(automatic=True)

    def _request_connect(self, *, automatic: bool) -> str:
        if self.phase is Phase.DISCONNECTING:
            return "stop_busy"
        self.want_connected = True
        if self.phase is Phase.CONNECTING or self.phase is Phase.CONNECTED:
            return "ignored"
        self._clear_retry()
        self._enter_connecting(automatic=automatic)
        return "start"

    def connect_succeeded(self, now: float) -> None:
        if self.phase is not Phase.CONNECTING:
            return
        self.phase = Phase.CONNECTED
        self.connected_at = float(now)
        self._probe_misses = 0
        self._probe_miss_since = None
        self._helper_misses = 0
        self._api_hiccups = 0
        self._dns_fails = 0
        self.degraded = False
        self.detail_key = ""
        self.recovery_key = ""
        self._attempt_automatic = False
        self._clear_retry()

    def connect_failed(self, reason_key: str, now: float | None = None, *, jitter: float | None = None) -> None:
        if self.phase is not Phase.CONNECTING:
            return
        automatic = self._attempt_automatic
        self._attempt_automatic = False
        self.phase = Phase.ERROR
        self.detail_key = reason_key
        self.recovery_key = ""
        self._reset_counters()
        if automatic and self.want_connected:
            self._arm_retry(now, jitter=jitter)

    def request_disconnect(self) -> str:
        """User Disconnect. Clears want_connected and the retry schedule."""
        self._abandon_reconnect()
        return self._stop_for_user()

    def request_quit(self) -> str:
        """Quit. Clears want_connected and the retry schedule."""
        self._abandon_reconnect()
        return self._stop_for_user()

    def _stop_for_user(self) -> str:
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
        """Helper status on the 5s tick. One miss stays connected. Two consecutive misses drop."""
        if self.phase is not Phase.CONNECTED:
            return "ignored"
        if not reached:
            self._helper_misses += 1
            if self._helper_misses < HELPER_MISS_LIMIT:
                return "hiccup"
            self._fail("health_api_lost")
            return "error"
        self._helper_misses = 0
        if engine_running is False:
            self._fail("health_engine_dead")
            return "error"
        return "ok"

    def note_traffic_gap(self) -> str:
        if self.phase is not Phase.CONNECTED:
            return "ignored"
        return "hiccup"

    def note_probe(self, kind: str, now: float | None = None, *, jitter: float | None = None) -> str:
        """`up`, `hiccup`, or `unreachable`. One miss stays connected. A 30s miss streak drops."""
        if kind not in {"up", "hiccup", "unreachable"}:
            kind = "hiccup"
        if self.phase is Phase.CONNECTED:
            if kind == "up":
                self._probe_misses = 0
                self._probe_miss_since = None
                self._refresh_degraded()
                return "ok"
            if self._path_down_suppressed(now):
                self._probe_misses = 0
                self._probe_miss_since = None
                return "grace"
            self._probe_misses += 1
            if self._probe_streak_elapsed(now) >= PATH_DOWN_STREAK_SEC:
                self._fail("path_down")
                self._arm_loss(now, jitter=jitter)
                return "error"
            self._refresh_degraded()
            return "hiccup"
        if self.phase is Phase.DISCONNECTED or self.phase is Phase.ERROR:
            if kind == "up":
                if self.detail_key == "path_down":
                    self.phase = Phase.DISCONNECTED
                    self.detail_key = ""
                    self.recovery_key = "path_recovered"
                    return "recovered"
                return "ok"
            if self._path_down_suppressed(now):
                return "grace"
            self.phase = Phase.ERROR
            self.detail_key = "path_down"
            self.recovery_key = ""
            self._arm_loss(now, jitter=jitter)
            return "error"
        return "ignored"

    def note_uplink_changed(self) -> str:
        """Uplink IP change is a grace, not a drop. Does not record path_down."""
        return "grace"

    def note_resumed(self, now: float) -> str:
        """30s grace after resume. path_down is suppressed until `now` reaches the end. No thread."""
        self._resume_grace_until = float(now) + RESUME_GRACE_SEC
        self._probe_misses = 0
        self._probe_miss_since = None
        return "grace"

    def poll_retry(self, *, now: float, uplink: bool, probe_up: bool) -> RetryDecision:
        """Start an automatic connect only when the schedule is due and both gates are open."""
        if not self.want_connected or not self._retry_pending:
            return RetryDecision("idle")
        if self.retry_due_at is None:
            delay = float(self.retry_delay_sec or 0.0)
            self.retry_due_at = float(now) + delay
        due = self.retry_due_at
        if due is None:
            return RetryDecision("idle")
        if self.phase in {Phase.CONNECTING, Phase.CONNECTED, Phase.DISCONNECTING}:
            return RetryDecision("idle")
        delay = self.retry_delay_sec
        if float(now) < due or not uplink or not probe_up:
            return RetryDecision("wait", RECONNECT_WAIT_KEY, delay)
        self.retry_due_at = None
        self._retry_pending = False
        self._enter_connecting(automatic=True)
        return RetryDecision("start", "", delay)

    def health_check(self, *, engine_alive: bool, api_ok: bool, adapter_present: bool) -> str:
        if self.phase is not Phase.CONNECTED:
            return "ignored"
        verdict = judge_health(
            engine_alive=engine_alive,
            api_ok=api_ok,
            adapter_present=adapter_present,
        )
        if verdict.healthy:
            self._api_hiccups = 0
            self._refresh_degraded()
            return "ok"
        self._fail(verdict.reason)
        return "error"

    def note_iface_gone(self) -> str:
        """Engine still alive, TUN path lost. Leave CONNECTED like other health losses."""
        if self.phase is not Phase.CONNECTED:
            return "ignored"
        self._fail(IFACE_GONE_REASON)
        return "error"

    def note_api_hiccup(self) -> str:
        """Clash API hiccup while Connected. Does not drop; two health misses still do."""
        if self.phase is not Phase.CONNECTED:
            return "ignored"
        self._api_hiccups += 1
        self._refresh_degraded()
        return "degraded" if self.degraded else "hiccup"

    def note_dns_health(self, dns_state: str) -> str:
        """Local DNS success/fail. Fail-open: unknown does not degrade or drop."""
        if self.phase is not Phase.CONNECTED:
            return "ignored"
        if dns_state == "fail":
            self._dns_fails += 1
        elif dns_state == "ok":
            self._dns_fails = 0
        self._refresh_degraded()
        return "degraded" if self.degraded else "ok"

    def note_local_health(self, *, api_ok: bool, dns_state: str) -> str:
        if self.phase is not Phase.CONNECTED:
            return "ignored"
        if not api_ok:
            self.note_api_hiccup()
        else:
            self._api_hiccups = 0
        self.note_dns_health(dns_state)
        return "degraded" if self.degraded else "ok"

    def restore_connected(self, now: float) -> None:
        """GUI reattach. Marks Connected without a new connect attempt."""
        self.want_connected = True
        self.phase = Phase.CONNECTED
        self.connected_at = float(now)
        self._probe_misses = 0
        self._probe_miss_since = None
        self._helper_misses = 0
        self._api_hiccups = 0
        self._dns_fails = 0
        self.degraded = False
        self.detail_key = ""
        self.recovery_key = ""
        self._attempt_automatic = False
        self._clear_retry()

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
        self._probe_miss_since = None
        self._helper_misses = 0
        self._api_hiccups = 0
        self._dns_fails = 0
        self.degraded = False

    def _refresh_degraded(self) -> None:
        if self.phase is not Phase.CONNECTED:
            self.degraded = False
            return
        self.degraded = (
            self._probe_misses >= DEGRADED_PATH_MISSES
            or self._api_hiccups >= DEGRADED_API_HICCUPS
            or self._dns_fails >= DEGRADED_DNS_FAILS
        )

    def _enter_connecting(self, *, automatic: bool) -> None:
        self._attempt_automatic = automatic
        self.phase = Phase.CONNECTING
        self.generation += 1
        self.detail_key = ""
        self.recovery_key = ""
        self._reset_counters()

    def _abandon_reconnect(self) -> None:
        self.want_connected = False
        self._attempt_automatic = False
        self._clear_retry()

    def _clear_retry(self) -> None:
        self._retry_index = 0
        self._retry_pending = False
        self.retry_delay_sec = None
        self.retry_due_at = None

    def _arm_retry(self, now: float | None, *, jitter: float | None) -> None:
        delay = backoff_delay(self._retry_index, jitter, rng=self._rng)
        self._retry_index += 1
        self.retry_delay_sec = delay
        self._retry_pending = True
        if now is None:
            self.retry_due_at = None
        else:
            self.retry_due_at = float(now) + delay

    def _arm_loss(self, now: float | None, *, jitter: float | None) -> None:
        if self.want_connected and not self._retry_pending:
            self._arm_retry(now, jitter=jitter)

    def _probe_streak_elapsed(self, now: float | None) -> float:
        """Seconds since the first miss of this streak. A sample with no clock does not advance it."""
        if now is None:
            return 0.0
        stamp = float(now)
        if self._probe_miss_since is None:
            self._probe_miss_since = stamp
            return 0.0
        return stamp - self._probe_miss_since

    def _path_down_suppressed(self, now: float | None) -> bool:
        if self._resume_grace_until is None:
            return False
        if now is None:
            return True
        if float(now) < self._resume_grace_until:
            return True
        self._resume_grace_until = None
        return False
