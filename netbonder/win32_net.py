"""Windows networking helpers: iphlpapi counters, IP_UNICAST_IF socket binding, and proxy management."""

import ctypes
import re
import socket
import struct
import subprocess
import winreg

from netbonder.constants import DEFAULT_PROXY_HOST, DEFAULT_PROXY_PORT

IP_UNICAST_IF = 31
MAXLEN_IFDESCR = 256
MAXLEN_PHYSADDR = 8
MAX_INTERFACE_NAME_LEN = 256

_QUIC_POLICY_PATHS = (
    r"Software\Policies\Google\Chrome",
    r"Software\Policies\Microsoft\Edge",
    r"Software\Policies\BraveSoftware\Brave",
)
_INET_SETTINGS_PATH = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"


class MIB_IFROW(ctypes.Structure):
    """Win32 MIB_IFROW structure for GetIfEntry traffic counters."""

    _fields_ = [
        ("wszName", ctypes.c_wchar * MAX_INTERFACE_NAME_LEN),
        ("dwIndex", ctypes.c_ulong),
        ("dwType", ctypes.c_ulong),
        ("dwMtu", ctypes.c_ulong),
        ("dwSpeed", ctypes.c_ulong),
        ("dwPhysAddrLen", ctypes.c_ulong),
        ("bPhysAddr", ctypes.c_ubyte * MAXLEN_PHYSADDR),
        ("dwAdminStatus", ctypes.c_ulong),
        ("dwOperStatus", ctypes.c_ulong),
        ("dwLastChange", ctypes.c_ulong),
        ("dwInOctets", ctypes.c_ulong),
        ("dwInUcastPkts", ctypes.c_ulong),
        ("dwInNUcastPkts", ctypes.c_ulong),
        ("dwInDiscards", ctypes.c_ulong),
        ("dwInErrors", ctypes.c_ulong),
        ("dwInUnknownProtos", ctypes.c_ulong),
        ("dwOutOctets", ctypes.c_ulong),
        ("dwOutUcastPkts", ctypes.c_ulong),
        ("dwOutNUcastPkts", ctypes.c_ulong),
        ("dwOutDiscards", ctypes.c_ulong),
        ("dwOutErrors", ctypes.c_ulong),
        ("dwOutQLen", ctypes.c_ulong),
        ("dwDescrLen", ctypes.c_ulong),
        ("bDescr", ctypes.c_char * MAXLEN_IFDESCR),
    ]


class MIB_IPADDRROW(ctypes.Structure):
    """Win32 MIB_IPADDRROW structure for GetIpAddrTable lookups."""

    _fields_ = [
        ("dwAddr", ctypes.c_ulong),
        ("dwIndex", ctypes.c_ulong),
        ("dwMask", ctypes.c_ulong),
        ("dwBCastAddr", ctypes.c_ulong),
        ("dwReasmSize", ctypes.c_ulong),
        ("unused1", ctypes.c_ushort),
        ("wType", ctypes.c_ushort),
    ]


def get_ip_to_ifindex_map() -> dict:
    """Return a dict mapping local IPv4 address strings to Windows kernel interface indices."""
    mapping = {}
    try:
        iphlpapi = ctypes.windll.iphlpapi
        size = ctypes.c_ulong(0)
        iphlpapi.GetIpAddrTable(None, ctypes.byref(size), False)
        if size.value == 0:
            return mapping
        buf = ctypes.create_string_buffer(size.value)
        if iphlpapi.GetIpAddrTable(buf, ctypes.byref(size), False) != 0:
            return mapping
        num = struct.unpack_from("I", buf.raw, 0)[0]
        offset = 4
        row_size = ctypes.sizeof(MIB_IPADDRROW)
        for _ in range(num):
            if offset + row_size > size.value:
                break
            row = MIB_IPADDRROW.from_buffer_copy(buf.raw, offset)
            ip_str = socket.inet_ntoa(struct.pack("<I", row.dwAddr))
            mapping[ip_str] = int(row.dwIndex)
            offset += row_size
    except Exception:
        pass
    return mapping


def get_if_bytes_by_index(if_index: int):
    """Return (in_octets, out_octets) for a Windows interface index, or None on error."""
    if not if_index:
        return None
    try:
        row = MIB_IFROW()
        row.dwIndex = int(if_index)
        ret = ctypes.windll.iphlpapi.GetIfEntry(ctypes.byref(row))
        if ret == 0:
            return (int(row.dwInOctets), int(row.dwOutOctets))
    except Exception:
        pass
    return None


