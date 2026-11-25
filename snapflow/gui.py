"""CustomTkinter save window and desktop application."""

from __future__ import annotations

import logging
import ctypes
from ctypes import wintypes
import math
import os
import tkinter as tk
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from queue import Empty
from tkinter import filedialog, messagebox

import customtkinter as ctk
import pywintypes
import win32api
import win32con
import win32event
import win32gui
import win32process
import winerror
from customtkinter.windows.widgets.scaling import ScalingTracker
from win32com.shell import shell, shellcon

from . import ClipboardMonitor, DetectionMode, PngStorage, Screenshot, Settings, SettingsStore
from .tray import TrayIcon

_LOG = logging.getLogger(__name__)
_BG, _PANEL, _FIELD, _LINE = "#15191c", "#1e2428", "#191f23", "#424d54"
_TEXT, _MUTED, _ERROR = "#f2f5f4", "#aebbbd", "#ffada7"
_ACCENT, _ACCENT_HOVER, _ACCENT_TEXT = "#9af1c9", "#b3f7d9", "#10201c"
_PANEL_WIDTH, _PANEL_HEIGHT = 450, 224
_EDIT_SHORTCUTS = {65: "<<SelectAll>>", 67: "<<Copy>>", 86: "<<Paste>>", 88: "<<Cut>>"}
_INSTANCE_MUTEX = "Local\\SnapFlow.Desktop"


def _work_area() -> tuple[int, int, int, int]:
    try:
        foreground = win32gui.GetForegroundWindow()
        monitor = win32api.MonitorFromWindow(foreground, win32con.MONITOR_DEFAULTTONEAREST)
        return win32api.GetMonitorInfo(monitor)["Work"]
    except pywintypes.error:
        # The snipping overlay can disappear before Windows resolves its monitor.
        monitor = win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY)
        return win32api.GetMonitorInfo(monitor)["Work"]


