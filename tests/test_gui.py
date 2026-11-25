import gc
import importlib.util
import sys
import tempfile
import unittest
import weakref
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from PIL import Image

from snapflow import PngStorage, Screenshot


@unittest.skipUnless(
    sys.platform == "win32" and importlib.util.find_spec("customtkinter") is not None,
    "requires the Windows GUI extra",
)
class SaveDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import tkinter

        import customtkinter as ctk

        try:
            ctk.set_appearance_mode("dark")
            cls.root = ctk.CTk()
        except tkinter.TclError as error:
            raise unittest.SkipTest(f"Tk is unavailable: {error}") from error
        cls.root.withdraw()
        cls.addClassCleanup(cls.root.destroy)

    def setUp(self):
        from snapflow.gui import SaveDialog

        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.result = []
        with Image.new("RGB", (320, 180), "teal") as original:
            shot = Screenshot(original)
        self.dialog = SaveDialog(self.root, shot, self.folder, PngStorage(), self.result.append)
        self.addCleanup(self._close_dialog)
        self.root.update()

    def _close_dialog(self):
        if self.dialog is not None and self.dialog.winfo_exists():
            self.dialog.destroy()

    def _set_name(self, name):
        self.dialog._name_entry.delete(0, "end")
        self.dialog._name_entry.insert(0, name)

    def test_collision_keeps_dialog_open_and_then_allows_another_name(self):
        self._set_name("Existing")
        existing = self.folder / "Existing.png"
        existing.write_bytes(b"keep me")
        with patch("snapflow.gui.messagebox.askyesno", return_value=False) as confirm:
            self.dialog._save()
        confirm.assert_called_once()
        self.assertTrue(self.dialog.winfo_exists())
        self.assertEqual(existing.read_bytes(), b"keep me")
        self._set_name("New")
        self.dialog._save()
        self.assertEqual(self.result, [self.folder / "New.png"])

    def test_confirmed_replacement_saves_new_image_and_closes_dialog(self):
        self._set_name("Existing")
        existing = self.folder / "Existing.png"
        existing.write_bytes(b"old screenshot")
        with patch("snapflow.gui.messagebox.askyesno", return_value=True) as confirm:
            self.dialog._save()
        self.assertEqual(self.result, [existing])
        self.assertFalse(self.dialog.winfo_exists())
        self.assertEqual(confirm.call_args.kwargs["parent"], self.dialog)
        self.assertEqual(confirm.call_args.kwargs["default"], "no")
        with Image.open(existing) as image:
            self.assertEqual(image.size, (320, 180))
            self.assertEqual(image.getpixel((0, 0)), (0, 128, 128))

    def test_replacement_error_keeps_dialog_and_original_image(self):
        self._set_name("Existing")
        existing = self.folder / "Existing.png"
        existing.write_bytes(b"old screenshot")
        with (
            patch("snapflow.gui.messagebox.askyesno", return_value=True),
            patch.object(Path, "replace", side_effect=PermissionError),
            self.assertLogs("snapflow.gui", level="WARNING"),
        ):
            self.dialog._save()
        self.assertTrue(self.dialog.winfo_exists())
        self.assertEqual(existing.read_bytes(), b"old screenshot")
        self.assertEqual(self.result, [])

    def test_dialog_is_modeless_and_discard_does_not_save(self):
        self.assertIsNone(self.dialog.grab_current())
        self.assertFalse(self.dialog.attributes("-topmost"))
        self.root.after(250, self.root.quit)
        self.root.mainloop()
        self.dialog.focus_force()
        self.root.update()
        self.dialog.event_generate("<Escape>")
        self.assertEqual(self.result, [None])
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_enter_saves_when_filename_field_has_focus(self):
        self._set_name("Keyboard")
        self.root.after(250, self.root.quit)
        self.root.mainloop()
        self.dialog._name_entry.focus_force()
        self.root.update()
        self.dialog.event_generate("<Return>")
        self.assertEqual(self.result, [self.folder / "Keyboard.png"])

    def test_new_dialog_activates_filename_and_allows_switching_away(self):
        import tkinter as tk

        import win32gui

        other = tk.Toplevel(self.root)
        self.addCleanup(other.destroy)
        other.focus_force()
        self.root.update()
        self.root.after(300, self.root.quit)
        self.root.mainloop()
        self.assertEqual(self.root.focus_get(), self.dialog._name_entry._entry)
        hwnd = win32gui.GetParent(self.dialog.winfo_id())
        self.assertEqual(win32gui.GetForegroundWindow(), hwnd)
        self.assertFalse(self.dialog.attributes("-topmost"))
        other.focus_force()
        self.root.update()
        self.assertEqual(self.root.focus_get(), other)

    def test_dialog_opens_when_the_foreground_window_has_closed(self):
        from snapflow.gui import SaveDialog

        self._close_dialog()
        with patch("snapflow.gui.win32gui.GetForegroundWindow", return_value=1):
            with Image.new("RGB", (320, 180), "teal") as original:
                shot = Screenshot(original)
            self.dialog = SaveDialog(self.root, shot, self.folder, PngStorage(), self.result.append)
            self.root.after(300, self.root.quit)
            self.root.mainloop()
        self.assertTrue(self.dialog.winfo_viewable())

    def test_edit_shortcuts_use_windows_keycodes_in_both_fields(self):
        shortcuts = {65: "<<SelectAll>>", 67: "<<Copy>>", 86: "<<Paste>>", 88: "<<Cut>>"}
        # CTk schedules title-bar and focus setup shortly after window creation.
        self.root.after(250, self.root.quit)
        self.root.mainloop()
        # Consume virtual events to avoid touching the user's clipboard.
        for entry in (self.dialog._name_entry, self.dialog._folder_entry):
            widget = entry._entry
            events = []
            for virtual_event in shortcuts.values():
                widget.bind(virtual_event, lambda event, name=virtual_event: events.append(name) or "break")
            widget.focus_force()
            self.root.update()
            for keycode, expected in shortcuts.items():
                for state in (4, 12):  # Ctrl, and Ctrl with Num Lock enabled on Windows.
                    with self.subTest(field=str(widget), keycode=keycode, state=state):
                        events.clear()
                        widget.event_generate("<KeyPress>", keycode=keycode, state=state)
                        self.assertEqual(events, [expected])

    def test_preview_and_dialog_are_released_on_close(self):
        screenshot = weakref.ref(self.dialog._screenshot)
        dialog = weakref.ref(self.dialog)
        self.dialog._discard()
        self.dialog = None
        gc.collect()
        self.root.update()
        self.assertIsNone(screenshot())
        self.assertIsNone(dialog())

    def test_rapid_queue_processing_does_not_call_destroyed_windows(self):
        from dataclasses import replace
        from snapflow.gui import SnapFlowApp

        self._close_dialog()
        app = SnapFlowApp(self.root)
        app._settings = replace(app._settings, last_folder=self.folder)
        errors = []
        for index in range(15):
            with Image.new("RGB", (320 + index, 180), "teal") as original:
                app._monitor._queue.put(Screenshot(original))

        def close_next():
            if app._dialog is not None:
                app._dialog._discard()
            if app._monitor.pending_count or app._dialog is not None:
                self.root.after(8, close_next)
            else:
                self.root.after(350, self.root.quit)

        with patch.object(self.root, "report_callback_exception", side_effect=lambda *exc: errors.append(exc)):
            app._update_dialog()
            self.root.after(5, close_next)
            deadline = self.root.after(7000, self.root.quit)
            self.root.mainloop()
            self.root.after_cancel(deadline)
            self.root.after_cancel(app._queue_timer)
        self.assertEqual(app._monitor.pending_count, 0)
        self.assertIsNone(app._dialog)
        self.assertEqual(errors, [])

    def test_wide_preview_fits_at_increased_widget_scaling(self):
        import customtkinter as ctk

        from snapflow.gui import SaveDialog

        self._close_dialog()
        self.addCleanup(ctk.set_widget_scaling, 1.0)
        self.addCleanup(self._close_dialog)
        ctk.set_widget_scaling(1.5)
        with Image.new("RGB", (1920, 540), "teal") as original:
            shot = Screenshot(original)
        self.dialog = SaveDialog(self.root, shot, self.folder, PngStorage(), self.result.append)
        self.root.update()
        panel = self.dialog._preview_panel
        preview = self.dialog._preview_label
        self.assertLessEqual(preview.winfo_width(), panel.winfo_width())
        self.assertLessEqual(preview.winfo_height(), panel.winfo_height())


@unittest.skipUnless(
    sys.platform == "win32" and importlib.util.find_spec("customtkinter") is not None,
    "requires the Windows GUI extra",
)
class DesktopInstanceTests(unittest.TestCase):
    def test_second_launch_does_not_create_another_application(self):
        from snapflow import gui

        def launch_second():
            if run.call_count == 1:
                gui.run_gui()

        with (
            patch.object(gui, "_INSTANCE_MUTEX", "Local\\SnapFlowTest-" + uuid4().hex, create=True),
            patch.object(gui.ctk, "CTk") as create_root,
            patch.object(gui.SnapFlowApp, "run", side_effect=launch_second) as run,
        ):
            gui.run_gui()
        self.assertEqual(run.call_count, 1)
        create_root.assert_called_once()
