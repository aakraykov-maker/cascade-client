"""Stage 5 state machine and Clash stats parsing. No TUN and no live helper."""

from __future__ import annotations

import json
import random
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from connection import (
    HEALTH_INTERVAL_SEC,
    HELPER_MISS_LIMIT,
    HELPER_SLOW_MISS_LIMIT,
    PATH_DOWN_STREAK_SEC,
    clash_dns_recent,
    dns_health_from_lines,
    stderr_iface_gone,
    PROBE_HICCUP_LIMIT,
    PROBE_INTERVAL_SEC,
    RECONNECT_WAIT_KEY,
    RESUME_GRACE_SEC,
    RETRY_BACKOFF_SEC,
    RETRY_JITTER_SEC,
    RETRY_STEADY_SEC,
    STATUS_INTERVAL_SEC,
    ConnectionMachine,
    Phase,
    format_session_line,
    format_speed_line,
    judge_health,
    parse_clash_connections,
    parse_clash_traffic,
    combine_rates,
    rate_from_totals,
    should_probe_idle,
)
from engine import read_clash_stats
from engine_helper import AUTH_TOKEN, EngineSession, handle_message, set_helper_root
from i18n import t


TOKEN = "stage5-stats-token"


def expect(cond: bool, msg: str) -> None:
    if not cond:
        raise SystemExit(f"fail: {msg}")


def _connected() -> ConnectionMachine:
    machine = ConnectionMachine()
    expect(machine.request_connect() == "start", "connect starts")
    machine.connect_succeeded(10.0)
    expect(machine.phase is Phase.CONNECTED, "connected")
    expect(machine.status_key() == "status_on", "connected label")
    return machine


def _assert_strings() -> None:
    expect(t("status_off", "ru") == "Отключено", "off")
    expect(t("status_processing", "ru") == "Обработка", "processing")
    expect(t("status_processing", "en") == "Processing", "processing english")
    expect(t("status_connecting", "ru") == "Подключение…", "connecting")
    expect(t("status_on", "ru") == "Подключено", "on")
    expect(t("status_stopping", "ru") == "Отключение…", "stopping")
    expect(t("status_switching", "ru") == "Смена сервера…", "switching")
    expect(t("path_down", "ru") == "Сеть пропала. Проверьте Wi‑Fi.", "wifi off")
    expect(t("path_recovered", "ru") == "Сеть снова доступна. Можно подключаться.", "wifi back")
    expect(t("health_engine_dead", "ru") == "Подключение оборвалось: движок остановился.", "engine")
    expect(t("health_api_lost", "ru") == "Подключение оборвалось: служба не отвечает.", "api")
    expect(t("health_adapter_gone", "ru") == "Подключение оборвалось: адаптер пропал.", "adapter")
    expect(STATUS_INTERVAL_SEC == 5.0, "status every 5s")
    expect(HEALTH_INTERVAL_SEC == 60.0, "health every 60s")
    expect(PROBE_INTERVAL_SEC == 45.0, "probe every 45s")
    expect(PATH_DOWN_STREAK_SEC == 30.0, "path miss streak is still measured at 30s")
    expect(PROBE_HICCUP_LIMIT == 3, "three samples are not the drop")
    expect(HELPER_MISS_LIMIT == 2, "two helper misses are a real loss")
    expect(t("link_degraded", "ru") == "Связь плохая", "degraded russian")
    expect(t("health_iface_gone", "ru") == "Подключение оборвалось: сетевой адаптер пропал.", "iface gone")