def bind_socket_to_interface(sock: socket.socket, ip_str: str, if_index: int) -> None:
    """Force outbound socket traffic through a specific NIC via IP_UNICAST_IF and bind."""
    if if_index:
        sock.setsockopt(socket.IPPROTO_IP, IP_UNICAST_IF, struct.pack("!I", int(if_index)))
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 524288)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 524288)
    except Exception:
        pass
    sock.bind((ip_str, 0))


def classify_adapter_kind(name: str, desc: str) -> str:
    """Classify an adapter as LAN Kabel, Wi-Fi, or USB Hotspot."""
    low = f"{name} {desc}".lower()
    if any(k in low for k in ("rndis", "apple mobile", "android", "internet sharing", "tether")):
        return "USB Hotspot"
    if any(k in low for k in ("wi-fi", "wireless", "wlan", "802.11")):
        return "Wi-Fi"
    if "usb" in low and not any(k in low for k in ("gbe", "family controller", "realtek", "asix")):
        return "USB Hotspot"
    return "LAN Kabel"


def parse_ipconfig_text(raw: str, ip_map: dict, prev_adapters=None) -> list:
    """Parse ipconfig /all text output into structured adapter dicts."""
    prev_map = {a["ip"]: a for a in (prev_adapters or [])}
    adapters = []

    current_name = None
    current_desc = ""
    current_ip = None
    current_gw = None

    def flush_current():
        if current_name and current_ip and not current_ip.startswith(("127.", "169.254.")):
            if_idx = ip_map.get(current_ip, 0)
            old = prev_map.get(current_ip)
            kind = classify_adapter_kind(current_name, current_desc or "")
            adapters.append({
                "name": current_name,
                "desc": current_desc or current_name,
                "kind": kind,
                "ip": current_ip,
                "gw": current_gw or "",
                "if_index": if_idx,
                "checked": old["checked"] if old else bool(current_gw),
                "active_conns": old["active_conns"] if old else 0,
                "down_mbps": old["down_mbps"] if old else 0.0,
                "up_mbps": old["up_mbps"] if old else 0.0,
                "peak_mbps": old["peak_mbps"] if old else 25.0,
                "last_in": old["last_in"] if old else None,
                "last_out": old["last_out"] if old else None,
                "used_bytes": old["used_bytes"] if old else 0,
                "cap_mb": old["cap_mb"] if old else 0,
                "cap_exceeded": old["cap_exceeded"] if old else False,
                "history": old["history"] if old else [0.0] * 60,
                "ping_ms": old["ping_ms"] if old else 15.0,
                "jitter_ms": old["jitter_ms"] if old else 2.0,
                "alive": old["alive"] if old else True,
                "fail_streak": old["fail_streak"] if old else 0,
            })

    prefixes = (
        "Ethernet adapter ",
        "Wireless LAN adapter ",
        "Adaptér sítě Ethernet ",
        "Adaptér bezdrátové sítě LAN ",
    )

    for line in raw.splitlines():
        line_r = line.rstrip()
        if not line_r:
            continue
        if not line_r.startswith(" ") and line_r.endswith(":"):
            flush_current()
            header = line_r[:-1]
            for prefix in prefixes:
                if header.startswith(prefix):
                    header = header[len(prefix):]
            current_name = header.strip()
            current_desc = ""
            current_ip = None
            current_gw = None
        else:
            s = line_r.strip()
            if ("Description" in s or "Popis" in s) and ":" in s:
                current_desc = s.split(":", 1)[1].strip()
            elif ("IPv4 Address" in s or "Adresa IPv4" in s) and ":" in s:
                val = s.split(":", 1)[1].strip()
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)", val)
                if m:
                    current_ip = m.group(1)
            elif ("Default Gateway" in s or "Výchozí brána" in s) and ":" in s:
                val = s.split(":", 1)[1].strip()
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)", val)
                if m:
                    current_gw = m.group(1)
            elif current_gw is None and re.match(r"^\d+\.\d+\.\d+\.\d+$", s):
                current_gw = s

    flush_current()
    adapters.sort(key=lambda a: (0 if a["gw"] else 1, a["name"]))
    return adapters


