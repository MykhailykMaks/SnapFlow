import io
import sys
import unittest
from queue import Empty
from threading import Event
from unittest import mock

from PIL import Image

from snapflow import ClipboardMonitor, DetectionMode
from snapflow.clipboard import _Snapshot, _Win32Clipboard


def encoded_image(color: str, format_name: str = "PNG") -> bytes:
    with Image.new("RGB", (8, 4), color) as image, io.BytesIO() as buffer:
        image.save(buffer, format=format_name)
        return buffer.getvalue()


class ClipboardTests(unittest.TestCase):
    def setUp(self):
        self.monitor = ClipboardMonitor()

    def test_multiple_updates_remain_in_fifo_after_clipboard_changes_to_text(self):
        self.monitor._receive(_Snapshot(encoded_image("red"), "PNG"))
        self.monitor._receive(_Snapshot(encoded_image("blue"), "DIB"))
        self.monitor._receive(_Snapshot(encoded_image("blue", "DIB"), "DIB"))
        with self.monitor.get_nowait().preview((8, 4)) as first:
            self.assertEqual(first.getpixel((0, 0)), (255, 0, 0))
        with self.monitor.get_nowait().preview((8, 4)) as second:
            self.assertEqual(second.getpixel((0, 0)), (0, 0, 255))
        with self.assertRaises(Empty):
            self.monitor.get_nowait()

    def test_pause_keeps_existing_queue_and_skips_new_images(self):
        shot = _Snapshot(encoded_image("red"), "PNG")
        self.monitor._receive(shot)
        self.monitor.pause()
        self.monitor._receive(shot)
        self.monitor.resume()
        self.monitor.get_nowait()
        with self.assertRaises(Empty):
            self.monitor.get_nowait()
        self.monitor._receive(shot)
        self.assertEqual(self.monitor.get_nowait().size, (8, 4))

    def test_filter_accepts_only_recognized_owner(self):
        self.monitor.detection_mode = DetectionMode.SNIPPING_TOOL
        image = encoded_image("red")
        for owner in (None, "browser.exe", "NotSnippingTool.exe"):
            self.monitor._receive(_Snapshot(image, "PNG", owner=owner))
        with self.assertRaises(Empty):
            self.monitor.get_nowait()
        self.monitor._receive(_Snapshot(image, "PNG", owner="SnippingTool.EXE"))
        self.assertEqual(self.monitor.get_nowait().size, (8, 4))

    def test_corrupt_preferred_format_falls_back_to_dib(self):
        png = _Snapshot(b"not png", "PNG", sequence=17, fallback=((8, "DIB"),))
        dib = _Snapshot(encoded_image("green", "DIB"), "DIB")
        source = mock.Mock()
        source.read.side_effect = [png, dib]
        self.monitor._when_updated(source, 0)
        source.read.assert_has_calls([
            mock.call(0, DetectionMode.ALL_IMAGES),
            mock.call(0, DetectionMode.ALL_IMAGES, png),
        ])
        self.assertEqual(self.monitor.get_nowait().size, (8, 4))

    def test_same_pixels_republished_in_another_format_are_captured_once(self):
        with mock.patch("snapflow.clipboard.monotonic", side_effect=[10.0, 10.3]):
            self.monitor._receive(_Snapshot(encoded_image("red", "PNG"), "PNG", sequence=1))
            self.monitor.get_nowait()  # The first screenshot can already be open in the GUI.
            self.monitor._receive(_Snapshot(encoded_image("red", "DIB"), "DIB", sequence=2))
        self.assertEqual(self.monitor.pending_count, 0)

    def test_identical_capture_is_allowed_after_window_or_intervening_text(self):
        image = _Snapshot(encoded_image("red"), "PNG")
        with mock.patch("snapflow.clipboard.monotonic", side_effect=[10.0, 12.0, 12.1]):
            self.monitor._receive(image)
            self.monitor._receive(image)
            self.monitor._receive(_Snapshot(b"", ""))
            self.monitor._receive(image)
        self.assertEqual(self.monitor.pending_count, 3)

    def test_different_rapid_screenshots_are_kept(self):
        with mock.patch("snapflow.clipboard.monotonic", side_effect=[10.0, 10.01]):
            self.monitor._receive(_Snapshot(encoded_image("red"), "PNG"))
            self.monitor._receive(_Snapshot(encoded_image("blue"), "PNG"))
        self.assertEqual(self.monitor.pending_count, 2)

    def test_duplicate_filter_can_be_disabled(self):
        monitor = ClipboardMonitor(duplicate_window=0)
        image = _Snapshot(encoded_image("red"), "PNG")
        monitor._receive(image)
        monitor._receive(image)
        self.assertEqual(monitor.pending_count, 2)

    def test_opaque_rgba_and_rgb_publications_are_equal(self):
        with Image.new("RGBA", (8, 4), "red") as image, io.BytesIO() as buffer:
            image.save(buffer, format="PNG")
            rgba = buffer.getvalue()
        self.monitor._receive(_Snapshot(rgba, "PNG"))
        self.monitor._receive(_Snapshot(encoded_image("red", "DIB"), "DIB"))
        self.assertEqual(self.monitor.pending_count, 1)