def _assert_machine() -> None:
    machine = _connected()
    expect(machine.status_sample(reached=False, engine_running=None) == "hiccup", "status miss is a hiccup")
    expect(machine.phase is Phase.CONNECTED, "one helper miss stays connected")
    expect(machine.status_sample(reached=True, engine_running=True) == "ok", "helper status recovers")
    expect(machine.status_sample(reached=False, engine_running=None) == "hiccup", "a recovered miss starts a new streak")
    expect(machine.phase is Phase.CONNECTED, "one miss after recovery stays connected")
    expect(machine.status_sample(reached=False, engine_running=None) == "error", "two consecutive helper misses drop")
    expect(machine.phase is Phase.ERROR, "helper death is an error")
    expect(machine.detail_key == "health_api_lost", "helper death uses the service-lost reason")
    expect(machine.want_connected is True, "helper death keeps the wish to reconnect")
    expect(machine.retry_delay_sec is None, "helper death does not arm path_down backoff")

    machine = _connected()
    for _ in range(HELPER_SLOW_MISS_LIMIT - 1):
        expect(
            machine.status_sample(reached=False, engine_running=None, tunnel_alive=True) == "hiccup",
            "slow helper with a live tunnel stays connected",
        )
    expect(machine.phase is Phase.CONNECTED, "live tunnel survives helper misses")
    expect(
        machine.status_sample(reached=False, engine_running=None, tunnel_alive=True) == "error",
        "a long helper silence still drops",
    )
    machine = _connected()
    for _ in range(3):
        machine.status_sample(reached=False, engine_running=None, tunnel_alive=True)
    expect(
        machine.status_sample(reached=False, engine_running=None, tunnel_alive=False) == "error",
        "a vanished tunnel drops on the next miss",
    )

    machine = _connected()
    expect(machine.status_sample(reached=False, engine_running=None) == "hiccup", "helper miss stays independent of path_down")
    expect(machine.note_probe("hiccup") == "hiccup", "one probe miss after a helper hiccup stays connected")
    expect(machine.phase is Phase.CONNECTED, "helper hiccup plus one probe miss stays connected")
    expect(machine.note_traffic_gap() == "hiccup", "traffic gap is a hiccup")
    expect(machine.note_probe("hiccup") == "hiccup", "one probe miss is a hiccup")
    expect(machine.phase is Phase.CONNECTED, "one probe miss stays connected")
    expect(machine.note_probe("up") == "ok", "probe recovers the miss count")
    streak = 1000.0
    for step in range(PROBE_HICCUP_LIMIT - 1):
        expect(
            machine.note_probe("hiccup", streak + step * STATUS_INTERVAL_SEC) == "hiccup",
            "soft misses stay connected",
        )
    third = streak + (PROBE_HICCUP_LIMIT - 1) * STATUS_INTERVAL_SEC
    expect(machine.note_probe("hiccup", third) == "hiccup", "three misses stay connected")
    expect(machine.phase is Phase.CONNECTED, "three misses do not drop")
    expect(machine.degraded is True, "three misses mark degraded")
    expect(machine.note_probe("hiccup", streak + PATH_DOWN_STREAK_SEC) == "hiccup", "a 30s miss streak stays connected")
    expect(machine.phase is Phase.CONNECTED, "30s path miss does not drop")
    expect(machine.detail_key != "path_down", "connected misses do not record path_down")
    expect(machine.degraded is True, "30s path miss stays degraded")
    expect(machine.button_state() == "on", "connected miss keeps the on button")

    machine = _connected()
    wifi = 2000.0
    expect(machine.note_probe("unreachable", wifi) == "hiccup", "one wifi loss is a hiccup")
    expect(machine.phase is Phase.CONNECTED, "one wifi loss stays connected")
    expect(machine.note_probe("unreachable", wifi + STATUS_INTERVAL_SEC) == "hiccup", "second wifi loss still waits")
    expect(
        machine.note_probe("unreachable", wifi + 2 * STATUS_INTERVAL_SEC) == "hiccup",
        "third wifi loss stays connected",
    )
    expect(machine.phase is Phase.CONNECTED, "three wifi misses stay connected")
    expect(machine.degraded is True, "three wifi misses mark degraded")
    expect(
        machine.note_probe("unreachable", wifi + PATH_DOWN_STREAK_SEC) == "hiccup",
        "a 30s wifi miss streak stays connected",
    )
    expect(machine.phase is Phase.CONNECTED, "30s wifi miss does not drop")
    expect(machine.detail_key != "path_down", "connected wifi miss does not record path_down")
    expect(machine.note_probe("up") == "ok", "path back clears the miss")
    expect(machine.phase is Phase.CONNECTED, "path recovery stays connected")
    expect(machine.degraded is False, "path recovery clears degraded")

    idle = ConnectionMachine()
    idle.want_connected = True
    expect(idle.note_probe("unreachable") == "error", "idle miss is path_down")
    expect(idle.phase is Phase.ERROR, "idle path_down is an error")
    expect(idle.detail_key == "path_down", "idle miss uses the wifi text key")
    expect(idle.note_probe("up") == "recovered", "path back")
    expect(idle.phase is Phase.DISCONNECTED, "recovery allows connect")
    expect(idle.recovery_key == "path_recovered", "recovery text")
    expect(idle.request_connect() == "start", "connect after recovery")

    machine = _connected()
    expect(machine.status_sample(reached=True, engine_running=False) == "error", "engine exit")
    expect(machine.detail_key == "health_engine_dead", "engine reason")
    expect(machine.down_bps == 0 and machine.session_down == 0, "stats cleared on drop")

    machine = _connected()
    expect(
        machine.health_check(engine_alive=True, api_ok=False, adapter_present=True) == "ok",
        "clash api miss stays connected",
    )
    expect(machine.phase is Phase.CONNECTED, "clash api miss does not drop")
    expect(machine.detail_key != "health_api_lost", "clash api miss is not a service loss")
    machine = _connected()
    expect(
        machine.health_check(engine_alive=True, api_ok=True, adapter_present=False) == "error",
        "adapter health drop",
    )
    expect(machine.detail_key == "health_adapter_gone", "adapter reason")
    healthy = judge_health(engine_alive=True, api_ok=True, adapter_present=True)
    expect(healthy.healthy and healthy.reason == "", "healthy triple")
    clash_miss = judge_health(engine_alive=True, api_ok=False, adapter_present=True)
    expect(clash_miss.healthy and clash_miss.reason == "", "clash miss is not a tunnel death")

    machine = _connected()
    machine.pending = "connect"
    expect(machine.request_disconnect() == "stop", "disconnect from connected")
    expect(machine.pending is None, "explicit disconnect clears a stale reconnect")
    generation = machine.generation
    expect(machine.request_connect() == "stop_busy", "connect during stop does not start")
    expect(machine.generation == generation, "connect during stop does not bump")

    machine = ConnectionMachine()
    machine.request_connect()
    machine.pending = "connect"
    expect(machine.request_disconnect() == "cancel", "tray disconnect during connecting cancels")
    expect(machine.pending is None, "cancel clears pending")
    expect(machine.phase is Phase.DISCONNECTING, "cancel waits for the attempt to stop")
    expect(machine.stop_finished() == "idle", "cancelled attempt does not reconnect")
    expect(machine.phase is Phase.DISCONNECTED, "tray disconnect reaches disconnected")

    machine = _connected()
    expect(machine.begin_server_switch() == "switch", "switch while connected")
    expect(machine.pending == "connect", "switch wants a reconnect")
    expect(machine.status_key() == "status_switching", "button shows the switch")
    expect(machine.button_state() == "switching", "switching state")
    generation = machine.generation
    machine.cancel_attempt()
    expect(machine.pending is None, "cancel during switch clears the reconnect")
    expect(machine.generation == generation, "clearing pending does not bump")
    expect(machine.stop_finished() == "idle", "later stop does not reconnect")

    machine = _connected()
    machine.begin_server_switch()
    expect(machine.stop_finished() == "reconnect", "finished switch reconnects")
    expect(machine.phase is Phase.DISCONNECTED, "reconnect starts from idle")
    expect(machine.request_connect() == "start", "reconnect connect is accepted")

    machine = _connected()
    machine.apply_stats(2048, 512, 4096, 1024)
    expect(machine.session_seconds(75.0) == 65, "session clock")
    machine.request_disconnect()
    machine.stop_finished()
    expect(machine.down_bps == 0 and machine.up_bps == 0, "speed reset")
    expect(machine.session_down == 0 and machine.session_up == 0, "bytes reset")
    expect(machine.session_seconds(200.0) == 0, "time reset")
    expect(not should_probe_idle(window_visible=False, busy=False, tunnel_up=False), "hidden window")
    expect(not should_probe_idle(window_visible=True, busy=True, tunnel_up=False), "busy skips probe")
    expect(not should_probe_idle(window_visible=True, busy=False, tunnel_up=True), "tunnel skips probe")
    expect(should_probe_idle(window_visible=True, busy=False, tunnel_up=False), "visible idle probes")


