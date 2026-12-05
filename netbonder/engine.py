"""Core Multi-WAN BondingEngine: HTTP/HTTPS/SOCKS5 proxy, QoS scheduler, Turbo Downloader, and Speedtest."""

import asyncio
import os
import re
import socket
import ssl
import struct
import threading
import time
import urllib.parse

from netbonder.constants import (
    DEFAULT_PROXY_HOST,
    DEFAULT_PROXY_PORT,
    MODE_LOCAL_LB,
    MODE_REDUNDANT,
    MODE_SPEED,
    MODE_SPEED_PLUS,
    REALTIME_PORTS,
    STREAMING_AND_GAME_PATTERNS,
)
from netbonder.dns_racer import MultiDnsRacer
from netbonder.win32_net import bind_socket_to_interface


def is_streaming_or_realtime_host(host: str, port: int) -> bool:
    """Return True if host or port matches live streaming, voice calls, or online gaming."""
    if port in REALTIME_PORTS:
        return True
    if not host:
        return False
    h = host.lower()
    return any(pat in h for pat in STREAMING_AND_GAME_PATTERNS)


def sanitize_filename(name: str) -> str:
    """Sanitize a URL path segment into a safe Windows filename."""
    cleaned = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name or "").strip(" .")
    return cleaned or f"NetBonder_{int(time.time())}.bin"


