"""Event-driven Win32 clipboard monitoring with an independent FIFO of images."""

from __future__ import annotations

import ctypes
import logging
import math
import ntpath
import sys
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from queue import Queue
from threading import Event, Lock, Thread
from time import monotonic
from uuid import uuid4

from PIL import Image

from .screenshot import Screenshot
from .settings import DetectionMode

_LOG = logging.getLogger(__name__)
_WM_CLIPBOARDUPDATE = 0x031D
_WM_STOP = 0x8001
_SNIPPING_PROCESSES = {
    "snippingtool.exe",
    "screensketch.exe",
    "screenclippinghost.exe",
    "snipandsketch.exe",
}


def _is_snipping_owner(owner: str | None) -> bool:
    return owner is not None and owner.casefold() in _SNIPPING_PROCESSES


@dataclass(frozen=True)
class _Snapshot:
    data: bytes
    format_name: str
    owner: str | None = None
    sequence: int = 0
    fallback: tuple[tuple[int, str], ...] = ()


class ClipboardMonitor:
    """Collect new clipboard images on a background Windows message thread.

    Use start()/stop() or a with block to manage the listener. Each instance
    owns its own queue. Retrieving a screenshot removes it from that queue.
    """

    def __init__(
        self,
        detection_mode: DetectionMode = DetectionMode.ALL_IMAGES,
        *,
        duplicate_window: float = 1.5,
    ) -> None:
        """Set the mode and seconds for coalescing adjacent identical images.

        A zero duplicate_window retains every clipboard image publication.
        """
        if not math.isfinite(duplicate_window) or duplicate_window < 0:
            raise ValueError("duplicate_window must be finite and nonnegative")
        self._queue: Queue[Screenshot] = Queue()
        self._duplicate_window = duplicate_window
        self._last_fingerprint: bytes | None = None
        self._last_capture_time = 0.0
        self._lifecycle_lock = Lock()
        self._state_lock = Lock()
        self._mode = DetectionMode(detection_mode)
        self._paused = False
        self._generation = 0
        self._thread: Thread | None = None
        self._ready = Event()
        self._stopping = Event()
        self._start_error: BaseException | None = None
        self._source: _Win32Clipboard | None = None

    @property
    def running(self) -> bool:
        """Return whether the listener is active and accepting Windows messages."""
        return bool(self._thread and self._thread.is_alive() and not self._stopping.is_set())

    @property
    def paused(self) -> bool:
        """Return whether new images are currently ignored."""
        with self._state_lock:
            return self._paused

    @property
    def pending_count(self) -> int:
        """Return the current number of snapshots waiting in the queue."""
        return self._queue.qsize()

    @property
    def detection_mode(self) -> DetectionMode:
        """Return the filter used for new clipboard updates."""
        with self._state_lock:
            return self._mode

    @detection_mode.setter
    def detection_mode(self, mode: DetectionMode) -> None:
        mode = DetectionMode(mode)
        with self._state_lock:
            if mode != self._mode:
                self._mode = mode
                self._generation += 1

    def pause(self) -> None:
        """Temporarily ignore new images while keeping queued screenshots."""
        self._set_paused(True)

    def resume(self) -> None:
        """Resume accepting future clipboard updates."""
        self._set_paused(False)

    def _set_paused(self, paused: bool) -> None:
        with self._state_lock:
            if self._paused != paused:
                self._paused = paused
                self._generation += 1
                self._last_fingerprint = None

    def get(self, timeout: float | None = None) -> Screenshot:
        """Remove the oldest screenshot, raising queue.Empty on timeout."""
        return self._queue.get(timeout=timeout)

    def get_nowait(self) -> Screenshot:
        """Remove the oldest screenshot or raise queue.Empty immediately."""
        return self._queue.get_nowait()

    def start(self) -> None:
        """Register the listener on Windows. Raise OSError if startup fails."""
        if sys.platform != "win32":
            raise OSError("Clipboard monitoring requires Windows 10 or 11")
        with self._lifecycle_lock:
            if self._thread and self._thread.is_alive():
                if self._stopping.is_set():
                    raise RuntimeError("The clipboard listener is still stopping")
                return
            self._ready.clear()
            self._stopping.clear()
            self._start_error = None
            self._thread = Thread(target=self._run, name="SnapFlowClipboard", daemon=True)
            self._thread.start()
            if not self._ready.wait(timeout=5):
                self._request_stop()
                raise TimeoutError("The clipboard listener did not start in time")
            if self._start_error is not None:
                self._thread.join()
                raise OSError("Could not start the clipboard listener") from self._start_error

    def stop(self, timeout: float | None = 3.0) -> None:
        """Stop monitoring and keep the queue. Raise TimeoutError if still stopping."""
        with self._lifecycle_lock:
            if self._thread and self._thread.is_alive():
                self._request_stop()
                self._thread.join(timeout)
                if self._thread.is_alive():
                    raise TimeoutError("The clipboard listener did not stop in time")

    def __enter__(self) -> ClipboardMonitor:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    def _request_stop(self) -> None:
        self._stopping.set()
        if self._source is not None:
            self._source.wake_for_stop()

    def _run(self) -> None:
        try:
            source = self._source = _Win32Clipboard(self._stopping)
            source.listen(self._ready, self._when_updated)
        except Exception as exc:
            if self._ready.is_set():
                _LOG.exception("The clipboard listener stopped unexpectedly")
            else:
                self._start_error = exc
        finally:
            self._source = None
            self._ready.set()

    def _when_updated(self, source: _Win32Clipboard, window: int) -> None:
        with self._state_lock:
            if self._paused or self._stopping.is_set():
                return
            generation, mode = self._generation, self._mode
        snapshot = source.read(window, mode)
        while snapshot is not None:
            if self._receive(snapshot, generation) or not snapshot.fallback:
                return
            snapshot = source.read(window, mode, snapshot)

    def _receive(self, snapshot: _Snapshot, generation: int | None = None) -> bool:
        with self._state_lock:
            if self._paused or self._stopping.is_set():
                return True
            if generation is not None and generation != self._generation:
                return True
            generation = self._generation
            if not snapshot.data:
                self._last_fingerprint = None
                return True
            if self._mode == DetectionMode.SNIPPING_TOOL and not _is_snipping_owner(snapshot.owner):
                return True
        try:
            screenshot = Screenshot._decode(snapshot.data, snapshot.format_name)
        except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
            _LOG.debug("Could not decode clipboard %s", snapshot.format_name, exc_info=True)
            return False
        fingerprint = screenshot._fingerprint() if self._duplicate_window else None
        now = monotonic()
        with self._state_lock:
            if generation == self._generation and not self._stopping.is_set():
                if (
                    fingerprint is not None
                    and fingerprint == self._last_fingerprint
                    and now - self._last_capture_time < self._duplicate_window
                ):
                    return True
                self._queue.put_nowait(screenshot)
                self._last_fingerprint = fingerprint
                self._last_capture_time = now
        return True


