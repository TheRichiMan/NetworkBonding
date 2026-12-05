"""Comprehensive tests for BondingEngine: scheduling modes, HTTP/CONNECT/SOCKS5 proxy, failover, and Turbo Downloader."""

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
import socket
import struct
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from netbonder.constants import (  # noqa: E402
    MODE_LOCAL_LB,
    MODE_REDUNDANT,
    MODE_SPEED,
    MODE_SPEED_PLUS,
)
from netbonder.engine import (  # noqa: E402
    BondingEngine,
    is_streaming_or_realtime_host,
    sanitize_filename,
)


def _make_adapter(
    name,
    ip,
    kind="LAN Kabel",
    gw="192.168.1.1",
    ping=15.0,
    jitter=2.0,
    peak=100.0,
    down=0.0,
    conns=0,
    alive=True,
    cap_exceeded=False,
):
    return {
        "name": name,
        "desc": name,
        "kind": kind,
        "ip": ip,
        "gw": gw,
        "if_index": 0,
        "checked": True,
        "active_conns": conns,
        "down_mbps": down,
        "up_mbps": 0.0,
        "peak_mbps": peak,
        "ping_ms": ping,
        "jitter_ms": jitter,
        "alive": alive,
        "cap_exceeded": cap_exceeded,
    }


_TEST_BLOB = bytes((i * 37 + 13) % 256 for i in range(131072))  # 128 KB deterministic payload


class _MockServerHandler(BaseHTTPRequestHandler):
    """Mock origin server supporting GET, Range requests (206), and relative path verification."""

    protocol_version = "HTTP/1.1"

    def do_GET(self):
        if self.path.startswith("/range-file.bin"):
            rng = self.headers.get("Range")
            total = len(_TEST_BLOB)
            if rng and rng.startswith("bytes="):
                spec = rng[6:].split(",")[0]
                s_str, e_str = spec.split("-", 1)
                start = int(s_str)
                end = int(e_str) if e_str else total - 1
                end = min(end, total - 1)
                chunk = _TEST_BLOB[start:end + 1]
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {start}-{end}/{total}")
                self.send_header("Content-Length", str(len(chunk)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(chunk)
            else:
                self.send_response(200)
                self.send_header("Content-Length", str(total))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(_TEST_BLOB)
        elif self.path.startswith("/no-range.bin"):
            body = b"SINGLE_STREAM_ONLY_PAYLOAD"
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)
        else:
            body = f"ECHO_PATH:{self.path}".encode("ascii")
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, format, *args):
        return


class TestSchedulerAllModes(unittest.TestCase):
    def setUp(self):
        self.engine = BondingEngine()

    def test_realtime_detection(self):
        self.assertTrue(is_streaming_or_realtime_host("live.twitch.tv", 443))
        self.assertTrue(is_streaming_or_realtime_host("voice.discord.media", 443))
        self.assertTrue(is_streaming_or_realtime_host("any.host", 3478))
        self.assertFalse(is_streaming_or_realtime_host("cdn.cloudflare.com", 443))

    def test_speed_plus_qos_without_game_lock(self):
        self.engine.current_mode = MODE_SPEED_PLUS
        self.engine.game_lock_enabled = False
        jittery = _make_adapter("Hotspot", "10.0.0.2", kind="USB Hotspot", ping=40.0, jitter=25.0)
        steady = _make_adapter("Fiber", "10.0.0.1", kind="LAN Kabel", ping=12.0, jitter=1.0)
        ordered = self.engine.select_optimal_adapter_order([jittery, steady], is_realtime_stream=True)
        self.assertEqual(ordered[0]["name"], "Fiber")

    def test_game_lock_forces_lan_for_realtime(self):
        self.engine.current_mode = MODE_SPEED_PLUS
        self.engine.game_lock_enabled = True
        fast_wifi = _make_adapter("Wi-Fi", "10.0.0.2", kind="Wi-Fi", ping=5.0, jitter=0.5)
        lan = _make_adapter("Ethernet", "10.0.0.1", kind="LAN Kabel", ping=20.0, jitter=2.0)
        ordered = self.engine.select_optimal_adapter_order([fast_wifi, lan], is_realtime_stream=True)
        self.assertEqual(ordered[0]["name"], "Ethernet")

    def test_speed_mode_proportional_capacity(self):
        self.engine.current_mode = MODE_SPEED
        self.engine.game_lock_enabled = False
        slow = _make_adapter("USB", "10.0.0.2", kind="USB Hotspot", peak=20.0, down=18.0, conns=4)
        fast = _make_adapter("LAN", "10.0.0.1", kind="LAN Kabel", peak=150.0, down=10.0, conns=0)
        ordered = self.engine.select_optimal_adapter_order([slow, fast], is_realtime_stream=False)
        self.assertEqual(ordered[0]["name"], "LAN")

    def test_local_lb_least_connections(self):
        self.engine.current_mode = MODE_LOCAL_LB
        busy = _make_adapter("NetA", "10.0.0.1", conns=7)
        idle = _make_adapter("NetB", "10.0.0.2", conns=1)
        ordered = self.engine.select_optimal_adapter_order([busy, idle])
        self.assertEqual(ordered[0]["name"], "NetB")

    def test_fup_cap_excludes_adapter_completely(self):
        capped = _make_adapter("Capped", "10.0.0.1", cap_exceeded=True)
        ok = _make_adapter("OK", "10.0.0.2", cap_exceeded=False)
        ordered = self.engine.select_optimal_adapter_order([capped, ok])
        self.assertEqual([a["name"] for a in ordered], ["OK"])

    def test_sanitize_filename(self):
        self.assertEqual(sanitize_filename('bad:name?*.bin'), "bad_name__.bin")


