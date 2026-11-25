import sys
import unittest
from unittest.mock import patch

from snapflow import ClipboardMonitor, DetectionMode


@unittest.skipUnless(sys.platform == "win32", "requires Win32")
class TrayTests(unittest.TestCase):
    def test_native_popup_has_pause_options_and_exit(self):
        import win32con
        import win32gui

        from snapflow.tray import TrayIcon

        monitor = ClipboardMonitor(DetectionMode.SNIPPING_TOOL)
        monitor.pause()
        tray = TrayIcon(monitor, lambda action: action(), lambda _: None, lambda: None)

        def inspect_menu(menu, *args):
            self.assertEqual(win32gui.GetMenuItemCount(menu), 6)
            self.assertTrue(win32gui.GetMenuState(menu, 3, win32con.MF_BYCOMMAND) & win32con.MF_CHECKED)

        with (
            patch.object(win32gui, "SetForegroundWindow"),
            patch.object(win32gui, "TrackPopupMenu", side_effect=inspect_menu) as popup,
            patch.object(win32gui, "PostMessage"),
        ):
            tray._show_menu(0)
        popup.assert_called_once()
