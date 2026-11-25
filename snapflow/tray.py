"""Native Windows notification-area icon and menu."""

from __future__ import annotations

import logging
from collections.abc import Callable
from contextlib import suppress
from io import BytesIO
from uuid import uuid4

import pywintypes
import win32api
import win32con
import win32gui
from PIL import Image, ImageDraw

from .clipboard import ClipboardMonitor
from .settings import DetectionMode

_LOG = logging.getLogger(__name__)
_WM_TRAY = win32con.WM_APP + 2
_TOGGLE_PAUSE, _ALL, _SNIPPING, _EXIT = range(1, 5)


def _capture_icon() -> int:
    with Image.new("RGBA", (32, 32)) as image, BytesIO() as data:
        draw = ImageDraw.Draw(image)
        draw.rounded_rectangle((1, 1, 30, 30), radius=8, fill="#9af1c9")
        for x, dx in ((7, 1), (24, -1)):
            for y, dy in ((7, 1), (24, -1)):
                draw.line(((x, y + dy * 5), (x, y), (x + dx * 5, y)), fill="#10201c", width=2)
        draw.ellipse((13, 13, 18, 18), fill="#10201c")
        image.save(data, format="PNG")
        return win32gui.CreateIconFromResource(data.getvalue(), True)


class TrayIcon:
    """Manage the tray icon on the GUI thread and defer actions to its event loop."""

    def __init__(
        self,
        monitor: ClipboardMonitor,
        schedule: Callable[[Callable[[], None]], object],
        on_mode: Callable[[DetectionMode], None],
        on_exit: Callable[[], None],
    ) -> None:
        self._monitor = monitor
        self._schedule = schedule
        self._on_mode = on_mode
        self._on_exit = on_exit
        self._instance = win32api.GetModuleHandle(None)
        self._taskbar_created = win32gui.RegisterWindowMessage("TaskbarCreated")
        self._atom = self._hwnd = self._icon = 0

    def start(self) -> None:
        """Register the icon and its hidden message window with Explorer."""
        if self._hwnd:
            return
        window_class = win32gui.WNDCLASS()
        window_class.hInstance = self._instance
        window_class.lpszClassName = f"SnapFlowTray-{uuid4()}"
        window_class.lpfnWndProc = self._handle_message
        self._atom = win32gui.RegisterClass(window_class)
        try:
            self._icon = _capture_icon()
            self._hwnd = win32gui.CreateWindow(
                self._atom, "SnapFlow", win32con.WS_POPUP, 0, 0, 0, 0, 0, 0, self._instance, None
            )
            win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, self._icon_data())
        except Exception:
            self.stop()
            raise

    def stop(self) -> None:
        """Remove the icon and release all allocated Windows resources."""
        if self._hwnd:
            with suppress(pywintypes.error):
                win32gui.Shell_NotifyIcon(win32gui.NIM_DELETE, (self._hwnd, 1))
            win32gui.DestroyWindow(self._hwnd)
            self._hwnd = 0
        if self._icon:
            win32gui.DestroyIcon(self._icon)
            self._icon = 0
        if self._atom:
            win32gui.UnregisterClass(self._atom, self._instance)
            self._atom = 0

    def _icon_data(self) -> tuple[int, int, int, int, int, str]:
        status = "на паузе" if self._monitor.paused else "отслеживание включено"
        flags = win32gui.NIF_MESSAGE | win32gui.NIF_ICON | win32gui.NIF_TIP
        return self._hwnd, 1, flags, _WM_TRAY, self._icon, f"SnapFlow · {status}"

    def _handle_message(self, hwnd: int, message: int, wparam: int, lparam: int) -> int:
        try:
            if message == _WM_TRAY and lparam in (win32con.WM_RBUTTONUP, win32con.WM_LBUTTONUP):
                self._show_menu(hwnd)
                return 0
            if message == win32con.WM_COMMAND:
                action = win32api.LOWORD(wparam)
                if action == _TOGGLE_PAUSE:
                    self._schedule(self._toggle_pause)
                elif action == _ALL:
                    self._schedule(lambda: self._on_mode(DetectionMode.ALL_IMAGES))
                elif action == _SNIPPING:
                    self._schedule(lambda: self._on_mode(DetectionMode.SNIPPING_TOOL))
                elif action == _EXIT:
                    self._schedule(self._on_exit)
                return 0
            if message == self._taskbar_created and self._hwnd:
                win32gui.Shell_NotifyIcon(win32gui.NIM_ADD, self._icon_data())
                return 0
        except pywintypes.error:
            _LOG.exception("Could not handle a tray message")
            return 0
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

    def _toggle_pause(self) -> None:
        if self._monitor.paused:
            self._monitor.resume()
        else:
            self._monitor.pause()
        try:
            win32gui.Shell_NotifyIcon(win32gui.NIM_MODIFY, self._icon_data())
        except pywintypes.error:
            _LOG.debug("Could not refresh tray tooltip", exc_info=True)

    def _show_menu(self, hwnd: int) -> None:
        menu = win32gui.CreatePopupMenu()
        try:
            text = "Возобновить отслеживание" if self._monitor.paused else "Приостановить отслеживание"
            win32gui.AppendMenu(menu, win32con.MF_STRING, _TOGGLE_PAUSE, text)
            win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            win32gui.AppendMenu(menu, win32con.MF_STRING, _ALL, "Все изображения из буфера")
            win32gui.AppendMenu(menu, win32con.MF_STRING, _SNIPPING, "Только «Ножницы» (по источнику)")
            checked = _ALL if self._monitor.detection_mode == DetectionMode.ALL_IMAGES else _SNIPPING
            win32gui.CheckMenuRadioItem(menu, _ALL, _SNIPPING, checked, win32con.MF_BYCOMMAND)
            win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
            win32gui.AppendMenu(menu, win32con.MF_STRING, _EXIT, "Выйти из SnapFlow")
            x, y = win32gui.GetCursorPos()
            with suppress(pywintypes.error):
                win32gui.SetForegroundWindow(hwnd)
            flags = win32con.TPM_RIGHTBUTTON | win32con.TPM_RIGHTALIGN | win32con.TPM_BOTTOMALIGN
            win32gui.TrackPopupMenu(menu, flags, x, y, 0, hwnd, None)
            win32gui.PostMessage(hwnd, win32con.WM_NULL, 0, 0)
        finally:
            win32gui.DestroyMenu(menu)
