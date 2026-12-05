"""Comprehensive tests for Win32 adapter parsing, registry proxy lifecycle, and Multi-DNS racing."""

import os
import socket
import struct
import sys
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from netbonder.dns_racer import MultiDnsRacer, build_dns_query, parse_dns_response  # noqa: E402
from netbonder.win32_net import (  # noqa: E402
    classify_adapter_kind,
    cleanup_netbonder_proxy,
    enable_system_proxy,
    parse_ipconfig_text,
    restore_system_proxy,
)


class _FakeWinReg:
    """In-memory mock of winreg to test registry changes safely without mutating the host OS."""

    HKEY_CURRENT_USER = object()
    KEY_READ = 1
    KEY_WRITE = 2
    REG_DWORD = 4
    REG_SZ = 1

    def __init__(self):
        self.store = {}

    class _KeyHandle:
        def __init__(self, path):
            self.path = path

    def OpenKey(self, root, subkey, reserved=0, access=0):
        if subkey not in self.store:
            self.store[subkey] = {}
        return self._KeyHandle(subkey)

    def CreateKeyEx(self, root, subkey, reserved=0, access=0):
        if subkey not in self.store:
            self.store[subkey] = {}
        return self._KeyHandle(subkey)

    def QueryValueEx(self, key, name):
        bucket = self.store.get(key.path, {})
        if name not in bucket:
            raise FileNotFoundError(name)
        return bucket[name], 1

    def SetValueEx(self, key, name, reserved, reg_type, value):
        self.store.setdefault(key.path, {})[name] = value

    def DeleteValue(self, key, name):
        bucket = self.store.get(key.path, {})
        if name not in bucket:
            raise FileNotFoundError(name)
        del bucket[name]

    def CloseKey(self, key):
        return None


class TestWin32Adapters(unittest.TestCase):
    def test_classify_adapter_kinds(self):
        self.assertEqual(classify_adapter_kind("Ethernet", "Realtek PCIe GbE Family Controller"), "LAN Kabel")
        self.assertEqual(classify_adapter_kind("Ethernet 7", "Realtek USB GbE Family Controller #2"), "LAN Kabel")
        self.assertEqual(classify_adapter_kind("Wi-Fi", "MediaTek Wi-Fi 6E MT7922"), "Wi-Fi")
        self.assertEqual(classify_adapter_kind("Wireless LAN", "Intel Wireless-AC 9560"), "Wi-Fi")
        self.assertEqual(classify_adapter_kind("Ethernet 4", "Remote NDIS based Internet Sharing Device"), "USB Hotspot")
        self.assertEqual(classify_adapter_kind("Ethernet 5", "Apple Mobile Device Ethernet"), "USB Hotspot")
        self.assertEqual(classify_adapter_kind("Ethernet 6", "Android USB Tethering"), "USB Hotspot")

    def test_parse_ipconfig_preserves_state_and_filters_invalid(self):
        sample = """
Ethernet adapter vEthernet (WSL):

   Description . . . . . . . . . . . : Hyper-V Virtual Ethernet Adapter
   IPv4 Address. . . . . . . . . . . : 172.21.96.1(Preferred)

Ethernet adapter LoopbackTest:

   Description . . . . . . . . . . . : Loopback
   IPv4 Address. . . . . . . . . . . : 127.0.0.1

Ethernet adapter APIPA:

   Description . . . . . . . . . . . : Disconnected DHCP
   IPv4 Address. . . . . . . . . . . : 169.254.12.34

Adaptér sítě Ethernet Ethernet 3:

   Popis . . . . . . . . . . . . . . : Realtek USB GbE Family Controller
   Adresa IPv4 . . . . . . . . . . . : 192.168.1.26(Preferované)
   Výchozí brána . . . . . . . . . . : 192.168.1.4

Adaptér bezdrátové sítě LAN Wi-Fi:

   Popis . . . . . . . . . . . . . . : MediaTek Wi-Fi 6E
   Adresa IPv4 . . . . . . . . . . . : 172.26.164.165
   Výchozí brána . . . . . . . . . . : fe80::1%4
                                       172.26.164.128
"""
        ip_map = {"192.168.1.26": 11, "172.26.164.165": 4, "172.21.96.1": 63}
        prev = [{"ip": "192.168.1.26", "checked": True, "active_conns": 2, "down_mbps": 50.0, "up_mbps": 10.0, "peak_mbps": 120.0, "last_in": 100, "last_out": 50, "used_bytes": 5000, "cap_mb": 2000, "cap_exceeded": False, "history": [50.0], "ping_ms": 12.0, "jitter_ms": 1.5, "alive": True, "fail_streak": 0}]
        ads = parse_ipconfig_text(sample, ip_map, prev_adapters=prev)

        self.assertEqual(len(ads), 3)
        # Gateway adapters must be sorted before local-only adapters
        self.assertTrue(bool(ads[0]["gw"]))
        self.assertTrue(bool(ads[1]["gw"]))
        self.assertEqual(ads[2]["gw"], "")
        eth = next(a for a in ads if a["ip"] == "192.168.1.26")
        self.assertEqual(eth["if_index"], 11)
        self.assertEqual(eth["cap_mb"], 2000)
        self.assertEqual(eth["used_bytes"], 5000)
        wifi = next(a for a in ads if a["ip"] == "172.26.164.165")
        self.assertEqual(wifi["gw"], "172.26.164.128")
        self.assertEqual(wifi["kind"], "Wi-Fi")