def _assert_parse() -> None:
    traffic = b'1a\r\n{"up":10,"down":20}\n{"up":30,"down":40}\n{"up":'
    expect(parse_clash_traffic(traffic) == (30, 40), "last complete traffic sample")
    totals = b'{"downloadTotal":9000,"uploadTotal":1000,"connections":[{"id":"ignored"}]}'
    expect(parse_clash_connections(totals) == (9000, 1000), "connection totals")
    expect(parse_clash_traffic(b"") is None, "empty traffic")
    expect(parse_clash_connections(b'{"connections":[]}') is None, "totals missing")
    expect(stderr_iface_gone(["route: no such network interface"]), "iface marker")
    expect(stderr_iface_gone(["An invalid argument was supplied"]), "invalid argument marker")
    expect(not stderr_iface_gone(["engine ready"]), "plain stderr is not iface-gone")
    expect(dns_health_from_lines(["dns: exchange failed: i/o timeout"]) == "fail", "dns fail line")
    expect(dns_health_from_lines(["dns: exchanged A"]) == "ok", "dns ok line")
    expect(
        clash_dns_recent(
            '{"connections":[{"metadata":{"destinationPort":"53"},"download":12}]}'
        )
        is True,
        "clash dns success",
    )
    expect(format_speed_line(0, 0, "ru") == "↓ 0 Б/с    ↑ 0 Б/с", "zero speed")
    expect(format_session_line(0, 0, 0, "ru") == "За сессию: ↓ 0 Б · ↑ 0 Б · 00:00", "zero session")
    expect("1,5" in format_speed_line(1536, 0, "ru"), "russian decimal")
    expect(format_session_line(0, 0, 65, "en").endswith("01:05"), "session clock text")


