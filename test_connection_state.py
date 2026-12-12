"""Stage 5 state machine and Clash stats parsing. No TUN and no live helper."""

from __future__ import annotations

import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from connection import (
    HEALTH_INTERVAL_SEC,
    PROBE_HICCUP_LIMIT,
    PROBE_INTERVAL_SEC,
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


def _assert_machine() -> None:
    machine = _connected()
    expect(machine.status_sample(reached=False, engine_running=None) == "hiccup", "status miss is a hiccup")
    expect(machine.phase is Phase.CONNECTED, "status hiccup stays connected")
    expect(machine.note_traffic_gap() == "hiccup", "traffic gap is a hiccup")
    expect(machine.note_probe("hiccup") == "hiccup", "one probe miss is a hiccup")
    expect(machine.phase is Phase.CONNECTED, "one probe miss stays connected")
    expect(machine.note_probe("up") == "ok", "probe recovers the miss count")
    for _ in range(PROBE_HICCUP_LIMIT - 1):
        expect(machine.note_probe("hiccup") == "hiccup", "soft misses stay connected")
    expect(machine.note_probe("hiccup") == "error", "repeated probe misses drop")
    expect(machine.phase is Phase.ERROR, "drop is an error")
    expect(machine.detail_key == "path_down", "repeated misses look like no network")
    expect(machine.button_state() == "off", "error uses the off button")

    machine = _connected()
    expect(machine.note_probe("unreachable") == "hiccup", "one wifi loss is a hiccup")
    expect(machine.phase is Phase.CONNECTED, "one wifi loss stays connected")
    expect(machine.note_probe("unreachable") == "hiccup", "second wifi loss still waits")
    expect(machine.note_probe("unreachable") == "error", "third wifi loss is the error")
    expect(machine.detail_key == "path_down", "wifi text key")
    expect(machine.note_probe("up") == "recovered", "path back")
    expect(machine.phase is Phase.DISCONNECTED, "recovery allows connect")
    expect(machine.recovery_key == "path_recovered", "recovery text")
    expect(machine.request_connect() == "start", "connect after recovery")

    machine = _connected()
    expect(machine.status_sample(reached=True, engine_running=False) == "error", "engine exit")
    expect(machine.detail_key == "health_engine_dead", "engine reason")
    expect(machine.down_bps == 0 and machine.session_down == 0, "stats cleared on drop")

    machine = _connected()
    expect(
        machine.health_check(engine_alive=True, api_ok=False, adapter_present=True) == "error",
        "api health drop",
    )
    expect(machine.detail_key == "health_api_lost", "api reason")
    machine = _connected()
    expect(
        machine.health_check(engine_alive=True, api_ok=True, adapter_present=False) == "error",
        "adapter health drop",
    )
    expect(machine.detail_key == "health_adapter_gone", "adapter reason")
    healthy = judge_health(engine_alive=True, api_ok=True, adapter_present=True)
    expect(healthy.healthy and healthy.reason == "", "healthy triple")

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


def main() -> int:
    _assert_strings()
    _assert_machine()
    _assert_parse()
    _assert_fake_clash()
    _assert_open_traffic_stream()
    _assert_stream_not_stuck_at_zero()
    _assert_helper_stats_shape()
    print("connection state tests ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