class TestProxyRegistrySafety(unittest.TestCase):
    def test_enable_restore_and_orphan_cleanup(self):
        fake_reg = _FakeWinReg()
        inet_path = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        chrome_pol = r"Software\Policies\Google\Chrome"

        # Simulate orphaned leftover 127.0.0.1:18888 proxy from a crashed session
        fake_reg.store[inet_path] = {"ProxyEnable": 1, "ProxyServer": "127.0.0.1:18888"}
        fake_reg.store[chrome_pol] = {"QuicAllowed": 0}

        with patch("netbonder.win32_net.winreg", fake_reg), patch("netbonder.win32_net._refresh_wininet"):
            # Starting bonding must NEVER snapshot 127.0.0.1:18888 as original proxy
            prev_en, prev_srv = enable_system_proxy(18888)
            self.assertEqual(prev_en, 0)
            self.assertEqual(prev_srv, "")
            self.assertEqual(fake_reg.store[inet_path]["ProxyEnable"], 1)
            self.assertEqual(fake_reg.store[inet_path]["ProxyServer"], "127.0.0.1:18888")
            self.assertEqual(fake_reg.store[chrome_pol]["QuicAllowed"], 0)

            # Stopping bonding cleanly restores disabled proxy and removes QuicAllowed
            restore_system_proxy(prev_en, prev_srv, 18888)
            self.assertEqual(fake_reg.store[inet_path]["ProxyEnable"], 0)
            self.assertEqual(fake_reg.store[inet_path]["ProxyServer"], "")
            self.assertNotIn("QuicAllowed", fake_reg.store[chrome_pol])

            # Cleanup must also clear an orphan directly
            fake_reg.store[inet_path] = {"ProxyEnable": 1, "ProxyServer": "127.0.0.1:18888"}
            fake_reg.store[chrome_pol] = {"QuicAllowed": 0}
            cleanup_netbonder_proxy()
            self.assertEqual(fake_reg.store[inet_path]["ProxyEnable"], 0)
            self.assertEqual(fake_reg.store[inet_path]["ProxyServer"], "")
            self.assertNotIn("QuicAllowed", fake_reg.store[chrome_pol])


class TestMultiDnsRacer(unittest.TestCase):
    def test_dns_codec_edge_cases(self):
        tid, query = build_dns_query("sub.domain.test", tid=0xABCD)
        self.assertIsNone(parse_dns_response(tid, b"\x00\x01"))  # too short
        empty_resp = struct.pack("!HHHHHH", tid, 0x8180, 1, 0, 0, 0) + query[12:]
        self.assertIsNone(parse_dns_response(tid, empty_resp))

        valid_resp = (
            struct.pack("!HHHHHH", tid, 0x8180, 1, 1, 0, 0)
            + query[12:]
            + struct.pack("!HHHIH", 0xC00C, 1, 1, 120, 4)
            + socket.inet_aton("10.20.30.40")
        )
        self.assertEqual(parse_dns_response(tid, valid_resp), "10.20.30.40")

    def test_racer_ip_literal_and_cache(self):
        racer = MultiDnsRacer(ttl_seconds=60.0)
        self.assertEqual(racer.resolve_fast_sync("192.168.1.55", []), "192.168.1.55")
        racer.cache["cached.example.com"] = ("1.2.3.4", 9999999999.0)
        self.assertEqual(racer.resolve_fast_sync("cached.example.com", []), "1.2.3.4")
        self.assertGreaterEqual(racer.dns_hits, 1)


if __name__ == "__main__":
    unittest.main()