class _ClashHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        if self.headers.get("Authorization", "") != f"Bearer {TOKEN}":
            self.send_response(401)
            self.end_headers()
            return
        path = self.path.split("?", 1)[0]
        if path == "/traffic":
            body = b'{"up":100,"down":250}\n'
        elif path == "/connections":
            body = b'{"downloadTotal":5000,"uploadTotal":1500,"connections":[]}'
        else:
            self.send_response(404)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, _fmt: str, *_args: object) -> None:
        return


def _assert_fake_clash() -> None:
    server = ThreadingHTTPServer(("127.0.0.1", 0), _ClashHandler)
    port = int(server.server_address[1])
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        stats = read_clash_stats(port, TOKEN, timeout=1.0)
        expect(stats["up_bps"] == 100 and stats["down_bps"] == 250, "traffic rates")
        expect(stats["download_total"] == 5000 and stats["upload_total"] == 1500, "session bytes")
        expect("secret" not in stats, "stats reply has no secret field")
        failed = False
        try:
            read_clash_stats(port, "wrong-token", timeout=1.0)
        except OSError:
            failed = True
        expect(failed, "bad bearer is not stats")
    finally:
        server.shutdown()
        server.server_close()


def _assert_open_traffic_stream() -> None:
    """A Clash /traffic stream stays open. The reader must not wait for it to end."""
    line = b'{"up":4,"down":5}\n'
    chunk = b"1c\r\n" + line + b"\r\n"
    traffic = (
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\nConnection: keep-alive\r\n\r\n" + chunk
    )
    totals = b'{"downloadTotal":3,"uploadTotal":2,"connections":[]}'
    connections = (
        b"HTTP/1.1 200 OK\r\nContent-Length: "
        + str(len(totals)).encode("ascii")
        + b"\r\nConnection: close\r\n\r\n"
        + totals
    )
    ready = threading.Event()
    port_box: list[int] = []

    def serve() -> None:
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(4)
        port_box.append(int(sock.getsockname()[1]))

        def one() -> None:
            conn, _addr = sock.accept()
            try:
                data = b""
                while b"\r\n\r\n" not in data:
                    piece = conn.recv(1024)
                    if not piece:
                        break
                    data += piece
                path = data.split(b" ", 2)[1]
                if path.startswith(b"/traffic"):
                    conn.sendall(traffic)
                    time.sleep(1.5)
                else:
                    conn.sendall(connections)
            finally:
                conn.close()

        workers = [threading.Thread(target=one, daemon=True) for _ in range(2)]
        for worker in workers:
            worker.start()
        ready.set()
        for worker in workers:
            worker.join(timeout=3)
        sock.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    expect(ready.wait(2.0), "chunk server ready")
    started = time.monotonic()
    stats = read_clash_stats(port_box[0], TOKEN, timeout=0.6)
    elapsed = time.monotonic() - started
    expect(elapsed < 1.2, "open traffic stream does not block the stats read")
    expect(stats["up_bps"] == 4 and stats["down_bps"] == 5, "chunked traffic sample")
    expect(stats["download_total"] == 3 and stats["upload_total"] == 2, "totals beside the stream")


