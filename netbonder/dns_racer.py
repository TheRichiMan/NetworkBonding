"""Parallel Multi-DNS racing resolver across active WAN interfaces."""

import socket
import struct
import threading
import time

from netbonder.win32_net import bind_socket_to_interface


def build_dns_query(domain: str, tid: int = None) -> tuple:
    """Build a raw UDP DNS Type-A query packet for the given domain."""
    if tid is None:
        tid = int(time.time() * 1000) & 0xFFFF
    header = struct.pack("!HHHHHH", tid, 0x0100, 1, 0, 0, 0)
    labels = [p for p in domain.split(".") if p]
    qname = b"".join(struct.pack("B", len(p)) + p.encode("ascii") for p in labels) + b"\x00"
    question = qname + struct.pack("!HH", 1, 1)
    return tid, header + question


def parse_dns_response(tid: int, data: bytes):
    """Extract the first IPv4 Type-A answer matching transaction ID tid, or None."""
    if len(data) < 12:
        return None
    r_tid, _, qdcount, ancount, _, _ = struct.unpack("!HHHHHH", data[:12])
    if r_tid != tid or ancount == 0:
        return None

    idx = 12
    for _ in range(qdcount):
        while idx < len(data) and data[idx] != 0:
            if (data[idx] & 0xC0) == 0xC0:
                idx += 2
                break
            idx += data[idx] + 1
        else:
            idx += 1
        idx += 4

    for _ in range(ancount):
        if idx >= len(data):
            break
        if (data[idx] & 0xC0) == 0xC0:
            idx += 2
        else:
            while idx < len(data) and data[idx] != 0:
                idx += data[idx] + 1
            idx += 1
        if idx + 10 > len(data):
            break
        rtype, _, _, rdlen = struct.unpack("!HHIH", data[idx:idx + 10])
        idx += 10
        if rtype == 1 and rdlen == 4 and idx + 4 <= len(data):
            return socket.inet_ntoa(data[idx:idx + 4])
        idx += rdlen
    return None


class MultiDnsRacer:
    """Race UDP DNS queries across up to 3 active NICs with a 5-minute TTL cache."""

    def __init__(self, ttl_seconds: float = 300.0):
        self.ttl_seconds = ttl_seconds
        self.cache = {}
        self.lock = threading.Lock()
        self.dns_hits = 0
        self.last_win_ms = 0.0

    def resolve_fast_sync(self, host: str, adapters: list) -> str:
        """Resolve host to an IPv4 address using parallel interface-bound DNS probes."""
        try:
            socket.inet_aton(host)
            return host
        except Exception:
            pass

        now = time.time()
        with self.lock:
            cached = self.cache.get(host)
            if cached and cached[1] > now:
                self.dns_hits += 1
                return cached[0]

        t0 = time.perf_counter()
        tid, packet = build_dns_query(host)
        result_ip = [None]
        done_evt = threading.Event()

        dns_servers = ("1.1.1.1", "8.8.8.8")
        active_ads = [a for a in adapters if a.get("alive", True) and a.get("gw")] or adapters

        def udp_probe(ad, dns_srv):
            s = None
            try:
                s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
                s.settimeout(0.8)
                bind_socket_to_interface(s, ad["ip"], ad["if_index"])
                s.sendto(packet, (dns_srv, 53))
                resp, _ = s.recvfrom(512)
                ip = parse_dns_response(tid, resp)
                if ip and result_ip[0] is None:
                    result_ip[0] = ip
                    done_evt.set()
            except Exception:
                pass
            finally:
                if s:
                    try:
                        s.close()
                    except Exception:
                        pass

        for idx, ad in enumerate(active_ads[:3]):
            srv = dns_servers[idx % len(dns_servers)]
            threading.Thread(target=udp_probe, args=(ad, srv), daemon=True).start()

        done_evt.wait(timeout=0.85)
        winner = result_ip[0] or socket.gethostbyname(host)

        if winner:
            self.last_win_ms = (time.perf_counter() - t0) * 1000.0
            self.dns_hits += 1
            with self.lock:
                self.cache[host] = (winner, now + self.ttl_seconds)
        return winner