@unittest.skipUnless(sys.platform == "win32", "requires Win32")
class WindowsListenerTests(unittest.TestCase):
    def test_native_listener_starts_stops_and_restarts(self):
        monitor = ClipboardMonitor()
        for _ in range(2):
            with monitor:
                self.assertTrue(monitor.running)
            self.assertFalse(monitor.running)

    def test_snapshot_formats_read_while_open_and_duplicates_are_skipped(self):
        source = _Win32Clipboard(Event())
        clipboard = source.clipboard
        pixels = encoded_image("red", "DIB")
        with (
            mock.patch.object(clipboard, "OpenClipboard") as opened,
            mock.patch.object(clipboard, "CloseClipboard") as closed,
            mock.patch.object(clipboard, "GetClipboardSequenceNumber", return_value=7),
            mock.patch.object(clipboard, "IsClipboardFormatAvailable", side_effect=lambda f: f in (8, 17)),
            mock.patch.object(clipboard, "GetClipboardDataHandle", return_value=33) as get_handle,
            mock.patch.object(clipboard, "GetGlobalMemory", return_value=pixels) as get_data,
        ):
            snapshot = source.read(0, DetectionMode.ALL_IMAGES)
            self.assertIsNone(source.read(0, DetectionMode.ALL_IMAGES))
        self.assertEqual((snapshot.data, snapshot.format_name), (pixels, "DIB"))
        self.assertEqual(get_handle.call_args_list, [mock.call(17), mock.call(17)])
        self.assertEqual((opened.call_count, closed.call_count, get_data.call_count), (2, 2, 1))

    def test_delayed_image_is_requested_even_when_initial_sequence_matches(self):
        source = _Win32Clipboard(Event())
        clipboard = source.clipboard
        source._last_sequence = 7
        pixels = encoded_image("red", "DIB")
        with (
            mock.patch.object(clipboard, "OpenClipboard"),
            mock.patch.object(clipboard, "CloseClipboard"),
            mock.patch.object(clipboard, "GetClipboardSequenceNumber", side_effect=[7, 8]),
            mock.patch.object(clipboard, "IsClipboardFormatAvailable", side_effect=lambda f: f == 8),
            mock.patch.object(clipboard, "GetClipboardDataHandle", return_value=33),
            mock.patch.object(clipboard, "GetGlobalMemory", return_value=pixels),
        ):
            self.assertEqual(source.read(0, DetectionMode.ALL_IMAGES).sequence, 8)

    def test_fallback_does_not_read_a_new_clipboard_version(self):
        source = _Win32Clipboard(Event())
        clipboard = source.clipboard
        old = _Snapshot(b"bad png", "PNG", sequence=17, fallback=((8, "DIB"),))
        with (
            mock.patch.object(clipboard, "OpenClipboard"),
            mock.patch.object(clipboard, "CloseClipboard"),
            mock.patch.object(clipboard, "GetClipboardSequenceNumber", return_value=18),
            mock.patch.object(clipboard, "GetClipboardDataHandle") as get_handle,
        ):
            self.assertIsNone(source.read(0, DetectionMode.ALL_IMAGES, old))
        get_handle.assert_not_called()