def _raw_pair(traffic: bytes, connections: bytes, *, hold_traffic: float) -> dict:
    ready = threading.Event()
    port_box: list[int] = []

    def serve() -> None:
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sock.listen(4)
        port_box.append(int(sock.getsockname()[1]))

        def one() -> None:
            conn, _addr = sock.accept()
            try:
                data = b""
                while b"\r\n\r\n" not in data:
                    piece = conn.recv(1024)
                    if not piece:
                        break
                    data += piece
                path = data.split(b" ", 2)[1]
                if path.startswith(b"/traffic"):
                    conn.sendall(traffic)
                    if hold_traffic:
                        time.sleep(hold_traffic)
                else:
                    conn.sendall(connections)
            finally:
                conn.close()

        workers = [threading.Thread(target=one, daemon=True) for _ in range(2)]
        for worker in workers:
            worker.start()
        ready.set()
        for worker in workers:
            worker.join(timeout=3)
        sock.close()

    thread = threading.Thread(target=serve, daemon=True)
    thread.start()
    expect(ready.wait(2.0), "raw clash server ready")
    return read_clash_stats(port_box[0], TOKEN, timeout=0.8)


def _assert_stream_not_stuck_at_zero() -> None:
    line_zero = b'{"up":0,"down":0}\n'
    line_live = b'{"up":80,"down":400}\n'
    chunk = b"15\r\n" + line_zero + b"\r\n" + b"16\r\n" + line_live + b"\r\n"
    traffic = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n" + chunk
    totals = b'{"downloadTotal":9000,"uploadTotal":1200,"connections":[]}'
    connections = (
        b"HTTP/1.1 200 OK\r\nContent-Length: "
        + str(len(totals)).encode("ascii")
        + b"\r\nConnection: close\r\n\r\n"
        + totals
    )
    stats = _raw_pair(traffic, connections, hold_traffic=1.5)
    expect(stats["speed_known"] is True, "a real traffic sample is a known rate")
    expect(stats["up_bps"] == 80 and stats["down_bps"] == 400, "later stream sample wins")
    expect(stats["download_total"] == 9000 and stats["upload_total"] == 1200, "session bytes from connections")

    empty = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
    quiet = _raw_pair(empty, connections, hold_traffic=1.5)
    expect(quiet["download_total"] == 9000, "bytes survive an empty traffic stream")
    expect(quiet["speed_known"] is False, "empty stream is not a measured zero")
    rated = rate_from_totals(previous_down=0, previous_up=0, down=9000, up=1200, elapsed=1.0)
    expect(rated == (1200, 9000), "totals become a rate once two samples exist")
    blended = combine_rates(stream=(0, 0), delta=rated)
    expect(blended[2] is True and blended[0] == 1200 and blended[1] == 9000, "a zero stream does not hide moved bytes")
    expect(combine_rates(stream=None, delta=None) == (0, 0, False), "no sample is not a known zero")
    app_src = __import__("pathlib").Path(__file__).resolve().parent.joinpath("app.py").read_text(encoding="utf-8")
    expect("uplink=True" in app_src, "connected probe checks the uplink")


