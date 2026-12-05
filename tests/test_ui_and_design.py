"""Comprehensive UI, Modern XP Design, Responsiveness, and Widget Telemetry tests."""

import os
import sys
import tkinter as tk
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from netbonder.constants import (  # noqa: E402
    C_BAR_BLUE,
    C_BAR_GREEN,
    C_PANEL,
    MODE_LOCAL_LB,
    MODE_REDUNDANT,
    MODE_SPEED,
    MODE_SPEED_PLUS,
)
from netbonder.ui import (  # noqa: E402
    MiniHudWidget,
    NetBonderApp,
    XpCard,
    draw_segmented_bar,
)


def _sample_adapters():
    return [
        {
            "name": "Ethernet 3",
            "desc": "Realtek USB GbE Family Controller",
            "kind": "LAN Kabel",
            "ip": "192.168.1.26",
            "gw": "192.168.1.4",
            "if_index": 11,
            "checked": True,
            "active_conns": 2,
            "down_mbps": 85.4,
            "up_mbps": 14.2,
            "peak_mbps": 120.0,
            "last_in": 1_000_000,
            "last_out": 200_000,
            "used_bytes": 10 * 1024 * 1024,
            "cap_mb": 0,
            "cap_exceeded": False,
            "history": [80.0] * 60,
            "ping_ms": 14.0,
            "jitter_ms": 1.5,
            "alive": True,
            "fail_streak": 0,
        },
        {
            "name": "Wi-Fi",
            "desc": "MediaTek Wi-Fi 6E",
            "kind": "Wi-Fi",
            "ip": "172.26.164.165",
            "gw": "172.26.164.128",
            "if_index": 4,
            "checked": True,
            "active_conns": 1,
            "down_mbps": 24.6,
            "up_mbps": 6.8,
            "peak_mbps": 40.0,
            "last_in": 500_000,
            "last_out": 100_000,
            "used_bytes": 5 * 1024 * 1024,
            "cap_mb": 100,
            "cap_exceeded": False,
            "history": [25.0] * 60,
            "ping_ms": 28.0,
            "jitter_ms": 4.0,
            "alive": True,
            "fail_streak": 0,
        },
        {
            "name": "vEthernet (WSL (Hyper-V firewall))",
            "desc": "Hyper-V Virtual Ethernet Adapter",
            "kind": "LAN Kabel",
            "ip": "172.21.96.1",
            "gw": "",
            "if_index": 63,
            "checked": False,
            "active_conns": 0,
            "down_mbps": 0.0,
            "up_mbps": 0.0,
            "peak_mbps": 25.0,
            "last_in": 0,
            "last_out": 0,
            "used_bytes": 0,
            "cap_mb": 0,
            "cap_exceeded": False,
            "history": [0.0] * 60,
            "ping_ms": 15.0,
            "jitter_ms": 2.0,
            "alive": True,
            "fail_streak": 0,
        },
    ]


