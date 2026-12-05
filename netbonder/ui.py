"""Modern XP responsive GUI for NetBonder Pro."""

import atexit
import ctypes
import socket
import sys
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from netbonder.constants import (
    C_BAR_BLUE,
    C_BAR_GREEN,
    C_BG,
    C_BLUE_ACCENT,
    C_BORDER_DARK,
    C_BTN_ACTIVE,
    C_BTN_BG,
    C_CARD,
    C_GRAPH_FILL,
    C_GRAPH_GRID,
    C_GRAPH_LINE,
    C_HDR_LEFT,
    C_MUTED,
    C_PANEL,
    C_ROW_ALT,
    C_TEXT,
    DEFAULT_PROXY_PORT,
    MODE_INFO,
    MODE_LOCAL_LB,
    MODE_REDUNDANT,
    MODE_SPEED,
    MODE_SPEED_PLUS,
)
from netbonder.engine import BondingEngine
from netbonder.tray import SystemTrayIcon
from netbonder.win32_net import (
    bind_socket_to_interface,
    cleanup_netbonder_proxy,
    enable_system_proxy,
    get_if_bytes_by_index,
    get_ip_to_ifindex_map,
    parse_active_adapters,
    restore_system_proxy,
)


class XpCard(tk.Frame):
    """Framed Modern XP panel with a royal-blue gradient header bar."""

    def __init__(self, parent, title: str, right_text: str = "", icon: str = "▪", **kwargs):
        super().__init__(parent, bg=C_BORDER_DARK, bd=0, padx=1, pady=1, **kwargs)
        self.inner = tk.Frame(self, bg=C_PANEL, bd=1, relief="raised")
        self.inner.pack(fill="both", expand=True)

        self.hdr_cv = tk.Canvas(self.inner, height=24, bg=C_HDR_LEFT, highlightthickness=0)
        self.hdr_cv.pack(fill="x")
        self.title_text = f"{icon}  {title}"
        self.right_text = right_text
        self.hdr_cv.bind("<Configure>", lambda e: self._draw_header())

        self.body = tk.Frame(self.inner, bg=C_PANEL, padx=10, pady=8)
        self.body.pack(fill="both", expand=True)

    def set_right_text(self, text: str) -> None:
        self.right_text = text
        self._draw_header()

    def _draw_header(self) -> None:
        cv = self.hdr_cv
        cv.delete("all")
        w = max(120, cv.winfo_width())
        h = 24
        steps = 28
        r1, g1, b1 = 11, 41, 122
        r2, g2, b2 = 34, 92, 212
        seg_w = w / steps
        for i in range(steps):
            t = i / (steps - 1)
            r = int(r1 + (r2 - r1) * t)
            g = int(g1 + (g2 - g1) * t)
            b = int(b1 + (b2 - b1) * t)
            cv.create_rectangle(i * seg_w, 0, (i + 1) * seg_w + 1, h, fill=f"#{r:02x}{g:02x}{b:02x}", outline="")

        cv.create_text(10, h / 2, text=self.title_text, font=("Tahoma", 8, "bold"), fill="#FFFFFF", anchor="w")
        if self.right_text:
            cv.create_text(w - 10, h / 2, text=self.right_text, font=("Tahoma", 8, "bold"), fill="#DCE7FF", anchor="e")


def draw_segmented_bar(canvas: tk.Canvas, ratio: float, block_color: str = C_BAR_BLUE, show_pct: str = None) -> None:
    """Draw segmented WinXP-style progress blocks with optional centered label."""
    canvas.delete("all")
    w = max(40, canvas.winfo_width())
    h = max(12, canvas.winfo_height())
    ratio = max(0.0, min(1.0, ratio))
    fill_w = int((w - 4) * ratio)
    step = 7
    bw = 5
    for bx in range(2, fill_w, step):
        if bx + bw > w - 2:
            break
        canvas.create_rectangle(bx, 2, bx + bw, h - 2, fill=block_color, outline="")
    if show_pct is not None:
        tid = canvas.create_text(
            w / 2,
            h / 2,
            text=show_pct,
            font=("Tahoma", 7, "bold"),
            fill="#14532D" if block_color == C_BAR_GREEN else "#111827",
        )
        bbox = canvas.bbox(tid)
        if bbox:
            pad_bg = canvas.create_rectangle(bbox[0] - 4, 2, bbox[2] + 4, h - 2, fill="#FFFFFF", outline="")
            canvas.tag_lower(pad_bg, tid)


class MiniHudWidget:
    """Draggable always-on-top compact speed readout overlay."""

    def __init__(self, app):
        self.app = app
        self.win = None
        self.visible = False
        self._drag_x = 0
        self._drag_y = 0

    def toggle(self) -> None:
        if self.visible:
            self.hide()
        else:
            self.show()

    def show(self) -> None:
        if self.win is not None:
            try:
                self.win.deiconify()
                self.win.lift()
                self.visible = True
                return
            except Exception:
                self.win = None

        self.win = tk.Toplevel(self.app.root)
        self.win.overrideredirect(True)
        self.win.attributes("-topmost", True)
        self.win.configure(bg=C_BORDER_DARK)

        sw = self.app.root.winfo_screenwidth()
        w_hud = min(430, int(sw * 0.42))
        self.win.geometry(f"{w_hud}x50+{max(10, sw - w_hud - 20)}+20")

        outer = tk.Frame(self.win, bg=C_BG, bd=2, relief="raised")
        outer.pack(fill="both", expand=True)

        title_strip = tk.Frame(outer, bg=C_HDR_LEFT, padx=6, pady=1)
        title_strip.pack(fill="x")
        tk.Label(title_strip, text="NetBonder Pro — Monitor", font=("Tahoma", 7, "bold"), fg="white", bg=C_HDR_LEFT).pack(side="left")
        tk.Button(
            title_strip,
            text="X",
            font=("Tahoma", 7, "bold"),
            bg=C_BTN_BG,
            fg="black",
            bd=1,
            relief="raised",
            padx=4,
            pady=0,
            command=self.app.toggle_hud,
        ).pack(side="right")

        body = tk.Frame(outer, bg=C_CARD, bd=1, relief="sunken", padx=8, pady=2)
        body.pack(fill="both", expand=True, padx=3, pady=3)
        self.lbl_hud = tk.Label(
            body,
            text="DL: 0.0 Mbps  |  UL: 0.0 Mbps  |  Sítě: 0",
            font=("Tahoma", 8, "bold"),
            fg=C_BLUE_ACCENT,
            bg=C_CARD,
            cursor="fleur",
        )
        self.lbl_hud.pack(side="left", fill="x", expand=True)

        for w in (outer, title_strip, body, self.lbl_hud):
            w.bind("<ButtonPress-1>", self._start_move)
            w.bind("<B1-Motion>", self._on_move)
            w.bind("<Double-Button-1>", lambda e: self.app.restore_from_tray())

        self.visible = True

    def hide(self) -> None:
        if self.win:
            try:
                self.win.withdraw()
            except Exception:
                pass
        self.visible = False

    def update_text(self, text: str) -> None:
        if self.visible and self.win and hasattr(self, "lbl_hud"):
            try:
                self.lbl_hud.config(text=text)
            except Exception:
                pass

    def _start_move(self, event) -> None:
        self._drag_x = event.x
        self._drag_y = event.y

    def _on_move(self, event) -> None:
        if not self.win:
            return
        x = self.win.winfo_x() + (event.x - self._drag_x)
        y = self.win.winfo_y() + (event.y - self._drag_y)
        self.win.geometry(f"+{x}+{y}")