def _assert_helper_stats_shape() -> None:
    with TemporaryDirectory(prefix="cascade-stats-") as raw:
        root = Path(raw)
        secret = "stage5-helper-auth"
        (root / "helper.secret").write_text(secret + "\n", encoding="utf-8")
        set_helper_root(root)
        try:
            session = EngineSession()
            rejected = handle_message(session, {"op": "stats", "auth": AUTH_TOKEN})
            expect(rejected.get("ok") is False, "old constant rejected for stats")
            reply = handle_message(session, {"op": "stats", "auth": secret})
            expect(reply.get("ok") is True and reply.get("running") is False, "idle stats")
            expect(reply.get("down_bps") == 0 and reply.get("upload_total") == 0, "idle zeros")
            blob = json.dumps(reply)
            expect("secret" not in reply and TOKEN not in blob and secret not in blob, "stats op does not echo a bearer")
            health = handle_message(session, {"op": "health", "auth": secret})
            expect(health.get("healthy") is False, "dead engine is unhealthy")
            expect(health.get("reason") == "health_engine_dead", "dead engine reason")
            expect("secret" not in health, "health op does not echo a bearer")
        finally:
            set_helper_root(None)


def _drop_path(machine: ConnectionMachine, now: float) -> None:
    start = float(now)
    for step in range(PROBE_HICCUP_LIMIT):
        expect(
            machine.note_probe("unreachable", start + step * STATUS_INTERVAL_SEC) == "hiccup",
            "probe miss stays connected",
        )
    expect(machine.phase is Phase.CONNECTED, "three misses stay connected")
    expect(
        machine.note_probe("unreachable", start + PATH_DOWN_STREAK_SEC) == "hiccup",
        "a 30s miss streak stays connected",
    )
    expect(machine.phase is Phase.CONNECTED, "30s path miss does not drop")
    expect(machine.degraded is True, "30s path miss marks degraded")


