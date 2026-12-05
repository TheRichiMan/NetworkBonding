# ⚡ NetBonder Pro

**NetBonder Pro** is a lightweight, zero-dependency Windows Multi-WAN network load balancer and speed combiner written in pure Python (`asyncio` + `tkinter` + Win32 `ctypes`).

It combines bandwidth across **Ethernet**, **Wi-Fi**, and **multiple USB-tethered mobile hotspots** simultaneously on a single Windows PC — without requiring any external VPN or paid cloud relay server.

---

## 🧠 How It Works Under the Hood

By default, Windows routes all outbound traffic through whichever interface has the lowest routing metric (typically Ethernet), leaving secondary links like Wi-Fi or USB hotspots idle even when connected. Calling `socket.bind((ip, 0))` alone is often ignored by the Windows Weak Host Model.

NetBonder Pro solves this at the socket level using the Windows kernel option **`IP_UNICAST_IF` (`IPPROTO_IP`, option `31`)** mapped to each adapter's exact `ifIndex` from `iphlpapi.dll` (`GetIpAddrTable`):

```mermaid
flowchart LR
    Apps["Steam / Browsers / Google Drive"] -->|"TCP / HTTP / HTTPS / SOCKS5\n127.0.0.1:18888"| Engine["BondingEngine\n(asyncio Proxy + QoS Scheduler)"]
    Engine -->|"IP_UNICAST_IF = eth_idx"| NIC1["Ethernet (LAN)"]
    Engine -->|"IP_UNICAST_IF = wifi_idx"| NIC2["Wi-Fi Hotspot"]
    Engine -->|"IP_UNICAST_IF = usb_idx"| NIC3["USB Tethered Phone(s)"]
```

- **Zero external dependencies:** Uses only the Python 3.9+ standard library (`asyncio`, `socket`, `ctypes`, `winreg`, `tkinter`).
- **Browser QUIC Policy Control:** Temporarily sets `QuicAllowed = 0` for Chrome, Edge, and Brave while active so HTTP/3 UDP streams fall back to multi-connection TCP through the local bonder (and restores everything cleanly on stop/exit).
- **Orphan Proxy Protection:** Automatically cleans up any leftover `127.0.0.1:18888` proxy settings via `atexit` and startup checks so your internet never stays blocked when the app is closed.

---

## 🎛 Bonding Modes Explained

NetBonder Pro provides **4 selectable operating modes** that can be switched live without restarting active downloads:

| Mode | Best For | Speed Behavior | Latency & Stability | Data Usage |
| :--- | :--- | :--- | :--- | :--- |
| **🎯 Speed+ Hybrid** *(Default)* | Everyday use: gaming/calls + Steam/web downloads | Combines all selected links for bulk downloads | Prioritizes low-ping / low-jitter link for calls & games | Normal |
| **⚡ Speed Mode** | Maximum download & upload throughput | Capacity-weighted distribution across all NICs | Instant failover to healthy links on disconnect | Normal |
| **🛡 Redundant Mode** | Critical voice/video calls & live streaming | Capped at fastest single link | Opens connections across up to 3 links simultaneously, picks fastest | Higher |
| **🔀 Local LB** | Minimal overhead / direct local balancing | Strict Least-Connections / Round-Robin | Basic failover across active interfaces | Normal |

### Detailed Breakdown

1. **🎯 Speed+ Hybrid (`speed_plus`)**
   - Inspects destination hostnames and real-time ports (Twitch, Discord, Zoom, Teams, Riot, Valve game ports, WebRTC/STUN).
   - Real-time traffic is routed to the interface with the lowest latency/jitter (or locked to wired Ethernet when **Game Zero-Lag Lock** is enabled).
   - Background downloads (Steam CDN depots, browser multi-file transfers, Google Drive) are distributed across all selected WAN adapters for combined throughput.

2. **⚡ Speed Mode (`speed`)**
   - Measures real-time interface throughput (`GetIfEntry`) and active connection counts to route new connections proportionally to available capacity, ensuring slower mobile hotspots never bottleneck a faster fiber Ethernet line.
   - Continuous background health probing (`1.1.1.1:53` / `8.8.8.8:53`) detects link drops and triggers immediate failover to remaining interfaces.

3. **🛡 Redundant Mode (`redundant`)**
   - Performs **Multipath Connection Racing** across up to 3 active interfaces simultaneously, keeping the fastest connection and cleanly closing slower redundant legs.
   - Minimizes connection setup latency spikes and jitter during unstable wireless conditions.

4. **🔀 Local Load Balancer (`local_lb`)**
   - Distributes outbound sockets strictly by lowest active connection count and round-robin rotation without latency/QoS heuristics.

---

## ✨ Key Features

- **Multi-WAN Turbo Downloader:** Splits a single large HTTP/HTTPS file download into 4–24 parallel `Range` chunks distributed across all active NICs (bypassing both per-connection and per-IP server throttles when range requests are supported).
- **Dual-Phase Speedtest:** Built-in parallel Download + Upload benchmark across all checked network adapters.
- **Mobile Data FUP Limiter:** Set per-adapter data caps (in MB); automatically detaches a hotspot from bonding when its threshold is reached.
- **Auto-Plug & Play (USB Hotplug):** Automatically detects newly connected USB-tethered phones or Wi-Fi hotspots every ~3 seconds and adds them to the active pool.
- **Multi-DNS Racing:** Fires parallel UDP Type-A queries to `1.1.1.1` and `8.8.8.8` across active interfaces and caches the fastest response.
- **Responsive Modern XP UI & System Tray:** Scales cleanly from 720p laptops to 4K monitors, includes a draggable **Mini HUD** widget, and minimizes to the Windows System Tray.

---

## 📁 Project Structure

```text
NetBonder/
├── NetBonder.py            # Application entry point
├── Spustit_NetBonder.cmd   # Windows quick launcher
├── pyproject.toml          # Project metadata
├── netbonder/
│   ├── constants.py        # Palette, mode definitions, QoS host patterns
│   ├── win32_net.py        # iphlpapi wrappers, IP_UNICAST_IF, proxy registry management
│   ├── dns_racer.py        # Parallel UDP DNS racing & cache
│   ├── engine.py           # Asyncio proxy server, scheduler, Turbo Downloader, Speedtest
│   ├── tray.py             # Native Win32 System Tray icon & menu
│   └── ui.py               # Responsive Modern XP GUI & Mini HUD
├── scripts/
│   └── build_portable.ps1  # Builds standalone NetBonder_Portable bundle
└── tests/
    └── test_netbonder.py   # Unit & local proxy integration tests
```

---

## 🚀 Getting Started

### Run from source (Windows 10 / 11, Python 3.9+)

```powershell
py NetBonder.py
```

### Run Tests

```powershell
py -m unittest discover -s tests -v
```

### Build Standalone Portable Bundle

To generate a self-contained `NetBonder_Portable/` folder (with an isolated signed Python runtime that runs on machines without Python installed and avoids unsigned-`.exe` Smart App Control blocks):

```powershell
powershell -ExecutionPolicy Bypass -File scripts/build_portable.ps1
```

---

## 📜 License

MIT License — see [LICENSE](LICENSE).