class BondingEngine:
    """Multi-WAN asynchronous proxy dispatcher, connection racer, and bandwidth aggregator."""

    def __init__(self, log_fn=None, proxy_host: str = DEFAULT_PROXY_HOST, proxy_port: int = DEFAULT_PROXY_PORT):
        self.log_fn = log_fn or (lambda msg: None)
        self.proxy_host = proxy_host
        self.proxy_port = proxy_port

        self.is_running = False
        self.current_mode = MODE_SPEED_PLUS
        self.game_lock_enabled = True
        self.multi_dns_enabled = True

        self.adapters_provider = lambda: []
        self.dns_racer = MultiDnsRacer()

        self.rr_counter = 0
        self.qos_priority_streams = 0
        self.redundant_wins = 0
        self.failover_events = 0
        self.range_striped_chunks = 0

        self.loop = None
        self.server_thread = None
        self.proxy_server = None
        self._ready_event = threading.Event()

    def select_optimal_adapter_order(self, candidates_pool: list, is_realtime_stream: bool = False) -> list:
        """Order candidate adapters based on bonding mode, health, Game Lock, and FUP limits."""
        pool = [a for a in candidates_pool if a.get("alive", True) and not a.get("cap_exceeded", False)]
        if not pool:
            pool = [a for a in candidates_pool if not a.get("cap_exceeded", False)]
        if not pool:
            return []

        self.rr_counter += 1
        n = len(pool)
        rotated = [pool[(self.rr_counter + i) % n] for i in range(n)]

        if self.game_lock_enabled and is_realtime_stream:
            rotated.sort(key=lambda a: (0 if "LAN" in a.get("kind", "") else 1, a["ping_ms"] + a["jitter_ms"]))
            return rotated

        if self.current_mode == MODE_LOCAL_LB:
            rotated.sort(key=lambda a: a["active_conns"])
            return rotated

        if is_realtime_stream and self.current_mode == MODE_SPEED_PLUS:
            rotated.sort(key=lambda a: (a["ping_ms"] + a["jitter_ms"] * 2.0) + (a["active_conns"] * 4.0))
            return rotated

        # Speed Mode (and bulk downloads in Speed+): distribute proportionally to link capacity & latency
        def speed_score(a):
            cap = max(15.0, a["peak_mbps"])
            current_load = a["down_mbps"] + a["up_mbps"] + (a["active_conns"] * 3.5)
            return (current_load / cap) + (a["ping_ms"] / 500.0)

        rotated.sort(key=speed_score)
        return rotated

    def start(self, adapters_provider, wait_ready: float = 2.0) -> int:
        """Start the local Multi-WAN proxy listener in a background asyncio thread; returns bound port."""
        if self.is_running:
            return self.proxy_port
        self.adapters_provider = adapters_provider
        self.is_running = True
        self._ready_event.clear()
        self.loop = asyncio.new_event_loop()
        self.server_thread = threading.Thread(target=self._run_asyncio_server, daemon=True)
        self.server_thread.start()
        self._ready_event.wait(timeout=wait_ready)
        return self.proxy_port

    def stop(self) -> None:
        """Stop the local Multi-WAN proxy listener cleanly."""
        self.is_running = False
        if self.loop:
            try:
                self.loop.call_soon_threadsafe(self._shutdown_in_loop)
            except Exception:
                pass
        if self.server_thread and self.server_thread.is_alive():
            self.server_thread.join(timeout=2.0)
        self.proxy_server = None
        self.loop = None

    def _shutdown_in_loop(self) -> None:
        if self.proxy_server:
            try:
                self.proxy_server.close()
            except Exception:
                pass
        if self.loop:
            self.loop.stop()

    def _run_asyncio_server(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            coro = asyncio.start_server(self.handle_client, self.proxy_host, self.proxy_port, backlog=512)
            self.proxy_server = self.loop.run_until_complete(coro)
            sockets = self.proxy_server.sockets or []
            if sockets:
                self.proxy_port = sockets[0].getsockname()[1]
            self._ready_event.set()
            self.loop.run_forever()
        except Exception as exc:
            self._ready_event.set()
            self.log_fn(f"Chyba proxy serveru: {exc}")
        finally:
            if self.proxy_server:
                try:
                    self.proxy_server.close()
                    self.loop.run_until_complete(self.proxy_server.wait_closed())
                except Exception:
                    pass
            try:
                pending = [t for t in asyncio.all_tasks(self.loop) if not t.done()]
                for t in pending:
                    t.cancel()
                if pending:
                    self.loop.run_until_complete(asyncio.gather(*pending, return_exceptions=True))
                self.loop.close()
            except Exception:
                pass

    async def _connect_single_adapter(self, adapter: dict, target_addr: tuple, timeout: float = 7.0) -> tuple:
        sock = None
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            bind_socket_to_interface(sock, adapter["ip"], adapter["if_index"])
            sock.setblocking(False)
            adapter["active_conns"] += 1
            await asyncio.wait_for(self.loop.sock_connect(sock, target_addr), timeout=timeout)
            reader, writer = await asyncio.open_connection(sock=sock)
            return reader, writer, adapter
        except Exception:
            if adapter and adapter["active_conns"] > 0:
                adapter["active_conns"] -= 1
            if sock:
                try:
                    sock.close()
                except Exception:
                    pass
            raise

    async def connect_bound(self, host: str, port: int) -> tuple:
        """Establish an outbound TCP connection bound to the optimal WAN interface(s)."""
        is_stream = is_streaming_or_realtime_host(host, port)
        if is_stream:
            self.qos_priority_streams += 1

        pool = self.adapters_provider()
        candidates = self.select_optimal_adapter_order(pool, is_realtime_stream=is_stream)
        if not candidates:
            raise OSError("No active adapters selected")

        if self.multi_dns_enabled:
            resolved_ip = await self.loop.run_in_executor(None, self.dns_racer.resolve_fast_sync, host, candidates)
            target_addr = (resolved_ip, port)
        else:
            infos = await self.loop.getaddrinfo(host, port, family=socket.AF_INET, type=socket.SOCK_STREAM)
            if not infos:
                raise OSError(f"Host not found: {host}")
            target_addr = infos[0][4]

        use_redundant_race = False
        if self.current_mode == MODE_REDUNDANT and len(candidates) >= 2:
            use_redundant_race = True
        elif self.current_mode == MODE_SPEED_PLUS and is_stream and len(candidates) >= 2 and not self.game_lock_enabled:
            use_redundant_race = True

        if use_redundant_race:
            race_links = candidates[:3]
            tasks = [
                asyncio.create_task(self._connect_single_adapter(ad, target_addr, timeout=5.0))
                for ad in race_links
            ]
            winner = None
            pending = set(tasks)
            while pending:
                done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
                for d in done:
                    if d.exception() is None and winner is None:
                        winner = d.result()
                        self.redundant_wins += 1
                        break
                if winner is not None:
                    for p in pending:
                        p.cancel()
                    for d in done:
                        if d.exception() is None and d.result() != winner:
                            _, w_loser, ad_loser = d.result()
                            if ad_loser["active_conns"] > 0:
                                ad_loser["active_conns"] -= 1
                            try:
                                w_loser.close()
                            except Exception:
                                pass
                    return winner

        for adapter in candidates:
            try:
                return await self._connect_single_adapter(adapter, target_addr, timeout=7.5)
            except Exception:
                self.failover_events += 1
                continue

        raise OSError(f"Cannot connect to {host}:{port}")

    async def handle_client(self, client_reader, client_writer) -> None:
        """Handle incoming SOCKS5, HTTPS CONNECT, or plain HTTP proxy sessions."""
        adapter = None
        remote_writer = None
        is_vip = False
        try:
            data = await asyncio.wait_for(client_reader.read(8192), timeout=10.0)
            if not data:
                return

            if data[0] == 5:
                client_writer.write(b"\x05\x00")
                await client_writer.drain()
                req = await asyncio.wait_for(client_reader.read(512), timeout=10.0)
                if len(req) < 7 or req[1] != 1:
                    return
                atyp = req[3]
                if atyp == 1:
                    host = socket.inet_ntoa(req[4:8])
                    port = struct.unpack("!H", req[8:10])[0]
                elif atyp == 3:
                    ln = req[4]
                    host = req[5:5 + ln].decode("ascii", errors="ignore")
                    port = struct.unpack("!H", req[5 + ln:7 + ln])[0]
                else:
                    return
                is_vip = is_streaming_or_realtime_host(host, port)
                remote_reader, remote_writer, adapter = await self.connect_bound(host, port)
                client_writer.write(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
                await client_writer.drain()
                await self.relay_both(client_reader, client_writer, remote_reader, remote_writer, is_vip)
                return

            head_end = data.find(b"\r\n")
            if head_end < 0:
                return
            first_line = data[:head_end].decode("ascii", errors="ignore")
            parts = first_line.split(" ")
            if len(parts) < 3:
                return
            method, target, version = parts[0].upper(), parts[1], parts[2]

            if method == "CONNECT":
                if ":" in target:
                    host, p_str = target.split(":", 1)
                    port = int(p_str)
                else:
                    host, port = target, 443
                is_vip = is_streaming_or_realtime_host(host, port)
                remote_reader, remote_writer, adapter = await self.connect_bound(host, port)
                client_writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
                await client_writer.drain()
                await self.relay_both(client_reader, client_writer, remote_reader, remote_writer, is_vip)
            else:
                host = None
                port = 80
                forward_data = data
                if target.startswith("http://"):
                    rest = target[7:]
                    slash = rest.find("/")
                    host_port = rest[:slash] if slash >= 0 else rest
                    path = rest[slash:] if slash >= 0 else "/"
                    if ":" in host_port:
                        host, p_str = host_port.split(":", 1)
                        port = int(p_str)
                    else:
                        host = host_port
                    new_first = f"{method} {path} {version}".encode("ascii")
                    forward_data = new_first + data[head_end:]
                else:
                    for line in data.split(b"\r\n"):
                        if line.lower().startswith(b"host:"):
                            hp = line[5:].strip().decode("ascii", errors="ignore")
                            if ":" in hp:
                                host, p_str = hp.split(":", 1)
                                port = int(p_str)
                            else:
                                host = hp
                            break

                if not host:
                    return

                if b"Range: bytes=" in data:
                    self.range_striped_chunks += 1

                is_vip = is_streaming_or_realtime_host(host, port)
                remote_reader, remote_writer, adapter = await self.connect_bound(host, port)
                remote_writer.write(forward_data)
                await remote_writer.drain()
                await self.relay_both(client_reader, client_writer, remote_reader, remote_writer, is_vip)
        except Exception:
            pass
        finally:
            if adapter and adapter["active_conns"] > 0:
                adapter["active_conns"] -= 1
            if remote_writer:
                try:
                    remote_writer.close()
                except Exception:
                    pass
            try:
                client_writer.close()
            except Exception:
                pass

    async def relay_both(self, r1, w1, r2, w2, is_vip: bool = False) -> None:
        """Bidirectionally pipe data between local client and remote server."""
        chunk_size = 16384 if (is_vip and self.current_mode == MODE_SPEED_PLUS) else 65536

        async def pipe(src, dst):
            try:
                while self.is_running:
                    buf = await src.read(chunk_size)
                    if not buf:
                        break
                    dst.write(buf)
                    await dst.drain()
                    if not is_vip and self.current_mode == MODE_SPEED_PLUS and self.qos_priority_streams > 0:
                        await asyncio.sleep(0)
            except Exception:
                pass

        t1 = asyncio.create_task(pipe(r1, w2))
        t2 = asyncio.create_task(pipe(r2, w1))
        await asyncio.wait([t1, t2], return_when=asyncio.FIRST_COMPLETED)
        t1.cancel()
        t2.cancel()

    def open_bound_http_connection(self, adapter: dict, parsed_url, timeout: float = 8.0):
        """Open a raw TCP/TLS socket bound to a specific adapter for Turbo Downloader."""
        scheme = parsed_url.scheme.lower()
        host = parsed_url.hostname
        port = parsed_url.port or (443 if scheme == "https" else 80)
        target_ip = self.dns_racer.resolve_fast_sync(host, [adapter])

        raw_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        raw_sock.settimeout(timeout)
        raw_sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        bind_socket_to_interface(raw_sock, adapter["ip"], adapter["if_index"])
        raw_sock.connect((target_ip, port))

        if scheme == "https":
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            return ctx.wrap_socket(raw_sock, server_hostname=host)
        return raw_sock

    @staticmethod
    def read_http_headers(sock) -> tuple:
        """Read HTTP response headers and return (header_text, remaining_body_bytes)."""
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = sock.recv(4096)
            if not chunk:
                break
            buf += chunk
            if len(buf) > 65536:
                break
        sep = buf.find(b"\r\n\r\n")
        if sep < 0:
            return "", b""
        return buf[:sep].decode("latin1", errors="ignore"), buf[sep + 4:]

    def download_file_multiwan(self, url: str, adapters_list: list, num_threads: int, progress_cb=None) -> tuple:
        """Download a single file in parallel HTTP Range chunks distributed across all selected adapters."""
        t0 = time.time()
        parsed = urllib.parse.urlparse(url)
        path_query = (parsed.path or "/") + (("?" + parsed.query) if parsed.query else "")
        raw_name = os.path.basename(parsed.path)
        if not raw_name or raw_name.startswith("__down"):
            raw_name = f"SpeedFile_{int(time.time())}.bin"
        filename = sanitize_filename(raw_name)

        downloads_dir = os.path.join(os.path.expanduser("~"), "Downloads")
        if not os.path.isdir(downloads_dir):
            downloads_dir = os.path.abspath(".")
        save_path = os.path.join(downloads_dir, filename)

        probe_ad = adapters_list[0]
        s = self.open_bound_http_connection(probe_ad, parsed)
        req = (
            f"GET {path_query} HTTP/1.1\r\n"
            f"Host: {parsed.hostname}\r\n"
            f"User-Agent: Mozilla/5.0 NetBonderTurbo/1.0\r\n"
            f"Range: bytes=0-0\r\n"
            f"Connection: close\r\n\r\n"
        ).encode("ascii")
        s.sendall(req)
        hdr_text, _ = self.read_http_headers(s)
        s.close()

        total_size = 0
        supports_range = False
        m_cr = re.search(r"Content-Range:\s*bytes\s+\d+-\d+/(\d+)", hdr_text, re.IGNORECASE)
        if m_cr:
            total_size = int(m_cr.group(1))
            supports_range = True
        else:
            m_cl = re.search(r"Content-Length:\s*(\d+)", hdr_text, re.IGNORECASE)
            if m_cl:
                total_size = int(m_cl.group(1))

        if total_size <= 0 or not supports_range:
            num_threads = 1
        else:
            self.log_fn(
                f"TURBO DOWNLOADER: '{filename}' ({total_size / (1024 * 1024):.1f} MB) -> {num_threads} částí přes {len(adapters_list)} sítě."
            )

        with open(save_path, "wb") as f:
            if total_size > 0:
                f.truncate(total_size)

        downloaded_lock = threading.Lock()
        downloaded_bytes = [0]
        file_lock = threading.Lock()

        if total_size > 0 and num_threads > 1:
            chunk_size = total_size // num_threads
            ranges = [
                (i, i * chunk_size, (total_size - 1) if (i == num_threads - 1) else ((i + 1) * chunk_size - 1))
                for i in range(num_threads)
            ]
        else:
            ranges = [(0, 0, total_size - 1 if total_size > 0 else -1)]

        def download_chunk(chunk_id, start_b, end_b):
            ad = adapters_list[chunk_id % len(adapters_list)]
            sock = None
            try:
                ad["active_conns"] += 1
                sock = self.open_bound_http_connection(ad, parsed, timeout=12.0)
                range_hdr = f"Range: bytes={start_b}-{end_b}\r\n" if end_b >= start_b and end_b >= 0 else ""
                req_c = (
                    f"GET {path_query} HTTP/1.1\r\n"
                    f"Host: {parsed.hostname}\r\n"
                    f"User-Agent: Mozilla/5.0 NetBonderTurbo/1.0\r\n"
                    f"{range_hdr}"
                    f"Connection: close\r\n\r\n"
                ).encode("ascii")
                sock.sendall(req_c)
                _, initial_body = self.read_http_headers(sock)

                offset = start_b
                expected = (end_b - start_b + 1) if (end_b >= start_b and end_b >= 0) else None
                got = 0

                if initial_body:
                    write_data = initial_body[:expected] if expected is not None else initial_body
                    with file_lock:
                        with open(save_path, "r+b") as fp:
                            fp.seek(offset)
                            fp.write(write_data)
                    offset += len(write_data)
                    got += len(write_data)
                    with downloaded_lock:
                        downloaded_bytes[0] += len(write_data)

                while expected is None or got < expected:
                    buf = sock.recv(65536)
                    if not buf:
                        break
                    if expected is not None and got + len(buf) > expected:
                        buf = buf[:expected - got]
                    with file_lock:
                        with open(save_path, "r+b") as fp:
                            fp.seek(offset)
                            fp.write(buf)
                    offset += len(buf)
                    got += len(buf)
                    with downloaded_lock:
                        downloaded_bytes[0] += len(buf)
            except Exception:
                pass
            finally:
                if ad["active_conns"] > 0:
                    ad["active_conns"] -= 1
                if sock:
                    try:
                        sock.close()
                    except Exception:
                        pass

        workers = [threading.Thread(target=download_chunk, args=r, daemon=True) for r in ranges]
        for w in workers:
            w.start()

        while any(w.is_alive() for w in workers):
            done_b = downloaded_bytes[0]
            dt = max(0.1, time.time() - t0)
            mbps = (done_b * 8.0) / (dt * 1_000_000.0)
            pct = (done_b * 100.0 / total_size) if total_size > 0 else 50.0
            if progress_cb:
                progress_cb(pct, done_b, total_size, mbps, filename)
            time.sleep(0.25)

        dt = max(0.2, time.time() - t0)
        final_b = downloaded_bytes[0]
        avg_mbps = (final_b * 8.0) / (dt * 1_000_000.0)
        return save_path, filename, avg_mbps

    def run_dual_speedtest(self, adapters_list: list, status_cb=None) -> tuple:
        """Run parallel Multi-WAN Download (6s) and Upload (6s) tests across selected adapters."""
        bytes_lock = threading.Lock()
        dl_totals = {a["ip"]: 0 for a in adapters_list}
        ul_totals = {a["ip"]: 0 for a in adapters_list}

        target_ip = self.dns_racer.resolve_fast_sync("speed.cloudflare.com", adapters_list)

        # Phase 1: Download
        stop_dl = time.time() + 6.0

        def dl_worker(adapter):
            while time.time() < stop_dl:
                s = None
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s.settimeout(4.0)
                    bind_socket_to_interface(s, adapter["ip"], adapter["if_index"])
                    adapter["active_conns"] += 1
                    s.connect((target_ip, 80))
                    req = b"GET /__down?bytes=25000000 HTTP/1.1\r\nHost: speed.cloudflare.com\r\nUser-Agent: NetBonder/1.0\r\nConnection: keep-alive\r\n\r\n"
                    s.sendall(req)
                    while time.time() < stop_dl:
                        chunk = s.recv(65536)
                        if not chunk:
                            break
                        with bytes_lock:
                            dl_totals[adapter["ip"]] += len(chunk)
                except Exception:
                    break
                finally:
                    if adapter["active_conns"] > 0:
                        adapter["active_conns"] -= 1
                    if s:
                        try:
                            s.close()
                        except Exception:
                            pass

        threads = [threading.Thread(target=dl_worker, args=(ad,), daemon=True) for ad in adapters_list for _ in range(4)]
        t0_dl = time.time()
        for t_w in threads:
            t_w.start()
        for t_w in threads:
            t_w.join()
        dt_dl = max(1.0, time.time() - t0_dl)

        # Phase 2: Upload
        if status_cb:
            status_cb(f"Fáze 2/2: Měřím Spojený UPLOAD ({len(adapters_list)} sítě)...")
        self.log_fn("Fáze 2/2: Spouštím paralelní Multi-WAN UPLOAD test přes všechny sítě...")
        stop_ul = time.time() + 6.0
        ul_payload = b"U" * 65536

        def ul_worker(adapter):
            while time.time() < stop_ul:
                s = None
                try:
                    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                    s.settimeout(4.0)
                    bind_socket_to_interface(s, adapter["ip"], adapter["if_index"])
                    adapter["active_conns"] += 1
                    s.connect((target_ip, 80))
                    hdr = b"POST /__up HTTP/1.1\r\nHost: speed.cloudflare.com\r\nUser-Agent: NetBonder/1.0\r\nContent-Length: 20000000\r\nConnection: keep-alive\r\n\r\n"
                    s.sendall(hdr)
                    sent_req = 0
                    while time.time() < stop_ul and sent_req < 20000000:
                        s.sendall(ul_payload)
                        sent_req += len(ul_payload)
                        with bytes_lock:
                            ul_totals[adapter["ip"]] += len(ul_payload)
                except Exception:
                    break
                finally:
                    if adapter["active_conns"] > 0:
                        adapter["active_conns"] -= 1
                    if s:
                        try:
                            s.close()
                        except Exception:
                            pass

        ul_threads = [threading.Thread(target=ul_worker, args=(ad,), daemon=True) for ad in adapters_list for _ in range(3)]
        t0_ul = time.time()
        for t_w in ul_threads:
            t_w.start()
        for t_w in ul_threads:
            t_w.join()
        dt_ul = max(1.0, time.time() - t0_ul)

        dl_parts = []
        grand_dl = 0.0
        grand_ul = 0.0
        for ad in adapters_list:
            m_dl = (dl_totals[ad["ip"]] * 8.0) / (dt_dl * 1_000_000.0)
            m_ul = (ul_totals[ad["ip"]] * 8.0) / (dt_ul * 1_000_000.0)
            grand_dl += m_dl
            grand_ul += m_ul
            dl_parts.append(f"{ad['name']}: DL {m_dl:.1f}M / UL {m_ul:.1f}M")

        return grand_dl, grand_ul, "  +  ".join(dl_parts)