class NetBonderApp:
    """Main responsive Modern XP GUI application managing adapters, proxy, and telemetry."""

    def __init__(
        self,
        root: tk.Tk,
        enable_tray: bool = True,
        enable_health_thread: bool = True,
        auto_show: bool = True,
        start_stats_loop: bool = True,
    ):
        self.root = root
        cleanup_netbonder_proxy()
        atexit.register(cleanup_netbonder_proxy)

        self.style = ttk.Style()
        try:
            self.style.theme_use("winnative")
        except Exception:
            try:
                self.style.theme_use("classic")
            except Exception:
                pass

        self.root.title("NetBonder Pro — Spojovač rychlostí sítí")
        self.root.configure(bg=C_BG)
        self.root.protocol("WM_DELETE_WINDOW", self.quit_completely)

        sw = self.root.winfo_screenwidth()
        sh = self.root.winfo_screenheight()
        win_w = max(840, min(1160, int(sw * 0.84)))
        win_h = max(600, min(800, int(sh * 0.84)))
        pos_x = max(0, (sw - win_w) // 2)
        pos_y = max(0, (sh - win_h) // 2 - 15)
        self.root.geometry(f"{win_w}x{win_h}+{pos_x}+{pos_y}")
        self.root.minsize(640, 440)

        self.is_compact = (sh <= 800 or sw <= 1280)
        self._layout_cols = 2
        self._stats_after_id = None

        self.adapters = parse_active_adapters()
        self.active_adapters = []
        self.adapter_rows_ui = []
        self.known_ips_snapshot = {a["ip"] for a in self.adapters}

        self.mode_buttons = {}
        self.var_auto_hotplug = tk.BooleanVar(value=True)
        self.var_game_lock = tk.BooleanVar(value=True)
        self.var_multi_dns = tk.BooleanVar(value=True)
        self.var_sys_proxy = tk.BooleanVar(value=True)

        self.engine = BondingEngine(log_fn=self.log, proxy_port=DEFAULT_PROXY_PORT)
        self.hud = MiniHudWidget(self)

        self.log_history = []
        self.log_win = None
        self.log_text_widget = None

        self.combined_history = [0.0] * 60
        self.dl_pct = 0.0
        self.dl_status_text = "Připraveno — vyber sítě a klikni na Zapnout Bonding"
        self.is_downloading = False
        self.is_speedtesting = False
        self.url_value = "https://speed.cloudflare.com/__down?bytes=100000000"

        self.prev_proxy_enable = 0
        self.prev_proxy_server = ""
        self.proxy_modified = False

        self.total_session_bytes = 0
        self.peak_total_mbps = 0.0

        self.build_ui()
        self.populate_adapters_table()
        self.tray = SystemTrayIcon(self) if enable_tray else None
        if start_stats_loop:
            self.update_stats_loop()

        if enable_health_thread:
            self.health_thread = threading.Thread(target=self._health_and_hotplug_worker, daemon=True)
            self.health_thread.start()

        if auto_show:
            self.restore_from_tray()

    def build_ui(self) -> None:
        self.main_outer = tk.Frame(self.root, bg=C_BG)
        self.main_outer.pack(fill="both", expand=True)
        self.main_outer.columnconfigure(0, weight=1)
        self.main_outer.rowconfigure(0, weight=0)
        self.main_outer.rowconfigure(1, weight=1)
        self.main_outer.rowconfigure(2, weight=0)

        # ---- 1. TOP TITLE BAR (pinned top) ----
        top_bar = tk.Frame(self.main_outer, bg=C_BG, padx=14, pady=6)
        top_bar.grid(row=0, column=0, sticky="ew")
        self.top_bar = top_bar

        left_hdr = tk.Frame(top_bar, bg=C_BG)
        left_hdr.pack(side="left", fill="x", expand=True)

        tk.Label(left_hdr, text="🖧", font=("Segoe UI Symbol", 15), fg=C_HDR_LEFT, bg=C_BG).pack(side="left", padx=(0, 6))
        tk.Label(
            left_hdr,
            text="NetBonder Pro",
            font=("Tahoma", 13 if not self.is_compact else 11, "bold"),
            fg="#111827",
            bg=C_BG,
        ).pack(side="left")

        self.lbl_subtitle = tk.Label(
            left_hdr,
            text="  —  Spojovač rychlosti (Ethernet + Wi-Fi + USB Hotspoty)",
            font=("Tahoma", 8),
            fg=C_MUTED,
            bg=C_BG,
        )
        self.lbl_subtitle.pack(side="left", pady=(2, 0))

        right_hdr = tk.Frame(top_bar, bg=C_BG)
        right_hdr.pack(side="right")

        self.lbl_status_pill = tk.Label(
            right_hdr,
            text=" ● PŘIPRAVENO ",
            font=("Tahoma", 8, "bold"),
            fg="#334155",
            bg="#E6EBF4",
            bd=1,
            relief="solid",
            padx=8,
            pady=3,
        )
        self.lbl_status_pill.pack(side="left", padx=(0, 6))

        tk.Button(
            right_hdr,
            text="Skrýt do lišty",
            font=("Tahoma", 8),
            bg=C_BTN_BG,
            fg=C_TEXT,
            activebackground=C_BTN_ACTIVE,
            bd=2,
            relief="raised",
            padx=8,
            pady=2,
            cursor="hand2",
            command=self.hide_to_tray,
        ).pack(side="left", padx=(0, 4))

        tk.Button(
            right_hdr,
            text="Ukončit",
            font=("Tahoma", 8, "bold"),
            bg=C_BTN_BG,
            fg="#991B1B",
            activebackground=C_BTN_ACTIVE,
            bd=2,
            relief="raised",
            padx=8,
            pady=2,
            cursor="hand2",
            command=self.quit_completely,
        ).pack(side="left")

        # ---- 2. SCROLLABLE RESPONSIVE CENTER AREA ----
        center_wrap = tk.Frame(self.main_outer, bg=C_BG)
        center_wrap.grid(row=1, column=0, sticky="nsew")
        center_wrap.columnconfigure(0, weight=1)
        center_wrap.rowconfigure(0, weight=1)

        self.main_cv = tk.Canvas(center_wrap, bg=C_BG, highlightthickness=0)
        self.main_vsb = ttk.Scrollbar(center_wrap, orient="vertical", command=self.main_cv.yview)
        self.main_cv.configure(yscrollcommand=self.main_vsb.set)
        self.main_cv.grid(row=0, column=0, sticky="nsew")

        ws = tk.Frame(self.main_cv, bg=C_BG, padx=14)
        self.ws = ws
        self.ws_win_id = self.main_cv.create_window((0, 0), window=ws, anchor="nw")

        ws.columnconfigure(0, weight=1, uniform="col")
        ws.columnconfigure(1, weight=1, uniform="col")
        ws.rowconfigure(0, weight=0)
        ws.rowconfigure(1, weight=0)
        ws.rowconfigure(2, weight=1)

        # === CARD 1: Režim & Nastavení ===
        self.card_mode = XpCard(ws, "Režim spojování & Nastavení", icon="⚙")
        self.card_mode.grid(row=0, column=0, sticky="nsew", padx=(0, 6), pady=(0, 8))

        modes_row = tk.Frame(self.card_mode.body, bg=C_PANEL)
        modes_row.pack(fill="x")
        for col_i in range(4):
            modes_row.columnconfigure(col_i, weight=1)

        for idx, m_key in enumerate((MODE_SPEED_PLUS, MODE_SPEED, MODE_REDUNDANT, MODE_LOCAL_LB)):
            b = tk.Button(
                modes_row,
                text=MODE_INFO[m_key]["short"],
                font=("Tahoma", 8, "bold"),
                bd=2,
                relief="raised",
                pady=4,
                cursor="hand2",
                command=lambda k=m_key: self.set_mode(k),
            )
            b.grid(row=0, column=idx, sticky="nsew", padx=2)
            self.mode_buttons[m_key] = b

        self.lbl_mode_desc = tk.Label(
            self.card_mode.body,
            text="",
            font=("Tahoma", 8),
            fg=C_MUTED,
            bg=C_PANEL,
            anchor="w",
            wraplength=420,
            justify="left",
        )
        self.lbl_mode_desc.pack(fill="x", pady=(6, 4))
        self.card_mode.body.bind("<Configure>", lambda e: self.lbl_mode_desc.config(wraplength=max(220, e.width - 24)))

        toggles_fr = tk.Frame(self.card_mode.body, bg=C_PANEL)
        toggles_fr.pack(fill="x")
        toggles_fr.columnconfigure(0, weight=1)
        toggles_fr.columnconfigure(1, weight=1)

        opts = [
            ("Systémová Proxy + Vypnutí QUIC (Steam/Web)", self.var_sys_proxy, None),
            ("Auto-Plug & Play (USB telefony za běhu)", self.var_auto_hotplug, None),
            ("Game Zero-Lag Lock (Hry/Discord na LAN)", self.var_game_lock, self._sync_engine_flags),
            ("Ultra-rychlý Multi-DNS Racing", self.var_multi_dns, self._sync_engine_flags),
        ]
        for oi, (o_txt, o_var, o_cmd) in enumerate(opts):
            tk.Checkbutton(
                toggles_fr,
                text=o_txt,
                variable=o_var,
                command=o_cmd,
                font=("Tahoma", 8),
                fg=C_TEXT,
                bg=C_PANEL,
                activebackground=C_PANEL,
                anchor="w",
            ).grid(row=oi // 2, column=oi % 2, sticky="w", padx=(0, 6))

        # === CARD 2: Turbo Stahovač & Test rychlosti ===
        self.card_dl = XpCard(ws, "Turbo Stahovač & Test rychlosti", right_text="16 VLÁKEN", icon="⚡")
        self.card_dl.grid(row=0, column=1, sticky="nsew", padx=(6, 0), pady=(0, 8))

        tk.Label(
            self.card_dl.body,
            text="Vlož odkaz souboru pro rozdělení stažení přes všechny připojené sítě najednou:",
            font=("Tahoma", 8),
            fg=C_MUTED,
            bg=C_PANEL,
            anchor="w",
        ).pack(fill="x", pady=(0, 4))

        url_fr = tk.Frame(self.card_dl.body, bg=C_PANEL)
        url_fr.pack(fill="x", pady=(0, 6))

        self.ent_url = tk.Entry(url_fr, font=("Tahoma", 8), bg="#FFFFFF", fg=C_TEXT, bd=2, relief="sunken")
        self.ent_url.pack(side="left", fill="x", expand=True, padx=(0, 6), ipady=3)
        self.ent_url.insert(0, self.url_value)

        tk.Label(url_fr, text="Vlákna:", font=("Tahoma", 8), fg=C_TEXT, bg=C_PANEL).pack(side="left", padx=(0, 3))
        self.cmb_threads = ttk.Combobox(url_fr, values=["4", "8", "16", "24"], width=3, state="readonly", font=("Tahoma", 8))
        self.cmb_threads.set("16")
        self.cmb_threads.pack(side="left")

        dl_btns = tk.Frame(self.card_dl.body, bg=C_PANEL)
        dl_btns.pack(fill="x")

        self.btn_turbo_dl = tk.Button(
            dl_btns,
            text="⬇ Stáhnout přes všechny sítě",
            font=("Tahoma", 8, "bold"),
            bg=C_BTN_BG,
            fg=C_TEXT,
            activebackground=C_BTN_ACTIVE,
            bd=2,
            relief="raised",
            padx=10,
            pady=4,
            cursor="hand2",
            command=self.start_turbo_download,
        )
        self.btn_turbo_dl.pack(side="left", padx=(0, 6))

        self.btn_speedtest = tk.Button(
            dl_btns,
            text="🚀 Změřit Download + Upload",
            font=("Tahoma", 8, "bold"),
            bg=C_BTN_BG,
            fg=C_BLUE_ACCENT,
            activebackground=C_BTN_ACTIVE,
            bd=2,
            relief="raised",
            padx=10,
            pady=4,
            cursor="hand2",
            command=self.run_speed_test,
        )
        self.btn_speedtest.pack(side="left")

        # === CARD 3: Transfer Scope ===
        self.card_scope = XpCard(ws, "Přenosový Scope (Rychlost)", right_text="MONITOR • 60 SEC", icon="📈")
        self.card_scope.grid(row=1, column=0, sticky="nsew", padx=(0, 6), pady=(0, 8))

        scope_top = tk.Frame(self.card_scope.body, bg=C_PANEL)
        scope_top.pack(fill="x", pady=(0, 6))

        left_metric = tk.Frame(scope_top, bg=C_PANEL)
        left_metric.pack(side="left")
        tk.Label(left_metric, text="AKTUÁLNÍ RYCHLOST (DL + UL)", font=("Tahoma", 7, "bold"), fg=C_MUTED, bg=C_PANEL).pack(anchor="w")
        self.lbl_scope_main = tk.Label(
            left_metric,
            text="0.0 Mbps",
            font=("Tahoma", 18 if not self.is_compact else 15, "bold"),
            fg=C_BLUE_ACCENT,
            bg=C_PANEL,
        )
        self.lbl_scope_main.pack(anchor="w")

        right_metrics = tk.Frame(scope_top, bg=C_PANEL)
        right_metrics.pack(side="right", anchor="s")

        for col_idx, (m_lbl, attr_name) in enumerate((("DOWNLOAD", "lbl_scope_dl"), ("UPLOAD", "lbl_scope_ul"), ("ŠPIČKA", "lbl_scope_peak"))):
            mf = tk.Frame(right_metrics, bg=C_PANEL)
            mf.grid(row=0, column=col_idx, padx=6)
            tk.Label(mf, text=m_lbl, font=("Tahoma", 7, "bold"), fg=C_MUTED, bg=C_PANEL).pack(anchor="e")
            lbl_v = tk.Label(mf, text="0.0 Mbps", font=("Tahoma", 9, "bold"), fg=C_TEXT, bg=C_PANEL)
            lbl_v.pack(anchor="e")
            setattr(self, attr_name, lbl_v)

        graph_wrap = tk.Frame(self.card_scope.body, bg=C_BORDER_DARK, bd=1, relief="sunken")
        graph_wrap.pack(fill="both", expand=True)

        self.scope_canvas = tk.Canvas(
            graph_wrap,
            height=120 if not self.is_compact else 95,
            bg=C_CARD,
            highlightthickness=0,
        )
        self.scope_canvas.pack(fill="both", expand=True)
        self.scope_canvas.bind("<Configure>", lambda e: self._draw_scope_graph())

        # === CARD 4: Transfer Status ===
        self.card_status = XpCard(ws, "Stav spojení & Průběh", icon="📊")
        self.card_status.grid(row=1, column=1, sticky="nsew", padx=(6, 0), pady=(0, 8))

        st_top = tk.Frame(self.card_status.body, bg=C_PANEL)
        st_top.pack(fill="x")

        self.lbl_status_big = tk.Label(
            st_top,
            text="0.00 MB/s",
            font=("Tahoma", 18 if not self.is_compact else 15, "bold"),
            fg=C_BLUE_ACCENT,
            bg=C_PANEL,
        )
        self.lbl_status_big.pack(side="left")

        self.lbl_status_sub = tk.Label(
            self.card_status.body,
            text="Přeneseno: 0.0 MB  •  Aktivní toky: 0  •  Multi-DNS: 0 (0 ms)",
            font=("Tahoma", 8),
            fg=C_TEXT,
            bg=C_PANEL,
            anchor="w",
        )
        self.lbl_status_sub.pack(fill="x", pady=(2, 4))

        tk.Label(self.card_status.body, text="Vytížení Downloadu / Stahování", font=("Tahoma", 7, "bold"), fg=C_MUTED, bg=C_PANEL, anchor="w").pack(fill="x")
        bar1_wrap = tk.Frame(self.card_status.body, bg="#FFFFFF", bd=1, relief="sunken")
        bar1_wrap.pack(fill="x", pady=(2, 6))
        self.bar_dl_cv = tk.Canvas(bar1_wrap, height=15, bg="#FFFFFF", highlightthickness=0)
        self.bar_dl_cv.pack(fill="x")

        self.lbl_bar2_title = tk.Label(self.card_status.body, text="Vytížení Uploadu & Stav úlohy", font=("Tahoma", 7, "bold"), fg=C_MUTED, bg=C_PANEL, anchor="w")
        self.lbl_bar2_title.pack(fill="x")
        self.lbl_dl_msg = tk.Label(self.card_status.body, text=self.dl_status_text, font=("Tahoma", 8), fg=C_TEXT, bg=C_PANEL, anchor="w")
        self.lbl_dl_msg.pack(fill="x", pady=(0, 3))

        bar2_wrap = tk.Frame(self.card_status.body, bg="#FFFFFF", bd=1, relief="sunken")
        bar2_wrap.pack(fill="x")
        self.bar_ul_cv = tk.Canvas(bar2_wrap, height=15, bg="#FFFFFF", highlightthickness=0)
        self.bar_ul_cv.pack(fill="x")

        # === CARD 5: Active Networks Queue Table ===
        self.card_queue = XpCard(ws, "Aktivní sítě (Multi-WAN Queue)", right_text="0 SÍTÍ", icon="🌐")
        self.card_queue.grid(row=2, column=0, columnspan=2, sticky="nsew", pady=(0, 6))

        tbl_hdr_wrap = tk.Frame(self.card_queue.body, bg="#E3E8F2", bd=1, relief="raised")
        tbl_hdr_wrap.pack(fill="x")
        self.tbl_hdr = tk.Frame(tbl_hdr_wrap, bg="#E3E8F2", bd=0)
        self.tbl_hdr.pack(fill="x")

        self.tbl_col_rules = [
            (0, "Zap.", 0, 44, "center"),
            (1, "Síťový adaptér", 2, 170, "w"),
            (2, "Typ", 0, 86, "w"),
            (3, "IP / Brána", 2, 165, "w"),
            (4, "Ping", 0, 84, "center"),
            (5, "Limit (FUP)", 0, 96, "center"),
            (6, "Rychlost (DL / UL)", 0, 148, "e"),
            (7, "Vytížení", 1, 120, "center"),
        ]
        for c_i, c_txt, _, c_min, c_anc in self.tbl_col_rules:
            self.tbl_hdr.columnconfigure(c_i, weight=0, minsize=c_min)
            tk.Label(
                self.tbl_hdr,
                text=c_txt,
                font=("Tahoma", 8, "bold"),
                fg=C_MUTED,
                bg="#E3E8F2",
                anchor=c_anc,
                padx=6,
                pady=4,
            ).grid(row=0, column=c_i, sticky="ew")

        self.tbl_hdr_sb_spacer = tk.Frame(self.tbl_hdr, bg="#E3E8F2", width=17, height=1)
        self.tbl_hdr_sb_spacer.grid(row=0, column=8, sticky="ns")
        self.tbl_hdr.columnconfigure(8, weight=0, minsize=17)

        tbl_wrap = tk.Frame(self.card_queue.body, bg="#FFFFFF", bd=1, relief="sunken")
        tbl_wrap.pack(fill="both", expand=True)

        self.tbl_canvas = tk.Canvas(tbl_wrap, height=115, bg="#FFFFFF", highlightthickness=0)
        self.tbl_scroll = ttk.Scrollbar(tbl_wrap, orient="vertical", command=self.tbl_canvas.yview)
        self.tbl_inner = tk.Frame(self.tbl_canvas, bg="#FFFFFF")

        for c_i, _, c_w, c_min, _ in self.tbl_col_rules:
            self.tbl_inner.columnconfigure(c_i, weight=c_w, minsize=c_min)

        self.tbl_inner.bind("<Configure>", self._on_tbl_inner_configure)
        self.tbl_win_id = self.tbl_canvas.create_window((0, 0), window=self.tbl_inner, anchor="nw")
        self.tbl_canvas.bind(
            "<Configure>",
            lambda e: (self.tbl_canvas.itemconfig(self.tbl_win_id, width=e.width), self.root.after_idle(self._sync_table_header_widths)),
        )
        self.tbl_canvas.configure(yscrollcommand=self.tbl_scroll.set)

        self.tbl_canvas.pack(side="left", fill="both", expand=True)
        self.tbl_scroll.pack(side="right", fill="y")

        self.main_cv.bind("<Configure>", self._on_center_resize)
        ws.bind("<Configure>", lambda e: self._sync_center_scroll())
        self.root.bind_all("<MouseWheel>", self._on_mousewheel)

        # ---- 3. BOTTOM ACTION BAR (pinned bottom) ----
        bot_bar = tk.Frame(self.main_outer, bg=C_BG, bd=1, relief="raised", padx=14, pady=6)
        bot_bar.grid(row=2, column=0, sticky="ew")
        self.bot_bar = bot_bar

        left_bot = tk.Frame(bot_bar, bg=C_BG)
        left_bot.pack(side="left", fill="x", expand=True)

        tk.Button(
            left_bot,
            text="📋 Protokol událostí",
            font=("Tahoma", 8),
            bg=C_BTN_BG,
            fg=C_TEXT,
            activebackground=C_BTN_ACTIVE,
            bd=2,
            relief="raised",
            padx=8,
            pady=3,
            cursor="hand2",
            command=self.open_log_window,
        ).pack(side="left", padx=(0, 8))

        self.lbl_last_log = tk.Label(
            left_bot,
            text="Připraveno ke spojení sítí.",
            font=("Tahoma", 8),
            fg=C_MUTED,
            bg=C_BG,
            width=1,
            anchor="w",
        )
        self.lbl_last_log.pack(side="left", fill="x", expand=True)

        right_bot = tk.Frame(bot_bar, bg=C_BG)
        right_bot.pack(side="right")

        tk.Button(
            right_bot,
            text="🔄 Obnovit sítě",
            font=("Tahoma", 8),
            bg=C_BTN_BG,
            fg=C_TEXT,
            activebackground=C_BTN_ACTIVE,
            bd=2,
            relief="raised",
            padx=8,
            pady=4,
            cursor="hand2",
            command=lambda: self.refresh_adapters(hotplug_auto=False),
        ).pack(side="left", padx=3)

        self.btn_hud = tk.Button(
            right_bot,
            text="📟 Mini HUD: VYP",
            font=("Tahoma", 8),
            bg=C_BTN_BG,
            fg=C_TEXT,
            activebackground=C_BTN_ACTIVE,
            bd=2,
            relief="raised",
            padx=8,
            pady=4,
            cursor="hand2",
            command=self.toggle_hud,
        )
        self.btn_hud.pack(side="left", padx=3)

        self.btn_main_toggle = tk.Button(
            right_bot,
            text="▶  Zapnout Bonding",
            font=("Tahoma", 9, "bold"),
            bg="#1744B8",
            fg="#FFFFFF",
            activebackground="#10328C",
            activeforeground="#FFFFFF",
            bd=2,
            relief="raised",
            padx=14,
            pady=4,
            cursor="hand2",
            command=self.toggle_bonding,
        )
        self.btn_main_toggle.pack(side="left", padx=(5, 0))

        self.set_mode(self.engine.current_mode, silent=True)
        self.log("NetBonder Pro připraven. Vyber sítě v tabulce dole a klikni na Zapnout Bonding.")

    def _sync_engine_flags(self) -> None:
        self.engine.game_lock_enabled = self.var_game_lock.get()
        self.engine.multi_dns_enabled = self.var_multi_dns.get()

    def _on_center_resize(self, event=None) -> None:
        if not hasattr(self, "main_cv") or not self.main_cv.winfo_exists():
            return
        avail_w = max(320, self.main_cv.winfo_width())
        avail_h = max(200, self.main_cv.winfo_height())

        if hasattr(self, "lbl_subtitle") and self.lbl_subtitle.winfo_exists():
            if avail_w < 780:
                self.lbl_subtitle.pack_forget()
            elif not self.lbl_subtitle.winfo_ismapped():
                self.lbl_subtitle.pack(side="left", pady=(2, 0))

        new_cols = 1 if avail_w < 840 else 2
        if new_cols != self._layout_cols:
            self._layout_cols = new_cols
            ws = self.ws
            if new_cols == 1:
                ws.columnconfigure(0, weight=1, uniform="")
                ws.columnconfigure(1, weight=0, uniform="")
                self.card_mode.grid(row=0, column=0, columnspan=2, sticky="nsew", padx=0, pady=(0, 6))
                self.card_dl.grid(row=1, column=0, columnspan=2, sticky="nsew", padx=0, pady=(0, 6))
                self.card_scope.grid(row=2, column=0, columnspan=2, sticky="nsew", padx=0, pady=(0, 6))
                self.card_status.grid(row=3, column=0, columnspan=2, sticky="nsew", padx=0, pady=(0, 6))
                self.card_queue.grid(row=4, column=0, columnspan=2, sticky="nsew", padx=0, pady=(0, 6))
                ws.rowconfigure(2, weight=0)
                ws.rowconfigure(4, weight=1)
            else:
                ws.columnconfigure(0, weight=1, uniform="col")
                ws.columnconfigure(1, weight=1, uniform="col")
                self.card_mode.grid(row=0, column=0, columnspan=1, sticky="nsew", padx=(0, 6), pady=(0, 8))
                self.card_dl.grid(row=0, column=1, columnspan=1, sticky="nsew", padx=(6, 0), pady=(0, 8))
                self.card_scope.grid(row=1, column=0, columnspan=1, sticky="nsew", padx=(0, 6), pady=(0, 8))
                self.card_status.grid(row=1, column=1, columnspan=1, sticky="nsew", padx=(6, 0), pady=(0, 8))
                self.card_queue.grid(row=2, column=0, columnspan=2, sticky="nsew", padx=0, pady=(0, 6))
                ws.rowconfigure(4, weight=0)
                ws.rowconfigure(2, weight=1)

        self._sync_center_scroll(avail_w, avail_h)

    def _sync_center_scroll(self, avail_w=None, avail_h=None) -> None:
        if not hasattr(self, "main_cv") or not self.main_cv.winfo_exists():
            return
        if avail_w is None:
            avail_w = max(320, self.main_cv.winfo_width())
        if avail_h is None:
            avail_h = max(200, self.main_cv.winfo_height())

        req_h = self.ws.winfo_reqheight()
        target_h = max(avail_h, req_h)
        self.main_cv.itemconfig(self.ws_win_id, width=avail_w, height=target_h)
        self.main_cv.configure(scrollregion=(0, 0, avail_w, target_h))

        if req_h > avail_h + 2:
            if not self.main_vsb.winfo_ismapped():
                self.main_vsb.grid(row=0, column=1, sticky="ns")
        else:
            if self.main_vsb.winfo_ismapped():
                self.main_vsb.grid_remove()
            self.main_cv.yview_moveto(0)

    def _on_mousewheel(self, event) -> None:
        cur = event.widget
        inside_tbl = False
        while cur is not None:
            if cur == getattr(self, "tbl_canvas", None):
                inside_tbl = True
                break
            cur = getattr(cur, "master", None)
        if inside_tbl and self.tbl_canvas.winfo_exists():
            self.tbl_canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        elif hasattr(self, "main_vsb") and self.main_vsb.winfo_ismapped():
            self.main_cv.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _on_tbl_inner_configure(self, event=None) -> None:
        if hasattr(self, "tbl_canvas") and self.tbl_canvas.winfo_exists():
            self.tbl_canvas.configure(scrollregion=self.tbl_canvas.bbox("all"))
            self.root.after_idle(self._sync_table_header_widths)

    def _sync_table_header_widths(self) -> None:
        if not hasattr(self, "tbl_inner") or not self.tbl_inner.winfo_exists():
            return
        if not hasattr(self, "tbl_hdr") or not self.tbl_hdr.winfo_exists():
            return
        if not self.adapter_rows_ui:
            return
        try:
            self.tbl_inner.update_idletasks()
            for c_i, _, _, _, _ in self.tbl_col_rules:
                bbox = self.tbl_inner.grid_bbox(c_i, 0)
                if bbox and bbox[2] > 0:
                    self.tbl_hdr.columnconfigure(c_i, minsize=bbox[2], weight=0)
            sb_w = max(16, self.tbl_scroll.winfo_width())
            self.tbl_hdr.columnconfigure(8, minsize=sb_w, weight=0)
            self.tbl_hdr_sb_spacer.config(width=sb_w)
        except Exception:
            pass

    def populate_adapters_table(self) -> None:
        if not hasattr(self, "tbl_inner") or not self.tbl_inner.winfo_exists():
            return
        for w in self.tbl_inner.winfo_children():
            w.destroy()

        self.adapter_rows_ui = []
        self.card_queue.set_right_text(f"{len(self.adapters)} SÍTÍ")

        for idx, ad in enumerate(self.adapters):
            r_bg = "#FFFFFF" if idx % 2 == 0 else C_ROW_ALT

            bg_strip = tk.Frame(self.tbl_inner, bg=r_bg)
            bg_strip.grid(row=idx, column=0, columnspan=8, sticky="nsew")

            var = tk.BooleanVar(value=ad.get("checked", False))

            def on_chk(a_ref=ad, v_ref=var):
                a_ref["checked"] = v_ref.get()
                if self.engine.is_running:
                    self.active_adapters = self.get_checked_adapters()

            chk = tk.Checkbutton(self.tbl_inner, variable=var, bg=r_bg, activebackground=r_bg, command=on_chk, cursor="hand2")
            chk.grid(row=idx, column=0, sticky="nsew", padx=4, pady=2)

            lbl_name = tk.Label(
                self.tbl_inner,
                text=ad["name"],
                font=("Tahoma", 8, "bold"),
                fg=C_TEXT if ad.get("gw") else C_MUTED,
                bg=r_bg,
                anchor="w",
                padx=6,
            )
            lbl_name.grid(row=idx, column=1, sticky="nsew", pady=2)

            lbl_kind = tk.Label(self.tbl_inner, text=ad["kind"], font=("Tahoma", 8), fg=C_MUTED, bg=r_bg, anchor="w", padx=6)
            lbl_kind.grid(row=idx, column=2, sticky="nsew", pady=2)

            gw_str = ad["gw"] if ad.get("gw") else "lokální"
            lbl_ip = tk.Label(self.tbl_inner, text=f"{ad['ip']}  ({gw_str})", font=("Tahoma", 8), fg=C_TEXT, bg=r_bg, anchor="w", padx=6)
            lbl_ip.grid(row=idx, column=3, sticky="nsew", pady=2)

            lbl_ping = tk.Label(self.tbl_inner, text="15 ms", font=("Tahoma", 8, "bold"), fg="#15803D", bg=r_bg, anchor="center", padx=6)
            lbl_ping.grid(row=idx, column=4, sticky="nsew", pady=2)

            fup_cell = tk.Frame(self.tbl_inner, bg=r_bg)
            fup_cell.grid(row=idx, column=5, sticky="nsew", padx=6, pady=3)
            fup_txt = f"{ad['cap_mb']} MB" if ad["cap_mb"] > 0 else "Neomezeno"
            btn_fup = tk.Button(
                fup_cell,
                text=fup_txt,
                font=("Tahoma", 7, "bold"),
                bg=C_BTN_BG,
                fg=C_TEXT,
                bd=1,
                relief="raised",
                width=11,
                cursor="hand2",
                command=lambda a_ref=ad: self._prompt_fup_cap(a_ref),
            )
            btn_fup.pack(anchor="center")

            lbl_spd = tk.Label(self.tbl_inner, text="⬇ 0.0  ⬆ 0.0 Mbps", font=("Consolas", 8, "bold"), fg=C_BLUE_ACCENT, bg=r_bg, anchor="e", padx=6)
            lbl_spd.grid(row=idx, column=6, sticky="nsew", pady=2)

            bar_cell = tk.Frame(self.tbl_inner, bg=r_bg)
            bar_cell.grid(row=idx, column=7, sticky="nsew", padx=(6, 8), pady=4)
            bar_well = tk.Frame(bar_cell, bg="#FFFFFF", bd=1, relief="sunken")
            bar_well.pack(fill="x", expand=True)
            bar_cv = tk.Canvas(bar_well, height=13, width=90, bg="#FFFFFF", highlightthickness=0)
            bar_cv.pack(fill="x")

            self.adapter_rows_ui.append({
                "adapter": ad,
                "var": var,
                "lbl_ping": lbl_ping,
                "btn_fup": btn_fup,
                "lbl_spd": lbl_spd,
                "bar_cv": bar_cv,
            })

        self.root.after(40, self._sync_table_header_widths)

    def _prompt_fup_cap(self, adapter: dict) -> None:
        win = tk.Toplevel(self.root)
        win.title(f"Limit dat (FUP) — {adapter['name']}")
        win.geometry("330x145")
        win.configure(bg=C_BG)
        win.attributes("-topmost", True)
        win.resizable(False, False)

        tk.Label(
            win,
            text=f"Nastav limit mobilních dat pro {adapter['name']} (v MB):\n(Zadej 0 pro neomezená data)",
            font=("Tahoma", 8, "bold"),
            fg=C_TEXT,
            bg=C_BG,
        ).pack(pady=(14, 6))

        ent = tk.Entry(win, font=("Tahoma", 10, "bold"), justify="center", width=14, bd=2, relief="sunken")
        ent.insert(0, str(adapter.get("cap_mb", 0)))
        ent.pack(pady=4)
        ent.focus_set()

        def save():
            try:
                adapter["cap_mb"] = max(0, int(ent.get().strip() or "0"))
                adapter["cap_exceeded"] = False
                self.log(f"FUP limit pro {adapter['name']} nastaven na {adapter['cap_mb']} MB.")
            except Exception:
                pass
            win.destroy()
            self.populate_adapters_table()

        tk.Button(win, text="Uložit limit", font=("Tahoma", 8, "bold"), bg=C_BTN_BG, fg=C_TEXT, bd=2, relief="raised", padx=14, pady=3, command=save).pack(pady=8)

    def open_log_window(self) -> None:
        if self.log_win is not None and self.log_win.winfo_exists():
            self.log_win.deiconify()
            self.log_win.lift()
            return

        self.log_win = tk.Toplevel(self.root)
        self.log_win.title("Protokol událostí — NetBonder Pro")
        self.log_win.geometry("680x360")
        self.log_win.configure(bg=C_BG)

        card = XpCard(self.log_win, "Systémový protokol událostí", icon="📋")
        card.pack(fill="both", expand=True, padx=8, pady=8)

        self.log_text_widget = tk.Text(
            card.body,
            bg="#FFFFFF",
            fg=C_TEXT,
            font=("Consolas", 8),
            bd=1,
            relief="sunken",
            padx=6,
            pady=4,
        )
        self.log_text_widget.pack(fill="both", expand=True)
        for line in self.log_history:
            self.log_text_widget.insert("end", line)
        self.log_text_widget.see("end")

    def _draw_scope_graph(self) -> None:
        if not hasattr(self, "scope_canvas") or not self.scope_canvas.winfo_exists():
            return
        cv = self.scope_canvas
        cv.delete("all")
        w = max(240, cv.winfo_width())
        h = max(80, cv.winfo_height())

        pad_l, pad_r, pad_t, pad_b = 12, 44, 16, 20
        gw = max(50, w - pad_l - pad_r)
        gh = max(30, h - pad_t - pad_b)

        max_v = max(25.0, max(self.combined_history) * 1.2)
        if max_v <= 50:
            max_v = 50.0
        elif max_v <= 100:
            max_v = 100.0
        elif max_v <= 250:
            max_v = 250.0
        else:
            max_v = float(int((max_v + 99) // 100) * 100)

        for frac, lbl in ((0.0, f"{max_v:.0f}"), (0.5, f"{max_v / 2:.0f}"), (1.0, "0")):
            gy = pad_t + frac * gh
            cv.create_line(pad_l, gy, pad_l + gw, gy, fill=C_GRAPH_GRID, width=1)
            cv.create_text(pad_l + gw + 6, gy, text=lbl, font=("Tahoma", 7), fill=C_MUTED, anchor="w")

        for i in range(1, 6):
            gx = pad_l + (i / 6.0) * gw
            cv.create_line(gx, pad_t, gx, pad_t + gh, fill="#EAEEF6", width=1)

        cv.create_text(pad_l + 2, 8, text="Mbps", font=("Tahoma", 7), fill=C_MUTED, anchor="w")
        cv.create_text(pad_l + 2, h - 8, text="-60 SEC", font=("Tahoma", 7), fill=C_MUTED, anchor="w")
        cv.create_text(pad_l + gw - 2, h - 8, text="NOW", font=("Tahoma", 7, "bold"), fill=C_MUTED, anchor="e")

        pts = []
        n = len(self.combined_history)
        step = gw / max(1, n - 1)
        for i, val in enumerate(self.combined_history):
            x = pad_l + i * step
            y = pad_t + gh - ((val / max_v) * gh)
            y = max(pad_t, min(pad_t + gh, y))
            pts.append((x, y))

        if len(pts) >= 2:
            poly_pts = [pad_l, pad_t + gh]
            for x, y in pts:
                poly_pts.extend([x, y])
            poly_pts.extend([pad_l + gw, pad_t + gh])
            cv.create_polygon(poly_pts, fill=C_GRAPH_FILL, outline="")

            flat_pts = []
            for x, y in pts:
                flat_pts.extend([x, y])
            cv.create_line(*flat_pts, fill=C_GRAPH_LINE, width=2, smooth=True)

            lx, ly = pts[-1]
            cv.create_oval(lx - 4, ly - 4, lx + 4, ly + 4, fill=C_GRAPH_LINE, outline="#FFFFFF", width=1)

    def toggle_hud(self) -> None:
        self.hud.toggle()
        if hasattr(self, "btn_hud") and self.btn_hud.winfo_exists():
            self.btn_hud.config(
                text="📟 Mini HUD: ZAP" if self.hud.visible else "📟 Mini HUD: VYP",
                relief="sunken" if self.hud.visible else "raised",
                bg="#D0E0FF" if self.hud.visible else C_BTN_BG,
            )
        self.log(f"Mini HUD okno {'zapnuto' if self.hud.visible else 'vypnuto'}.")

    def set_mode(self, mode_key: str, silent: bool = False) -> None:
        if mode_key not in MODE_INFO:
            return
        self.engine.current_mode = mode_key
        info = MODE_INFO[mode_key]
        for k, b in self.mode_buttons.items():
            if k == mode_key:
                b.config(bg="#1744B8", fg="#FFFFFF", relief="sunken")
            else:
                b.config(bg=C_BTN_BG, fg=C_TEXT, relief="raised")

        if hasattr(self, "lbl_mode_desc"):
            self.lbl_mode_desc.config(text=info["desc"])
        if not silent:
            self.log(f"Přepnut režim na: {info['title']}")

    def log(self, msg: str) -> None:
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        self.log_history.append(line + "\n")
        self.log_history = self.log_history[-150:]
        try:
            if threading.current_thread() is threading.main_thread():
                self._update_log_ui(line)
            elif self.root.winfo_exists():
                self.root.after(0, self._update_log_ui, line)
        except Exception:
            pass

    def _update_log_ui(self, line: str) -> None:
        if hasattr(self, "lbl_last_log") and self.lbl_last_log.winfo_exists():
            self.lbl_last_log.config(text=line)
        if self.log_text_widget is not None and self.log_text_widget.winfo_exists():
            self.log_text_widget.insert("end", line + "\n")
            self.log_text_widget.see("end")

    def hide_to_tray(self) -> None:
        self.root.withdraw()
        if hasattr(self, "tray") and self.tray:
            info = MODE_INFO[self.engine.current_mode]
            state_txt = f"AKTIVNÍ ({info['badge']})" if self.engine.is_running else "Běží na pozadí"
            self.tray.show_balloon(
                "NetBonder Pro skryt do lišty",
                f"{state_txt}. Klikni na ikonku u hodin pro otevření.",
            )

    def restore_from_tray(self) -> None:
        self.root.deiconify()
        self.root.state("normal")
        self.root.update_idletasks()
        try:
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            ctypes.windll.user32.ShowWindow(hwnd, 5)
            ctypes.windll.user32.ShowWindow(hwnd, 9)
            ctypes.windll.user32.SetForegroundWindow(hwnd)
        except Exception:
            pass
        self.root.lift()
        self.root.attributes("-topmost", True)
        self.root.after(600, lambda: self.root.attributes("-topmost", False))

    def quit_completely(self, exit_process: bool = True) -> None:
        if self._stats_after_id is not None:
            try:
                self.root.after_cancel(self._stats_after_id)
            except Exception:
                pass
            self._stats_after_id = None
        if self.engine.is_running:
            self.stop_bonding()
        cleanup_netbonder_proxy()
        self.hud.hide()
        if hasattr(self, "tray") and self.tray:
            self.tray.destroy()
        try:
            if self.root.winfo_exists():
                self.root.destroy()
        except Exception:
            pass
        if exit_process:
            sys.exit(0)

    def refresh_adapters(self, hotplug_auto: bool = False) -> None:
        self.adapters = parse_active_adapters(self.adapters)
        self.known_ips_snapshot = {a["ip"] for a in self.adapters}
        if self.engine.is_running:
            self.active_adapters = self.get_checked_adapters()
        self.populate_adapters_table()
        if not hotplug_auto:
            gw_adapters = [a for a in self.adapters if a["gw"]]
            self.log(f"Obnoveno: {len(self.adapters)} adaptérů ({len(gw_adapters)} s bránou do internetu).")

    def get_checked_adapters(self) -> list:
        checked = [a for a in self.adapters if a.get("checked", False) and not a.get("cap_exceeded", False)]
        if self.engine.is_running:
            self.active_adapters = checked
        return checked

    def _health_and_hotplug_worker(self) -> None:
        probe_targets = (("1.1.1.1", 53), ("8.8.8.8", 53))
        t_idx = 0
        hotplug_tick = 0
        while True:
            try:
                t_idx = (t_idx + 1) % len(probe_targets)
                target_host, target_port = probe_targets[t_idx]

                hotplug_tick += 1
                if hotplug_tick >= 2 and self.var_auto_hotplug.get():
                    hotplug_tick = 0
                    current_map = get_ip_to_ifindex_map()
                    live_ips = {ip for ip in current_map if not ip.startswith(("127.", "169.254."))}
                    if live_ips != self.known_ips_snapshot:
                        added = live_ips - self.known_ips_snapshot
                        self.known_ips_snapshot = live_ips
                        if added:
                            self.log(f"AUTO-HOTPLUG: Připojena nová síť ({', '.join(added)})!")
                        self.root.after(0, lambda: self.refresh_adapters(hotplug_auto=True))

                for ad in list(self.adapters):
                    if not ad.get("gw"):
                        continue
                    s = None
                    t0 = time.perf_counter()
                    try:
                        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                        s.settimeout(1.2)
                        bind_socket_to_interface(s, ad["ip"], ad["if_index"])
                        s.connect((target_host, target_port))
                        rtt_ms = (time.perf_counter() - t0) * 1000.0
                        prev_ping = ad["ping_ms"]
                        ad["jitter_ms"] = 0.7 * ad["jitter_ms"] + 0.3 * abs(rtt_ms - prev_ping)
                        ad["ping_ms"] = 0.6 * prev_ping + 0.4 * rtt_ms
                        ad["fail_streak"] = 0
                        if not ad["alive"]:
                            ad["alive"] = True
                            self.log(f"Linka {ad['name']} ({ad['ip']}) je znovu ONLINE ({rtt_ms:.0f} ms).")
                    except Exception:
                        ad["fail_streak"] += 1
                        if ad["fail_streak"] >= 2 and ad["alive"]:
                            ad["alive"] = False
                            self.engine.failover_events += 1
                            self.log(f"VÝPADEK LINKY {ad['name']}! Failover přesměroval provoz na zbylé sítě.")
                    finally:
                        if s:
                            try:
                                s.close()
                            except Exception:
                                pass
            except Exception:
                pass
            time.sleep(1.5)

    def update_stats_loop(self) -> None:
        tot_d = 0.0
        tot_u = 0.0
        tot_conns = 0
        checked_ips = {a["ip"] for a in self.get_checked_adapters()}
        min_ping = 999.0

        for ad in self.adapters:
            res = get_if_bytes_by_index(ad["if_index"])
            if res:
                cur_in, cur_out = res
                if ad["last_in"] is not None:
                    diff_in = (cur_in - ad["last_in"]) & 0xFFFFFFFF
                    diff_out = (cur_out - ad["last_out"]) & 0xFFFFFFFF
                    ad["down_mbps"] = (diff_in * 8.0) / 1_000_000.0
                    ad["up_mbps"] = (diff_out * 8.0) / 1_000_000.0
                    ad["used_bytes"] += diff_in + diff_out
                    if ad["ip"] in checked_ips:
                        self.total_session_bytes += diff_in + diff_out
                ad["last_in"] = cur_in
                ad["last_out"] = cur_out

            used_mb = ad["used_bytes"] / (1024.0 * 1024.0)
            if ad["cap_mb"] > 0 and used_mb >= ad["cap_mb"] and not ad["cap_exceeded"]:
                ad["cap_exceeded"] = True
                ad["checked"] = False
                self.log(f"FUP LIMIT: Síť {ad['name']} vyčerpala limit {ad['cap_mb']} MB a byla odpojena!")
                if hasattr(self, "tray") and self.tray:
                    self.tray.show_balloon("Hlídač mobilních dat (FUP)", f"Síť {ad['name']} vyčerpala limit {ad['cap_mb']} MB.")

            d = ad["down_mbps"]
            u = ad["up_mbps"]
            if d + u > ad["peak_mbps"]:
                ad["peak_mbps"] = d + u

            if ad["ip"] in checked_ips:
                tot_d += d
                tot_u += u
                tot_conns += ad["active_conns"]
                if ad["alive"] and ad["ping_ms"] < min_ping:
                    min_ping = ad["ping_ms"]

        tot_both = tot_d + tot_u
        if tot_both > self.peak_total_mbps:
            self.peak_total_mbps = tot_both

        self.combined_history.append(tot_both)
        self.combined_history = self.combined_history[-60:]

        if hasattr(self, "lbl_scope_main") and self.lbl_scope_main.winfo_exists():
            self.lbl_scope_main.config(text=f"{tot_both:.1f} Mbps")
            self.lbl_scope_dl.config(text=f"{tot_d:.1f} Mbps")
            self.lbl_scope_ul.config(text=f"{tot_u:.1f} Mbps")
            self.lbl_scope_peak.config(text=f"{self.peak_total_mbps:.1f} Mbps")
            self._draw_scope_graph()

        if hasattr(self, "lbl_status_big") and self.lbl_status_big.winfo_exists():
            if self.is_downloading:
                self.lbl_status_big.config(text=f"{self.dl_pct:.1f}%")
            else:
                self.lbl_status_big.config(text=f"{tot_both / 8.0:.2f} MB/s")

            mb_t = self.total_session_bytes / (1024.0 * 1024.0)
            vol_str = f"{mb_t / 1024.0:.2f} GB" if mb_t >= 1024.0 else f"{mb_t:.1f} MB"
            dns_racer = self.engine.dns_racer
            self.lbl_status_sub.config(
                text=f"Přeneseno: {vol_str}  •  Aktivní toky: {tot_conns}  •  DNS: {dns_racer.dns_hits} ({dns_racer.last_win_ms:.0f} ms)"
            )
            self.lbl_dl_msg.config(text=self.dl_status_text)

            dl_ratio = (self.dl_pct / 100.0) if self.is_downloading else min(1.0, tot_d / max(50.0, self.peak_total_mbps))
            ul_ratio = min(1.0, tot_u / max(25.0, self.peak_total_mbps * 0.5))
            draw_segmented_bar(self.bar_dl_cv, dl_ratio, C_BAR_BLUE)
            draw_segmented_bar(self.bar_ul_cv, ul_ratio, C_BAR_BLUE)

        for item in self.adapter_rows_ui:
            a = item["adapter"]
            if not item["lbl_spd"].winfo_exists():
                continue
            item["lbl_spd"].config(text=f"⬇ {a['down_mbps']:5.1f}  ⬆ {a['up_mbps']:4.1f} Mbps")
            used_m = a["used_bytes"] / (1024.0 * 1024.0)
            fup_lbl = f"{used_m:.0f}/{a['cap_mb']} MB" if a["cap_mb"] > 0 else "Neomezeno"
            item["btn_fup"].config(text=fup_lbl)

            if a.get("cap_exceeded"):
                item["lbl_ping"].config(text="FUP LIMIT", fg="#B91C1C")
            elif not a.get("gw"):
                item["lbl_ping"].config(text="Lokální", fg=C_MUTED)
            elif not a.get("alive", True):
                item["lbl_ping"].config(text="VÝPADEK", fg="#B91C1C")
            else:
                item["lbl_ping"].config(text=f"{a['ping_ms']:.0f} ms", fg="#15803D")

            ad_load = a["down_mbps"] + a["up_mbps"]
            ad_ratio = min(1.0, ad_load / max(15.0, a["peak_mbps"]))
            pct_str = f"{int(ad_ratio * 100)}%" if ad_load > 0.2 else ("AKTIVNÍ" if a.get("checked") else "VYPNUTO")
            draw_segmented_bar(
                item["bar_cv"],
                ad_ratio if ad_load > 0.2 else (1.0 if a.get("checked") else 0.0),
                C_BAR_GREEN,
                show_pct=pct_str,
            )

        ping_disp = f"{min_ping:.0f} ms" if min_ping < 900 else "-- ms"
        self.hud.update_text(f"DL: {tot_d:5.1f} Mbps  |  UL: {tot_u:4.1f} Mbps  |  Sítě: {len(checked_ips)}  |  {ping_disp}")

        if hasattr(self, "tray") and self.tray:
            info = MODE_INFO[self.engine.current_mode]
            st = info["badge"] if self.engine.is_running else "VYPNUTO"
            self.tray.update_tooltip(f"NetBonder [{st}] — DL: {tot_d:.1f} Mbps | UL: {tot_u:.1f} Mbps")

        self._stats_after_id = self.root.after(1000, self.update_stats_loop)

    def toggle_bonding(self) -> None:
        if not self.engine.is_running:
            self.start_bonding()
        else:
            self.stop_bonding()

    def start_bonding(self) -> None:
        checked = self.get_checked_adapters()
        if len(checked) < 1:
            messagebox.showwarning("Žádný adaptér", "Zaškrtni v dolní tabulce alespoň jednu síť.")
            return

        self._sync_engine_flags()
        self.active_adapters = checked
        self.engine.start(self.get_checked_adapters)

        if self.var_sys_proxy.get():
            try:
                self.prev_proxy_enable, self.prev_proxy_server = enable_system_proxy(self.engine.proxy_port)
                self.proxy_modified = True
            except Exception as exc:
                self.log(f"Nepodařilo se nastavit systémovou proxy: {exc}")

        info = MODE_INFO[self.engine.current_mode]
        names = " + ".join(f"{a['name']} ({a['ip']})" for a in checked)
        self.log(f"BONDING ZAPNUT [{info['title']}] přes {len(checked)} sítě: {names}")

        if hasattr(self, "btn_main_toggle"):
            self.btn_main_toggle.config(text="⏸  Pozastavit Bonding", bg="#B91C1C", activebackground="#991B1B")
        if hasattr(self, "lbl_status_pill"):
            self.lbl_status_pill.config(text=f" ● BONDING AKTIVNÍ ({len(checked)}) ", fg="#15803D", bg="#DCFCE7")

    def stop_bonding(self) -> None:
        self.engine.stop()

        if self.proxy_modified:
            restore_system_proxy(self.prev_proxy_enable, self.prev_proxy_server, self.engine.proxy_port)
            self.proxy_modified = False
        else:
            cleanup_netbonder_proxy()

        self.active_adapters = []
        self.log("BONDING VYPNUT. Síťové nastavení Windows vráceno do normálu.")

        if hasattr(self, "btn_main_toggle"):
            self.btn_main_toggle.config(text="▶  Zapnout Bonding", bg="#1744B8", activebackground="#10328C")
        if hasattr(self, "lbl_status_pill"):
            self.lbl_status_pill.config(text=" ● PŘIPRAVENO ", fg="#334155", bg="#E6EBF4")

    def start_turbo_download(self) -> None:
        if self.is_downloading:
            return
        url = self.ent_url.get().strip()
        if not url.startswith(("http://", "https://")):
            messagebox.showwarning("Neplatná URL", "Zadej prosím platnou http:// nebo https:// adresu souboru.")
            return
        checked = self.get_checked_adapters()
        if not checked:
            messagebox.showwarning("Žádná síť", "Zaškrtni prosím alespoň jednu síť.")
            return

        num_threads = int(self.cmb_threads.get() or "16")
        self.is_downloading = True
        self.dl_pct = 0.0
        self.btn_turbo_dl.config(state="disabled", text="Stahuji...")
        self.dl_status_text = f"Spouštím paralelní stažení ({num_threads} vláken)..."

        def worker():
            try:
                def on_prog(pct, done_b, total_b, mbps, fname):
                    self.dl_pct = pct
                    self.dl_status_text = f"Stahuji {fname}: {done_b / (1024 * 1024):.1f}/{total_b / (1024 * 1024):.1f} MB ({mbps:.1f} Mbps)"

                save_path, fname, avg_mbps = self.engine.download_file_multiwan(url, checked, num_threads, progress_cb=on_prog)
                self.dl_pct = 100.0
                self.dl_status_text = f"Dokončeno: {fname} — {avg_mbps:.1f} Mbps ({avg_mbps / 8:.2f} MB/s)"
                self.log(f"TURBO STAHOVÁNÍ DOKONČENO ({save_path}) — Rychlost: {avg_mbps:.1f} Mbps!")
            except Exception as exc:
                self.dl_status_text = f"Chyba: {exc}"
                self.log(f"Chyba Turbo Downloaderu: {exc}")
            finally:
                self.is_downloading = False
                self.root.after(0, lambda: self.btn_turbo_dl.config(state="normal", text="⬇ Stáhnout přes všechny sítě"))

        threading.Thread(target=worker, daemon=True).start()

    def run_speed_test(self) -> None:
        if self.is_speedtesting:
            return
        checked = self.get_checked_adapters()
        if not checked:
            messagebox.showinfo("Vyber sítě", "Zaškrtni prosím alespoň jednu síť pro test rychlosti.")
            return
        self.is_speedtesting = True
        self.btn_speedtest.config(state="disabled", text="⏳ Testuji...")
        info = MODE_INFO[self.engine.current_mode]
        names = " + ".join(a["name"] for a in checked)
        self.dl_status_text = f"Fáze 1/2: Měřím Spojený DOWNLOAD ({len(checked)} sítě)..."
        self.log(f"Spouštím test v režimu [{info['badge']}] přes {len(checked)} sítě: {names}...")

        def worker():
            try:
                def on_status(msg):
                    self.dl_status_text = msg

                grand_dl, grand_ul, summary = self.engine.run_dual_speedtest(checked, status_cb=on_status)
                self.dl_status_text = f"Test hotov: DOWNLOAD {grand_dl:.1f} Mbps | UPLOAD {grand_ul:.1f} Mbps"
                self.log(f"VÝSLEDEK TESTU ({summary}) => SPOJENÝ DOWNLOAD: {grand_dl:.1f} Mbps | SPOJENÝ UPLOAD: {grand_ul:.1f} Mbps!")
            except Exception as exc:
                self.dl_status_text = f"Chyba testu: {exc}"
                self.log(f"Chyba při měření rychlosti: {exc}")
            finally:
                self.is_speedtesting = False
                self.root.after(0, lambda: self.btn_speedtest.config(state="normal", text="🚀 Změřit Download + Upload"))

        threading.Thread(target=worker, daemon=True).start()


def launch_app() -> None:
    """Create the Tk root window and start the NetBonder Pro event loop."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            try:
                ctypes.windll.user32.SetProcessDPIAware()
            except Exception:
                pass

    root = tk.Tk()
    NetBonderApp(root)
    root.mainloop()