def parse_active_adapters(prev_adapters=None) -> list:
    """Query active Windows IPv4 adapters and enrich them with kernel interface indices."""
    ip_map = get_ip_to_ifindex_map()
    try:
        raw = subprocess.check_output(
            ["ipconfig", "/all"],
            creationflags=subprocess.CREATE_NO_WINDOW,
        ).decode("cp852", errors="replace")
    except Exception:
        return []
    return parse_ipconfig_text(raw, ip_map, prev_adapters=prev_adapters)


def _refresh_wininet() -> None:
    try:
        ctypes.windll.wininet.InternetSetOptionW(0, 39, 0, 0)
        ctypes.windll.wininet.InternetSetOptionW(0, 37, 0, 0)
    except Exception:
        pass


def cleanup_netbonder_proxy(proxy_addr: str = f"{DEFAULT_PROXY_HOST}:{DEFAULT_PROXY_PORT}") -> None:
    """Clear any orphaned NetBonder system proxy and browser QUIC policy entries."""
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            _INET_SETTINGS_PATH,
            0,
            winreg.KEY_READ | winreg.KEY_WRITE,
        )
        try:
            srv, _ = winreg.QueryValueEx(key, "ProxyServer")
        except Exception:
            srv = ""
        if isinstance(srv, str) and proxy_addr in srv:
            winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 0)
            winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, "")
        winreg.CloseKey(key)
        _refresh_wininet()
    except Exception:
        pass

    for pol_path in _QUIC_POLICY_PATHS:
        try:
            pk = winreg.OpenKey(winreg.HKEY_CURRENT_USER, pol_path, 0, winreg.KEY_WRITE)
            winreg.DeleteValue(pk, "QuicAllowed")
            winreg.CloseKey(pk)
        except Exception:
            pass


def enable_system_proxy(port: int = DEFAULT_PROXY_PORT) -> tuple:
    """Enable Windows system proxy pointing to 127.0.0.1:<port> and return previous (enable, server)."""
    prev_enable = 0
    prev_server = ""
    proxy_target = f"{DEFAULT_PROXY_HOST}:{port}"

    key = winreg.OpenKey(
        winreg.HKEY_CURRENT_USER,
        _INET_SETTINGS_PATH,
        0,
        winreg.KEY_READ | winreg.KEY_WRITE,
    )
    try:
        prev_enable, _ = winreg.QueryValueEx(key, "ProxyEnable")
    except Exception:
        prev_enable = 0
    try:
        prev_server, _ = winreg.QueryValueEx(key, "ProxyServer")
    except Exception:
        prev_server = ""

    # Never snapshot our own orphaned local proxy as the "original" state
    if isinstance(prev_server, str) and proxy_target in prev_server:
        prev_enable = 0
        prev_server = ""

    winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, 1)
    winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, proxy_target)
    winreg.SetValueEx(key, "ProxyOverride", 0, winreg.REG_SZ, "localhost;127.*;10.*;192.168.*;<local>")
    winreg.CloseKey(key)
    _refresh_wininet()

    # Temporarily disable UDP QUIC in Chromium browsers so multi-connection uploads use TCP proxy
    for pol_path in _QUIC_POLICY_PATHS:
        try:
            pk = winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, pol_path, 0, winreg.KEY_WRITE)
            winreg.SetValueEx(pk, "QuicAllowed", 0, winreg.REG_DWORD, 0)
            winreg.CloseKey(pk)
        except Exception:
            pass

    return int(prev_enable), str(prev_server or "")


def restore_system_proxy(prev_enable: int, prev_server: str, port: int = DEFAULT_PROXY_PORT) -> None:
    """Restore previous Windows proxy settings and remove temporary browser QUIC policy."""
    proxy_target = f"{DEFAULT_PROXY_HOST}:{port}"
    try:
        if isinstance(prev_server, str) and proxy_target in prev_server:
            prev_enable = 0
            prev_server = ""

        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            _INET_SETTINGS_PATH,
            0,
            winreg.KEY_WRITE,
        )
        winreg.SetValueEx(key, "ProxyEnable", 0, winreg.REG_DWORD, int(prev_enable))
        winreg.SetValueEx(key, "ProxyServer", 0, winreg.REG_SZ, prev_server or "")
        winreg.CloseKey(key)
        _refresh_wininet()
    except Exception:
        pass

    for pol_path in _QUIC_POLICY_PATHS:
        try:
            pk = winreg.OpenKey(winreg.HKEY_CURRENT_USER, pol_path, 0, winreg.KEY_WRITE)
            winreg.DeleteValue(pk, "QuicAllowed")
            winreg.CloseKey(pk)
        except Exception:
            pass