class _Win32Clipboard:
    def __init__(self, stopping: Event) -> None:
        import pywintypes
        import win32api
        import win32clipboard
        import win32con
        import win32gui
        import win32process

        self.api, self.clipboard, self.con = win32api, win32clipboard, win32con
        self.gui, self.process, self.error = win32gui, win32process, pywintypes.error
        self.stopping = stopping
        self.hwnd = 0
        self._last_sequence: int | None = None
        self._formats = (
            (win32clipboard.RegisterClipboardFormat("PNG"), "PNG"),
            (win32con.CF_DIBV5, "DIB"),
            (win32con.CF_DIB, "DIB"),
        )

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        self._add_listener = user32.AddClipboardFormatListener
        self._remove_listener = user32.RemoveClipboardFormatListener
        for function in (self._add_listener, self._remove_listener):
            function.argtypes = (wintypes.HWND,)
            function.restype = wintypes.BOOL

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._query_image_name = kernel32.QueryFullProcessImageNameW
        self._query_image_name.argtypes = (
            wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)
        )
        self._query_image_name.restype = wintypes.BOOL

    def listen(self, ready: Event, on_update: Callable[[_Win32Clipboard, int], None]) -> None:
        def handle_message(hwnd: int, message: int, wparam: int, lparam: int) -> int:
            if message == _WM_CLIPBOARDUPDATE:
                try:
                    on_update(self, hwnd)
                except Exception:
                    _LOG.exception("Could not process a clipboard update")
                return 0
            if message in (_WM_STOP, self.con.WM_CLOSE):
                self.gui.PostQuitMessage(0)
                return 0
            return self.gui.DefWindowProc(hwnd, message, wparam, lparam)

        instance = self.api.GetModuleHandle(None)
        window_class = self.gui.WNDCLASS()
        window_class.hInstance = instance
        window_class.lpszClassName = f"SnapFlowClipboard-{uuid4()}"
        window_class.lpfnWndProc = handle_message
        atom = self.gui.RegisterClass(window_class)
        registered = False
        try:
            self.hwnd = self.gui.CreateWindow(
                atom, "", 0, 0, 0, 0, 0, self.con.HWND_MESSAGE, 0, instance, None
            )
            if not self._add_listener(self.hwnd):
                raise ctypes.WinError(ctypes.get_last_error())
            registered = True
            ready.set()
            if not self.stopping.is_set():
                self.gui.PumpMessages()
        finally:
            if self.hwnd:
                if registered:
                    self._remove_listener(self.hwnd)
                self.gui.DestroyWindow(self.hwnd)
                self.hwnd = 0
            self.gui.UnregisterClass(atom, instance)

    def wake_for_stop(self) -> None:
        if self.hwnd:
            try:
                self.gui.PostMessage(self.hwnd, _WM_STOP, 0, 0)
            except self.error:
                _LOG.debug("Clipboard window is already closing", exc_info=True)

    def read(
        self, hwnd: int, mode: DetectionMode, previous: _Snapshot | None = None
    ) -> _Snapshot | None:
        clipboard = self.clipboard
        for delay in (0, 0.01, 0.02, 0.04, 0.08):
            if self.stopping.wait(delay):
                return None
            try:
                clipboard.OpenClipboard(hwnd)
                break
            except self.error:
                continue
        else:
            _LOG.debug("Clipboard is busy")
            return None

        try:
            initial_sequence = clipboard.GetClipboardSequenceNumber()
            if previous is not None and (not initial_sequence or initial_sequence != previous.sequence):
                return None

            formats = self._formats if previous is None else previous.fallback
            available = tuple(
                (code, name) for code, name in formats
                if clipboard.IsClipboardFormatAvailable(code)
            )
            if not available:
                return _Snapshot(b"", "", sequence=initial_sequence)
            owner = None
            if available and mode == DetectionMode.SNIPPING_TOOL:
                owner = self._owner_name()
                if not _is_snipping_owner(owner):
                    return None
            for index, (code, name) in enumerate(available):
                try:
                    handle = clipboard.GetClipboardDataHandle(code)
                    # Requesting a delayed format can itself advance the sequence.
                    sequence = clipboard.GetClipboardSequenceNumber()
                    if previous is None and sequence and sequence == self._last_sequence:
                        return None
                    data = clipboard.GetGlobalMemory(handle)
                except (self.error, TypeError):
                    continue
                if data:
                    self._last_sequence = sequence
                    return _Snapshot(data, name, owner, sequence, available[index + 1:])
            return None
        finally:
            clipboard.CloseClipboard()

    def _owner_name(self) -> str | None:
        try:
            hwnd = self.clipboard.GetClipboardOwner()
            _, pid = self.process.GetWindowThreadProcessId(hwnd)
            handle = self.api.OpenProcess(self.con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        except self.error:
            return None
        try:
            path = ctypes.create_unicode_buffer(32768)
            length = wintypes.DWORD(len(path))
            if self._query_image_name(int(handle), 0, path, ctypes.byref(length)):
                return ntpath.basename(path.value)
            return None
        finally:
            handle.Close()