def _assert_reconnect_policy() -> None:
    machine = ConnectionMachine()
    expect(machine.request_autoconnect() == "start", "autoconnect starts")
    expect(machine.want_connected is True, "autoconnect wants the tunnel")
    now = 0.0
    seen: list[float] = []
    for step in range(7):
        jitter = None if step < 5 else (4.5 if step == 5 else -4.5)
        machine.connect_failed("connect_failed", now, jitter=jitter)
        delay = machine.retry_delay_sec
        expect(delay is not None, "failed automatic attempt arms a delay")
        assert delay is not None
        seen.append(delay)
        due = machine.retry_due_at
        expect(due == now + delay, "due is now plus the chosen delay")
        early = machine.poll_retry(now=now, uplink=True, probe_up=True)
        expect(early.action == "wait", "retry waits out the delay")
        expect(early.detail_key == RECONNECT_WAIT_KEY, "wait carries the later UI key")
        expect(early.delay_sec == delay, "wait exposes the delay")
        expect(early.action != "show_modal", "automatic retry is not a modal")
        expect(machine.phase is Phase.ERROR, "waiting does not start the tunnel")
        blocked = machine.poll_retry(now=float(due), uplink=False, probe_up=True)
        expect(blocked.action == "wait", "missing uplink does not start")
        expect(machine.retry_due_at == due, "missing uplink keeps the schedule")
        expect(machine.want_connected is True, "missing uplink keeps want_connected")
        expect(machine.phase is Phase.ERROR, "missing uplink does not enter connecting")
        blind = machine.poll_retry(now=float(due), uplink=True, probe_up=False)
        expect(blind.action == "wait", "missing probe does not start")
        expect(machine.retry_due_at == due, "missing probe keeps the schedule")
        started = machine.poll_retry(now=float(due), uplink=True, probe_up=True)
        expect(started.action == "start", "open gates start the attempt")
        expect(started.detail_key == "", "start has no modal key")
        expect(started.action != "show_modal", "start is not a modal")
        expect(machine.phase is Phase.CONNECTING, "retry enters connecting")
        now = float(due)
    expect(seen[:5] == [float(item) for item in RETRY_BACKOFF_SEC], "backoff is 2, 5, 10, 20, 30")
    expect(seen[5] == RETRY_STEADY_SEC + 4.5, "steady step adds jitter")
    expect(seen[6] == RETRY_STEADY_SEC - 4.5, "steady step can subtract jitter")

    twin = random.Random(1)
    expected = RETRY_STEADY_SEC + twin.uniform(-RETRY_JITTER_SEC, RETRY_JITTER_SEC)
    seeded = ConnectionMachine(rng=random.Random(1))
    expect(seeded.request_autoconnect() == "start", "seeded autoconnect")
    seeded_now = 0.0
    for _ in range(5):
        seeded.connect_failed("connect_failed", seeded_now, jitter=0.0)
        seeded_due = seeded.retry_due_at
        expect(seeded_due is not None, "seeded schedule")
        assert seeded_due is not None
        expect(
            seeded.poll_retry(now=seeded_due, uplink=True, probe_up=True).action == "start",
            "seeded rung starts",
        )
        seeded_now = seeded_due
    seeded.connect_failed("connect_failed", seeded_now, jitter=None)
    expect(seeded.retry_delay_sec == expected, "default jitter comes from the machine rng")
    expect(48.0 <= float(seeded.retry_delay_sec or 0) <= 72.0, "jitter stays inside sixty plus or minus twelve")

    machine.connect_succeeded(now)
    expect(machine.retry_delay_sec is None and machine.retry_due_at is None, "success clears the ladder")
    _drop_path(machine, now)
    expect(machine.retry_delay_sec is None, "a connected path miss does not arm retry")
    expect(machine.want_connected is True, "a path miss keeps the wish to stay connected")
    expect(machine.status_sample(reached=True, engine_running=False) == "error", "engine death still drops")
    expect(machine.want_connected is True, "a loss keeps the wish to reconnect")

    waiting = ConnectionMachine()
    expect(waiting.request_autoconnect() == "start", "quit setup starts")
    waiting.connect_failed("connect_failed", 0.0, jitter=0.0)
    expect(waiting.retry_delay_sec == 2.0, "quit setup armed")
    expect(waiting.request_disconnect() == "ignored", "disconnect while down is not a stop")
    expect(waiting.want_connected is False, "disconnect clears want_connected")
    expect(waiting.retry_delay_sec is None and waiting.retry_due_at is None, "disconnect clears the schedule")
    expect(waiting.poll_retry(now=100.0, uplink=True, probe_up=True).action == "idle", "cleared schedule does not start")

    quitting = ConnectionMachine()
    expect(quitting.request_autoconnect() == "start", "second quit setup")
    quitting.connect_failed("connect_failed", 0.0, jitter=0.0)
    expect(quitting.request_quit() == "ignored", "quit while down clears without a stop")
    expect(quitting.want_connected is False, "quit clears want_connected")
    expect(quitting.retry_delay_sec is None and quitting.retry_due_at is None, "quit clears the schedule")

    live = ConnectionMachine()
    expect(live.request_connect() == "start", "manual connect")
    live.connect_succeeded(1.0)
    expect(live.request_quit() == "stop", "quit while connected stops")
    expect(live.want_connected is False, "quit while connected clears the wish")

    manual = ConnectionMachine()
    expect(manual.request_connect() == "start", "manual attempt")
    manual.connect_failed("connect_failed", 0.0, jitter=0.0)
    expect(manual.want_connected is True, "manual connect still wants the tunnel")
    expect(manual.retry_delay_sec is None, "a failed manual attempt does not arm backoff")

    changed = ConnectionMachine()
    expect(changed.request_connect() == "start", "uplink setup")
    changed.connect_succeeded(1.0)
    expect(changed.note_uplink_changed() == "grace", "uplink change is a grace")
    expect(changed.phase is Phase.CONNECTED, "uplink change is not a drop")
    expect(changed.detail_key == "", "uplink change does not set path_down")
    expect(changed.retry_delay_sec is None, "uplink change does not arm a retry")

    resumed = ConnectionMachine()
    expect(resumed.request_connect() == "start", "resume setup")
    resumed.connect_succeeded(0.0)
    expect(resumed.note_resumed(100.0) == "grace", "resume starts a grace")
    expect(RESUME_GRACE_SEC == 30.0, "resume grace is 30s")
    expect(resumed.note_probe("unreachable", 129.9) == "grace", "path_down is suppressed during grace")
    expect(resumed.phase is Phase.CONNECTED, "grace keeps the tunnel")
    expect(resumed.detail_key != "path_down", "grace does not record path_down")
    expect(resumed.retry_delay_sec is None, "suppressed path_down does not arm")
    expect(resumed.note_probe("unreachable", 130.0) == "hiccup", "grace ends on the 30s mark")
    expect(resumed.phase is Phase.CONNECTED, "the first miss after grace stays connected")

    degraded = _connected()
    expect(degraded.note_probe("hiccup", 10.0) == "hiccup", "one path timeout stays connected")
    expect(degraded.degraded is False, "one path timeout is not yet degraded")
    expect(degraded.note_probe("hiccup", 15.0) == "hiccup", "second path timeout stays connected")
    expect(degraded.note_probe("hiccup", 20.0) == "hiccup", "third path timeout stays connected")
    expect(degraded.phase is Phase.CONNECTED, "path pile-up does not drop")
    expect(degraded.degraded is True, "repeated path timeouts mark degraded")
    expect(degraded.note_probe("hiccup", 40.0) == "hiccup", "a 30s path timeout stays connected")
    expect(degraded.phase is Phase.CONNECTED, "path pile-up still does not drop after 30s")
    expect(degraded.note_api_hiccup() == "degraded", "clash hiccup stays degraded")
    expect(degraded.phase is Phase.CONNECTED, "degraded does not leave connected")
    dns = _connected()
    expect(dns.note_dns_health("fail") == "ok", "one dns fail stays quiet")
    expect(dns.degraded is False, "one dns fail is not degraded")
    expect(dns.note_dns_health("fail") == "degraded", "repeated dns fail marks degraded")
    expect(dns.phase is Phase.CONNECTED, "dns degraded stays connected")
    expect(dns.want_connected is True, "dns degraded keeps want_connected")
    dns.note_dns_health("ok")
    expect(dns.degraded is False, "dns recovery clears degraded")
    restored = ConnectionMachine()
    restored.restore_connected(5.0)
    expect(restored.phase is Phase.CONNECTED, "reattach restore is connected")
    expect(restored.want_connected is True, "reattach keeps the wish")
    gone = _connected()
    expect(gone.note_iface_gone() == "error", "iface-gone is a health loss")
    expect(gone.phase is Phase.ERROR, "iface-gone leaves connected")
    expect(gone.detail_key == "health_iface_gone", "iface-gone reason")
    expect(gone.want_connected is True, "iface-gone keeps the wish to reconnect")


def main() -> int:
    _assert_strings()
    _assert_machine()
    _assert_reconnect_policy()
    _assert_parse()
    _assert_fake_clash()
    _assert_open_traffic_stream()
    _assert_stream_not_stuck_at_zero()
    _assert_helper_stats_shape()
    print("connection state tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