class TestModernXpDesignComponents(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.root.geometry("420x200+32000+32000")
        self.root.update()

    def tearDown(self):
        if self.root.winfo_exists():
            self.root.destroy()

    def test_xp_card_gradient_header_and_panel_colors(self):
        card = XpCard(self.root, "Test Karta", right_text="4 SÍTÍ", icon="🌐")
        card.pack(fill="both", expand=True)
        self.root.geometry("420x200+32000+32000")
        self.root.update()

        self.assertEqual(card.body["bg"], C_PANEL)
        items = card.hdr_cv.find_all()
        self.assertGreaterEqual(len(items), 30)

        card.set_right_text("5 SÍTÍ")
        texts = [card.hdr_cv.itemcget(i, "text") for i in card.hdr_cv.find_all() if card.hdr_cv.type(i) == "text"]
        self.assertIn("5 SÍTÍ", texts)

    def test_segmented_progress_bar_blocks_and_text_backdrop(self):
        cv = tk.Canvas(self.root, width=160, height=16, bg="#FFFFFF")
        cv.pack()
        self.root.update()

        draw_segmented_bar(cv, 0.0, C_BAR_BLUE)
        self.assertEqual(len(cv.find_all()), 0)

        draw_segmented_bar(cv, 0.75, C_BAR_GREEN, show_pct="75%")
        items = cv.find_all()
        rects = [i for i in items if cv.type(i) == "rectangle"]
        texts = [cv.itemcget(i, "text") for i in items if cv.type(i) == "text"]
        self.assertGreater(len(rects), 5)
        self.assertEqual(texts, ["75%"])


class TestResponsiveUiAndBehavior(unittest.TestCase):
    def setUp(self):
        self.root = tk.Tk()
        self.fake_ads = _sample_adapters()

        self.patchers = [
            patch("netbonder.ui.cleanup_netbonder_proxy"),
            patch("netbonder.ui.parse_active_adapters", side_effect=lambda prev=None: self.fake_ads),
            patch("netbonder.ui.get_if_bytes_by_index", return_value=None),
            patch("netbonder.ui.enable_system_proxy", return_value=(0, "")),
            patch("netbonder.ui.restore_system_proxy"),
        ]
        for p in self.patchers:
            p.start()

        self.app = NetBonderApp(
            self.root,
            enable_tray=False,
            enable_health_thread=False,
            auto_show=False,
            start_stats_loop=False,
        )
        # Position off-screen so real layout geometry & winfo_ismapped() work without flashing on user's monitor
        self.root.geometry("1100x760+32000+32000")
        self.root.update_idletasks()
        self.root.update()

    def tearDown(self):
        self.app.quit_completely(exit_process=False)
        for p in self.patchers:
            p.stop()

    def test_responsive_two_col_and_one_col_with_bottom_bar_always_visible(self):
        # 1. Wide desktop layout -> 2 columns, subtitle visible, bottom bar inside window
        self.root.geometry("1100x760+32000+32000")
        self.root.update()
        self.app._on_center_resize()
        self.root.update()

        self.assertEqual(self.app._layout_cols, 2)
        self.assertTrue(self.app.lbl_subtitle.winfo_ismapped())
        self.assertLessEqual(self.app.bot_bar.winfo_y() + self.app.bot_bar.winfo_height(), self.root.winfo_height() + 2)
        self.assertGreater(self.app.btn_main_toggle.winfo_width(), 50)
        self.assertGreater(self.app.btn_hud.winfo_width(), 40)

        # 2. Compact/narrow window -> switches to 1 column, hides subtitle, bottom bar STILL visible!
        self.root.geometry("700x480+32000+32000")
        self.root.update()
        self.app._on_center_resize()
        self.root.update()

        self.assertEqual(self.app._layout_cols, 1)
        self.assertFalse(self.app.lbl_subtitle.winfo_ismapped())
        self.assertTrue(self.app.main_vsb.winfo_ismapped())
        self.assertLessEqual(self.app.bot_bar.winfo_y() + self.app.bot_bar.winfo_height(), self.root.winfo_height() + 2)
        self.assertTrue(self.app.btn_main_toggle.winfo_ismapped())

    def test_table_header_alignment_matches_long_adapter_row(self):
        self.root.geometry("1100x760+32000+32000")
        self.root.update()
        self.app._sync_table_header_widths()
        self.root.update()

        # Verify every column header aligns cleanly with cell column 0..7 in tbl_inner
        for c_i in range(8):
            hdr_box = self.app.tbl_hdr.grid_bbox(c_i, 0)
            cell_box = self.app.tbl_inner.grid_bbox(c_i, 2)  # row 2 = vEthernet long name
            self.assertEqual(hdr_box[0], cell_box[0], f"Column {c_i} X start mismatch")
            self.assertEqual(hdr_box[2], cell_box[2], f"Column {c_i} width mismatch")

    def test_mode_switching_updates_buttons_and_engine(self):
        for mode_key in (MODE_SPEED, MODE_REDUNDANT, MODE_LOCAL_LB, MODE_SPEED_PLUS):
            self.app.set_mode(mode_key)
            self.assertEqual(self.app.engine.current_mode, mode_key)
            self.assertEqual(self.app.mode_buttons[mode_key]["relief"], "sunken")
            self.assertEqual(self.app.mode_buttons[mode_key]["bg"], "#1744B8")

    def test_hud_toggle_and_log_window(self):
        self.assertFalse(self.app.hud.visible)
        self.app.toggle_hud()
        self.assertTrue(self.app.hud.visible)
        self.assertIn("ZAP", self.app.btn_hud["text"])
        self.app.hud.update_text("DL: 120.0 Mbps")
        self.assertEqual(self.app.hud.lbl_hud["text"], "DL: 120.0 Mbps")
        self.app.toggle_hud()
        self.assertFalse(self.app.hud.visible)

        self.app.open_log_window()
        self.assertIsNotNone(self.app.log_win)
        self.assertTrue(self.app.log_win.winfo_exists())
        self.app.log_win.destroy()

    def test_fup_cap_auto_disconnects_adapter_in_stats_loop(self):
        wifi = self.fake_ads[1]
        wifi["cap_mb"] = 100
        # Simulate 105 MB consumed on Wi-Fi
        wifi["used_bytes"] = 105 * 1024 * 1024

        self.app.update_stats_loop()
        if self.app._stats_after_id is not None:
            self.root.after_cancel(self.app._stats_after_id)
            self.app._stats_after_id = None

        self.assertTrue(wifi["cap_exceeded"])
        self.assertFalse(wifi["checked"])
        self.assertEqual(self.app.adapter_rows_ui[1]["lbl_ping"]["text"], "FUP LIMIT")

    def test_start_and_stop_bonding_updates_ui_and_proxy(self):
        self.app.engine.proxy_port = 0  # use ephemeral free port in test
        self.app.start_bonding()
        self.assertTrue(self.app.engine.is_running)
        self.assertIn("BONDING AKTIVNÍ", self.app.lbl_status_pill["text"])
        self.assertIn("Pozastavit", self.app.btn_main_toggle["text"])

        self.app.stop_bonding()
        self.assertFalse(self.app.engine.is_running)
        self.assertIn("PŘIPRAVENO", self.app.lbl_status_pill["text"])
        self.assertIn("Zapnout", self.app.btn_main_toggle["text"])


if __name__ == "__main__":
    unittest.main()