class SaveDialog(ctk.CTkToplevel):
    """Present a single screenshot in a modeless top-level save window."""

    # CTk 5.2 changes title-bar color by calling update() during construction.
    # That reenters queue callbacks and can close a window before it finishes opening.
    _deactivate_windows_window_header_manipulation = True

    def __init__(
        self,
        root: ctk.CTk,
        screenshot: Screenshot,
        folder: Path,
        storage: PngStorage,
        on_done: Callable[[Path | None], None],
    ) -> None:
        left, top, right, bottom = _work_area()
        super().__init__(root, fg_color=_BG)
        self.withdraw()
        self.title("SnapFlow")
        self.resizable(False, False)
        self._screenshot, self._storage, self._on_done = screenshot, storage, on_done
        self._status = tk.StringVar(self)
        self._count = tk.StringVar(self)
        self._build(folder)
        self.protocol("WM_DELETE_WINDOW", self._discard)
        for key in ("<Return>", "<KP_Enter>"):
            self.bind(key, self._save)
        self.bind("<Escape>", self._discard)
        self.update_idletasks()
        self._fit_preview(bottom - top)
        self.update_idletasks()
        width, height = self.winfo_reqwidth(), self.winfo_reqheight()
        # Set only the origin. Tk and CTk size the contents at the current DPI.
        x = left + max(0, (right - left - width) // 2)
        y = top + max(0, (bottom - top - height - 40) // 2)
        self.wm_geometry(f"+{x}+{y}")
        self._set_dark_titlebar()
        self.deiconify()
        self.lift()
        self._name_entry.focus_set()
        self._name_entry.select_range(0, "end")
        self.after(220, self._present)

    def _set_dark_titlebar(self) -> None:
        # Set DWM styling without running a nested Tk event loop.
        try:
            function = ctypes.WinDLL("dwmapi").DwmSetWindowAttribute
            function.argtypes = (wintypes.HWND, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD)
            function.restype = ctypes.c_long
            enabled = ctypes.c_int(1)
            hwnd = win32gui.GetParent(self.winfo_id())
            function(hwnd, 20, ctypes.byref(enabled), ctypes.sizeof(enabled))
        except OSError:
            _LOG.debug("Could not apply dark title-bar styling", exc_info=True)

    def _present(self) -> None:
        foreground_thread = 0
        try:
            foreground = win32gui.GetForegroundWindow()
            if foreground:
                foreground_thread = win32process.GetWindowThreadProcessId(foreground)[0]
        except pywintypes.error:
            _LOG.debug("The foreground window closed before activation", exc_info=True)
        current_thread = win32api.GetCurrentThreadId()
        attached = False
        self.attributes("-topmost", True)
        try:
            if foreground_thread and foreground_thread != current_thread:
                try:
                    win32process.AttachThreadInput(current_thread, foreground_thread, True)
                    attached = True
                except pywintypes.error:
                    _LOG.debug("Could not attach to the foreground input queue", exc_info=True)
            self.lift()
            try:
                win32gui.SetForegroundWindow(win32gui.GetParent(self.winfo_id()))
            except pywintypes.error:
                _LOG.debug("Windows declined foreground activation", exc_info=True)
            self._name_entry.focus_force()
        finally:
            if attached:
                try:
                    win32process.AttachThreadInput(current_thread, foreground_thread, False)
                except pywintypes.error:
                    _LOG.debug("Could not detach the foreground input queue", exc_info=True)
            self.attributes("-topmost", False)

    def destroy(self) -> None:
        """Cancel this dialog's Tk timers and release its CustomTkinter DPI entry."""
        # CustomTkinter 5.2 leaves window-level timers and the DPI cache key behind.
        for timer in self.tk.splitlist(self.tk.call("after", "info")):
            command, _ = self.tk.splitlist(self.tk.call("after", "info", timer))
            if self._tclCommands and command in self._tclCommands:
                self.after_cancel(timer)
        ScalingTracker.window_dpi_scaling_dict.pop(self, None)
        super().destroy()

    def _build(self, folder: Path) -> None:
        body = ctk.CTkFrame(self, fg_color="transparent")
        body.grid(padx=24, pady=(17, 14), sticky="nsew")
        body.grid_columnconfigure(0, weight=1)

        header = ctk.CTkFrame(body, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        self._label(header, "Сохранить снимок", size=24, bold=True).pack(side="left")
        self._label(header, "", color=_ACCENT, variable=self._count).pack(side="right")

        self._preview_panel = ctk.CTkFrame(
            body, width=_PANEL_WIDTH, height=_PANEL_HEIGHT, fg_color=_PANEL, border_width=1,
            border_color=_LINE, corner_radius=12,
        )
        self._preview_panel.grid(row=1, column=0, sticky="ew", pady=(0, 14))
        self._preview_label = ctk.CTkLabel(self._preview_panel, text="", width=0, height=0)
        width, height = self._screenshot.size
        self._label(self._preview_panel, f"{width} × {height} пикс.", color=_MUTED, size=12).place(
            x=13, rely=1.0, y=-4, anchor="sw"
        )

        self._label(body, "Имя файла", bold=True).grid(row=2, column=0, sticky="w")
        self._name_entry = self._entry(body, self._screenshot.suggested_filename)
        self._name_entry.grid(row=3, column=0, sticky="ew")
        self._label(body, "Папка сохранения", bold=True).grid(row=4, column=0, sticky="w", pady=(8, 0))
        location = ctk.CTkFrame(body, fg_color="transparent")
        location.grid(row=5, column=0, sticky="ew")
        location.grid_columnconfigure(0, weight=1)
        self._folder_entry = self._entry(location, str(folder))
        self._folder_entry.grid(row=0, column=0, sticky="ew", padx=(0, 8))
        self._button(location, "Обзор…", self._choose_folder, width=94).grid(row=0, column=1)

        self._label(body, "", color=_ERROR, size=12, variable=self._status).grid(
            row=6, column=0, sticky="w"
        )
        actions = ctk.CTkFrame(body, fg_color="transparent")
        actions.grid(row=7, column=0, sticky="ew")
        self._button(actions, "Сохранить PNG", self._save, width=148, primary=True).pack(side="right")
        self._button(actions, "Не сохранять", self._discard, width=129).pack(side="right", padx=(0, 8))
        self._label(actions, "Enter / Esc", size=12, color=_MUTED).pack(side="left")

    def _fit_preview(self, work_height: int) -> None:
        panel_height = self._preview_panel.winfo_reqheight()
        overflow = self.winfo_reqheight() - (work_height - 44)
        shrink = math.ceil(max(0, overflow) * _PANEL_HEIGHT / panel_height)
        height = max(50, _PANEL_HEIGHT - shrink)
        self._preview_panel.configure(height=height)

        width_px, height_px = self._screenshot.size
        scale = min(1.0, (_PANEL_WIDTH - 24) / width_px, (height - 36) / height_px)
        display_size = (max(1, round(width_px * scale)), max(1, round(height_px * scale)))
        pixels = self._screenshot.preview((display_size[0] * 2, display_size[1] * 2))
        preview = ctk.CTkImage(dark_image=pixels, light_image=pixels, size=display_size)
        self._preview_label.configure(image=preview)
        self._preview_label.place(relx=0.5, y=(height - 25) // 2, anchor="center")

    @staticmethod
    def _label(
        parent: tk.Misc,
        text: str,
        *,
        size: int = 14,
        color: str = _TEXT,
        bold: bool = False,
        variable: tk.StringVar | None = None,
    ) -> ctk.CTkLabel:
        weight = "bold" if bold else "normal"
        return ctk.CTkLabel(parent, text=text, textvariable=variable, text_color=color,
                            font=("Segoe UI", size, weight))

    @staticmethod
    def _entry(parent: tk.Misc, value: str) -> ctk.CTkEntry:
        entry = ctk.CTkEntry(parent, height=36, font=("Segoe UI", 14),
                             fg_color=_FIELD, text_color=_TEXT, border_color=_LINE,
                             border_width=1, corner_radius=8)
        entry.insert(0, value)
        entry.bind("<FocusIn>", lambda _: entry.configure(border_color=_ACCENT))
        entry.bind("<FocusOut>", lambda _: entry.configure(border_color=_LINE))
        entry.bind("<Control-KeyPress>", SaveDialog._edit_shortcut)
        return entry

    @staticmethod
    def _edit_shortcut(event: tk.Event) -> str | None:
        # Windows virtual-key codes remain stable when Tk reports a Cyrillic keysym.
        # Leave Ctrl+Alt (including AltGr) to the normal text-input bindings.
        # On Windows 0x0008 is Num Lock. Alt uses 0x20000 in Tk.
        if event.state & 0x20000:
            return None
        virtual_event = _EDIT_SHORTCUTS.get(event.keycode)
        if virtual_event is None:
            return None
        event.widget.event_generate(virtual_event)
        return "break"

    @staticmethod
    def _button(
        parent: tk.Misc,
        text: str,
        action: Callable[[], object],
        *,
        width: int,
        primary: bool = False,
    ) -> ctk.CTkButton:
        border = _ACCENT if primary else _LINE
        button = ctk.CTkButton(
            parent, text=text, command=action, width=width, height=38, corner_radius=8,
            fg_color=_ACCENT if primary else _PANEL, hover_color=_ACCENT_HOVER if primary else _LINE,
            text_color=_ACCENT_TEXT if primary else _TEXT, border_color=border, border_width=1,
            font=("Segoe UI", 14, "bold" if primary else "normal"),
        )
        tk.Frame.configure(button, takefocus=True)
        tk.Misc.bind(button, "<FocusIn>", lambda _: button.configure(border_color=_TEXT, border_width=2))
        tk.Misc.bind(button, "<FocusOut>", lambda _: button.configure(border_color=border, border_width=1))

        def activate(_: tk.Event) -> str:
            action()
            return "break"

        tk.Misc.bind(button, "<space>", activate)
        return button

    def set_pending_count(self, count: int) -> None:
        """Display how many additional screenshots are waiting."""
        label = f"В очереди — {count}" if count else ""
        if self._count.get() != label:
            self._count.set(label)

    def _folder_path(self) -> Path:
        return Path(os.path.expandvars(self._folder_entry.get().strip().strip('"'))).expanduser()

    def _choose_folder(self) -> None:
        try:
            initial = self._folder_path()
            if not self._folder_entry.get().strip() or not initial.is_dir():
                initial = Path.home()
            chosen = filedialog.askdirectory(
                parent=self, initialdir=initial, title="Папка сохранения", mustexist=True
            )
        except (OSError, RuntimeError, ValueError, tk.TclError):
            self._status.set("Не удалось открыть выбор папки.")
            return
        if chosen:
            self._folder_entry.delete(0, "end")
            self._folder_entry.insert(0, chosen)
            self._folder_entry.icursor("end")
            self._status.set("")

    def _save(self, _event: tk.Event | None = None) -> str:
        try:
            if not self._folder_entry.get().strip().strip('"').strip():
                raise NotADirectoryError
            folder = self._folder_path()
            if not folder.is_dir():
                raise NotADirectoryError(folder)
        except (OSError, RuntimeError, ValueError):
            self._status.set("Укажите существующую папку.")
            self._folder_entry.focus_set()
            return "break"

        try:
            output = self._save_png(folder)
        except ValueError:
            self._show_name_error("Укажите допустимое имя файла Windows.")
        except OSError:
            _LOG.warning("Could not save PNG", exc_info=True)
            self._status.set("Не удалось записать PNG. Проверьте диск и доступ к папке.")
        else:
            if output is not None:
                self.destroy()
                self._on_done(output)
        return "break"

    def _save_png(self, folder: Path) -> Path | None:
        filename = self._name_entry.get()
        try:
            return self._storage.save(self._screenshot, folder, filename)
        except FileExistsError as error:
            confirmed = messagebox.askyesno(
                title="Заменить файл?",
                message=f"Файл «{error}» уже существует.\n\nЗаменить его новым снимком?",
                parent=self,
                default=messagebox.NO,
                icon=messagebox.WARNING,
            )
            if confirmed:
                return self._storage.save(self._screenshot, folder, filename, overwrite=True)
            self._show_name_error("Замена отменена. Можно изменить имя.")
            return None

    def _show_name_error(self, message: str) -> None:
        self._status.set(message)
        self._name_entry.focus_set()
        self._name_entry.select_range(0, "end")

    def _discard(self, _event: tk.Event | None = None) -> str:
        self.destroy()
        self._on_done(None)
        return "break"


def _default_folder() -> Path:
    try:
        pictures = Path(shell.SHGetFolderPath(0, shellcon.CSIDL_MYPICTURES, None, 0))
        if pictures.is_dir():
            return pictures
    except (OSError, pywintypes.error):
        _LOG.debug("Could not locate the Pictures folder", exc_info=True)
    return Path.home()


class SnapFlowApp:
    """Connect the public SnapFlow API to the desktop window and tray."""

    def __init__(self, root: ctk.CTk) -> None:
        self._root = root
        self._settings_store = SettingsStore()
        self._settings = self._settings_store.load()
        self._monitor = ClipboardMonitor(self._settings.detection_mode)
        self._storage = PngStorage()
        self._tray = TrayIcon(self._monitor, root.after_idle, self._change_mode, root.quit)
        self._dialog: SaveDialog | None = None
        self._queue_timer: str | None = None

    def run(self) -> None:
        """Enter the GUI loop and release the tray and listener on exit."""
        self._monitor.start()
        try:
            self._tray.start()
            self._update_dialog()
            self._root.mainloop()
        finally:
            if self._queue_timer is not None:
                self._root.after_cancel(self._queue_timer)
            try:
                self._tray.stop()
            finally:
                try:
                    self._monitor.stop()
                except TimeoutError:
                    _LOG.warning("Clipboard owner took too long to respond during shutdown")

    def _update_dialog(self) -> None:
        try:
            if self._dialog is None:
                try:
                    screenshot = self._monitor.get_nowait()
                except Empty:
                    pass
                else:
                    folder = self._settings.last_folder or _default_folder()
                    self._dialog = SaveDialog(self._root, screenshot, folder, self._storage, self._on_done)
            if self._dialog is not None:
                self._dialog.set_pending_count(self._monitor.pending_count)
        finally:
            # Keep taking screenshots if a single dialog fails to open.
            self._queue_timer = self._root.after(120, self._update_dialog)

    def _on_done(self, output: Path | None) -> None:
        self._dialog = None
        if output is not None:
            self._persist(replace(self._settings, last_folder=output.parent))

    def _change_mode(self, mode: DetectionMode) -> None:
        self._monitor.detection_mode = mode
        self._persist(replace(self._settings, detection_mode=mode))

    def _persist(self, settings: Settings) -> None:
        if settings == self._settings:
            return
        self._settings = settings
        try:
            self._settings_store.save(settings)
        except OSError:
            _LOG.warning("Could not write SnapFlow settings", exc_info=True)


def run_gui() -> None:
    """Run the Windows desktop application."""
    instance = win32event.CreateMutex(None, False, _INSTANCE_MUTEX)
    try:
        if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
            return
        ctk.set_appearance_mode("dark")
        root = ctk.CTk()
        root.withdraw()
        try:
            SnapFlowApp(root).run()
        finally:
            root.destroy()
    finally:
        instance.Close()
