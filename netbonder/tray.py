"""Native Win32 System Tray icon and context menu using ctypes."""

import ctypes
from ctypes import wintypes
import threading
import time

from netbonder.constants import (
    MODE_LOCAL_LB,
    MODE_REDUNDANT,
    MODE_SPEED,
    MODE_SPEED_PLUS,
)

WM_USER = 0x0400
WM_TRAYICON = WM_USER + 20
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_LBUTTONUP = 0x0202

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_INFO = 0x00000010

TPM_LEFTALIGN = 0x0000
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080
MF_STRING = 0x00000000
MF_CHECKED = 0x00000008
MF_SEPARATOR = 0x00000800

WNDPROCTYPE = ctypes.WINFUNCTYPE(ctypes.c_longlong, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", wintypes.WCHAR * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", wintypes.WCHAR * 256),
        ("uTimeoutOrVersion", wintypes.UINT),
        ("szInfoTitle", wintypes.WCHAR * 64),
        ("dwInfoFlags", wintypes.DWORD),
    ]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROCTYPE),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
    ]


class SystemTrayIcon:
    """Windows taskbar notification area icon running its own Win32 message pump."""

    def __init__(self, app):
        self.app = app
        self.hwnd = None
        self.nid = None
        self.running = True
        self._wndproc_ref = WNDPROCTYPE(self._wnd_proc)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        shell32 = ctypes.windll.shell32

        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = ctypes.c_longlong

        hinst = kernel32.GetModuleHandleW(None)
        class_name = f"NetBonderTrayWnd_{int(time.time() * 1000)}"

        wc = WNDCLASSW()
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinst
        wc.lpszClassName = class_name
        user32.RegisterClassW(ctypes.byref(wc))

        self.hwnd = user32.CreateWindowExW(
            0, class_name, "NetBonderTray", 0,
            0, 0, 0, 0, 0, 0, hinst, None,
        )

        hicon = shell32.ExtractIconW(hinst, "shell32.dll", 13)
        if not hicon or hicon == 1:
            hicon = user32.LoadIconW(0, ctypes.cast(32512, wintypes.LPCWSTR))

        self.nid = NOTIFYICONDATAW()
        self.nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        self.nid.hWnd = self.hwnd
        self.nid.uID = 1
        self.nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        self.nid.uCallbackMessage = WM_TRAYICON
        self.nid.hIcon = hicon
        self.nid.szTip = "NetBonder Pro — Spojovač rychlostí"

        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self.nid))

        msg = wintypes.MSG()
        while self.running and user32.GetMessageW(ctypes.byref(msg), 0, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def update_tooltip(self, text: str) -> None:
        if not self.nid or not self.hwnd:
            return
        try:
            self.nid.uFlags = NIF_TIP
            self.nid.szTip = text[:127]
            ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))
        except Exception:
            pass

    def show_balloon(self, title: str, info: str) -> None:
        if not self.nid or not self.hwnd:
            return
        try:
            self.nid.uFlags = NIF_INFO | NIF_TIP
            self.nid.szInfoTitle = title[:63]
            self.nid.szInfo = info[:255]
            self.nid.dwInfoFlags = 1
            ctypes.windll.shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self.nid))
        except Exception:
            pass

    def destroy(self) -> None:
        self.running = False
        if self.nid and self.hwnd:
            try:
                ctypes.windll.shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self.nid))
                ctypes.windll.user32.PostMessageW(self.hwnd, 0x0012, 0, 0)
            except Exception:
                pass

    def _show_context_menu(self) -> None:
        user32 = ctypes.windll.user32
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, MF_STRING, 1001, "Otevřít NetBonder Pro")
        toggle_label = "Vypnout Bonding" if self.app.engine.is_running else "Zapnout Bonding"
        user32.AppendMenuW(menu, MF_STRING, 1002, toggle_label)
        hud_label = "Mini HUD okno: ZAP" if self.app.hud.visible else "Mini HUD okno: VYP"
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if self.app.hud.visible else 0), 1005, hud_label)
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)

        m = self.app.engine.current_mode
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if m == MODE_SPEED_PLUS else 0), 2003, "Režim: Speed+ Hybrid")
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if m == MODE_SPEED else 0), 2001, "Režim: Speed Mode")
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if m == MODE_REDUNDANT else 0), 2002, "Režim: Redundant Mode")
        user32.AppendMenuW(menu, MF_STRING | (MF_CHECKED if m == MODE_LOCAL_LB else 0), 2004, "Režim: Local Load Balancer")

        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, 1003, "Spustit test rychlosti (DL + UL)")
        user32.AppendMenuW(menu, MF_STRING, 1004, "Ukončit program")

        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)
        cmd = user32.TrackPopupMenu(
            menu,
            TPM_LEFTALIGN | TPM_RETURNCMD | TPM_NONOTIFY,
            pt.x, pt.y, 0, self.hwnd, None,
        )
        user32.DestroyMenu(menu)

        if cmd == 1001:
            self.app.root.after(0, self.app.restore_from_tray)
        elif cmd == 1002:
            self.app.root.after(0, self.app.toggle_bonding)
        elif cmd == 1003:
            self.app.root.after(0, self.app.restore_from_tray)
            self.app.root.after(100, self.app.run_speed_test)
        elif cmd == 1004:
            self.app.root.after(0, self.app.quit_completely)
        elif cmd == 1005:
            self.app.root.after(0, self.app.toggle_hud)
        elif cmd == 2001:
            self.app.root.after(0, lambda: self.app.set_mode(MODE_SPEED))
        elif cmd == 2002:
            self.app.root.after(0, lambda: self.app.set_mode(MODE_REDUNDANT))
        elif cmd == 2003:
            self.app.root.after(0, lambda: self.app.set_mode(MODE_SPEED_PLUS))
        elif cmd == 2004:
            self.app.root.after(0, lambda: self.app.set_mode(MODE_LOCAL_LB))

    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAYICON:
            if lparam in (WM_LBUTTONDBLCLK, WM_LBUTTONUP):
                self.app.root.after(0, self.app.restore_from_tray)
            elif lparam == WM_RBUTTONUP:
                self._show_context_menu()
            return 0
        return ctypes.windll.user32.DefWindowProcW(hwnd, msg, wparam, lparam)