class TestProxyProtocolsAndFailover(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.origin = ThreadingHTTPServer(("127.0.0.1", 0), _MockServerHandler)
        cls.origin_port = cls.origin.server_address[1]
        cls.origin_thread = threading.Thread(target=cls.origin.serve_forever, daemon=True)
        cls.origin_thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.origin.shutdown()
        cls.origin.server_close()

    def _start_engine(self, adapters_fn, mode=MODE_SPEED_PLUS):
        eng = BondingEngine(proxy_host="127.0.0.1", proxy_port=0)
        eng.multi_dns_enabled = False
        eng.current_mode = mode
        port = eng.start(adapters_fn)
        return eng, port

    def test_http_absolute_uri_rewritten_to_relative(self):
        lo = _make_adapter("Loopback", "127.0.0.1", gw="127.0.0.1")
        eng, port = self._start_engine(lambda: [lo], mode=MODE_SPEED)
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=5.0) as s:
                req = f"GET http://127.0.0.1:{self.origin_port}/test-path?a=1 HTTP/1.1\r\nHost: 127.0.0.1:{self.origin_port}\r\nConnection: close\r\n\r\n".encode("ascii")
                s.sendall(req)
                resp = b""
                while True:
                    d = s.recv(4096)
                    if not d:
                        break
                    resp += d
                text = resp.decode("ascii", errors="ignore")
                self.assertIn("200 OK", text)
                self.assertIn("ECHO_PATH:/test-path?a=1", text)
        finally:
            eng.stop()

    def test_https_connect_tunneling(self):
        lo = _make_adapter("Loopback", "127.0.0.1", gw="127.0.0.1")
        eng, port = self._start_engine(lambda: [lo], mode=MODE_LOCAL_LB)
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=5.0) as s:
                s.sendall(f"CONNECT 127.0.0.1:{self.origin_port} HTTP/1.1\r\nHost: 127.0.0.1:{self.origin_port}\r\n\r\n".encode("ascii"))
                handshake = s.recv(1024).decode("ascii")
                self.assertIn("200 Connection Established", handshake)
                s.sendall(f"GET /connect-ok HTTP/1.1\r\nHost: 127.0.0.1:{self.origin_port}\r\nConnection: close\r\n\r\n".encode("ascii"))
                body = b""
                while True:
                    d = s.recv(4096)
                    if not d:
                        break
                    body += d
                self.assertIn(b"ECHO_PATH:/connect-ok", body)
        finally:
            eng.stop()

    def test_socks5_ipv4_and_domain_tunnel(self):
        lo = _make_adapter("Loopback", "127.0.0.1", gw="127.0.0.1")
        eng, port = self._start_engine(lambda: [lo], mode=MODE_SPEED_PLUS)
        try:
            # IPv4 atyp=1
            with socket.create_connection(("127.0.0.1", port), timeout=5.0) as s:
                s.sendall(b"\x05\x01\x00")
                self.assertEqual(s.recv(2), b"\x05\x00")
                req = b"\x05\x01\x00\x01" + socket.inet_aton("127.0.0.1") + struct.pack("!H", self.origin_port)
                s.sendall(req)
                reply = s.recv(10)
                self.assertEqual(reply[:2], b"\x05\x00")
                s.sendall(b"GET /socks-v4 HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n")
                resp = b""
                while True:
                    d = s.recv(4096)
                    if not d:
                        break
                    resp += d
                self.assertIn(b"ECHO_PATH:/socks-v4", resp)

            # Domain atyp=3 ("localhost")
            with socket.create_connection(("127.0.0.1", port), timeout=5.0) as s:
                s.sendall(b"\x05\x01\x00")
                self.assertEqual(s.recv(2), b"\x05\x00")
                dom = b"localhost"
                req = b"\x05\x01\x00\x03" + struct.pack("B", len(dom)) + dom + struct.pack("!H", self.origin_port)
                s.sendall(req)
                reply = s.recv(10)
                self.assertEqual(reply[:2], b"\x05\x00")
                s.sendall(b"GET /socks-dom HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n")
                resp = b""
                while True:
                    d = s.recv(4096)
                    if not d:
                        break
                    resp += d
                self.assertIn(b"ECHO_PATH:/socks-dom", resp)
        finally:
            eng.stop()

    @staticmethod
    def _recv_all(sock) -> bytes:
        chunks = []
        while True:
            d = sock.recv(4096)
            if not d:
                break
            chunks.append(d)
        return b"".join(chunks)

    def test_instant_failover_and_redundant_race(self):
        broken = _make_adapter("BrokenNIC", "192.0.2.1", kind="LAN Kabel", peak=500.0, down=0.0, ping=1.0)
        healthy = _make_adapter("HealthyLoopback", "127.0.0.1", kind="Wi-Fi", peak=100.0, down=0.0, ping=10.0)

        # Failover in Speed Mode
        eng, port = self._start_engine(lambda: [broken, healthy], mode=MODE_SPEED)
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=6.0) as s:
                s.sendall(f"GET http://127.0.0.1:{self.origin_port}/failover HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode("ascii"))
                resp = self._recv_all(s)
                self.assertIn(b"ECHO_PATH:/failover", resp)
                self.assertGreaterEqual(eng.failover_events, 1)
        finally:
            eng.stop()

        # Redundant Racing mode with one failing leg and one winning leg
        eng_r, port_r = self._start_engine(lambda: [broken, healthy], mode=MODE_REDUNDANT)
        try:
            with socket.create_connection(("127.0.0.1", port_r), timeout=6.0) as s:
                s.sendall(f"GET http://127.0.0.1:{self.origin_port}/race HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n".encode("ascii"))
                resp = self._recv_all(s)
                self.assertIn(b"ECHO_PATH:/race", resp)
                self.assertGreaterEqual(eng_r.redundant_wins, 1)
        finally:
            eng_r.stop()

    def test_turbo_downloader_range_striping_and_fallback(self):
        lo = _make_adapter("Loopback", "127.0.0.1", gw="127.0.0.1")
        eng = BondingEngine()
        progress_updates = []

        with tempfile.TemporaryDirectory() as tmpdir:
            dl_dir = os.path.join(tmpdir, "Downloads")
            os.makedirs(dl_dir, exist_ok=True)
            with patch("os.path.expanduser", return_value=tmpdir):
                # 1. Parallel Range Striping (8 threads)
                url = f"http://127.0.0.1:{self.origin_port}/range-file.bin"
                save_path, fname, avg_mbps = eng.download_file_multiwan(
                    url, [lo, lo], 8, progress_cb=lambda pct, *_: progress_updates.append(pct)
                )
                self.assertEqual(fname, "range-file.bin")
                self.assertGreater(avg_mbps, 0.0)
                with open(save_path, "rb") as f:
                    self.assertEqual(f.read(), _TEST_BLOB)

                # 2. Fallback when server has no Content-Range
                url_nr = f"http://127.0.0.1:{self.origin_port}/no-range.bin"
                save_nr, fname_nr, _ = eng.download_file_multiwan(url_nr, [lo], 8)
                self.assertEqual(fname_nr, "no-range.bin")
                with open(save_nr, "rb") as f:
                    self.assertEqual(f.read(), b"SINGLE_STREAM_ONLY_PAYLOAD")


if __name__ == "__main__":
    unittest.main()
