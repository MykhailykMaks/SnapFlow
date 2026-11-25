import io
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from snapflow import DetectionMode, PngStorage, Screenshot, Settings, SettingsStore


class ScreenshotTests(unittest.TestCase):
    def test_snapshot_owns_pixels_and_preview_keeps_aspect_ratio(self):
        with Image.new("RGB", (100, 50), "red") as original:
            screenshot = Screenshot(original)
            original.paste("blue", (0, 0, 100, 50))

        with screenshot.preview((20, 20)) as preview:
            self.assertEqual(preview.size, (20, 10))
            self.assertEqual(preview.getpixel((0, 0)), (255, 0, 0))
        self.assertEqual(screenshot.size, (100, 50))

    def test_screenshot_preserves_palette_transparency_in_png(self):
        with Image.new("P", (2, 2)) as original:
            original.info["transparency"] = 0
            screenshot = Screenshot(original)

        buffer = io.BytesIO()
        screenshot.write_png(buffer)
        buffer.seek(0)
        with Image.open(buffer) as result:
            self.assertEqual(result.convert("RGBA").getpixel((0, 0))[3], 0)


class PngStorageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.storage = PngStorage()
        with Image.new("RGB", (4, 3), "red") as image:
            self.screenshot = Screenshot(image)

    def test_saves_png_and_adds_extension(self):
        output = self.storage.save(self.screenshot, self.folder, "Заказ 42")
        self.assertEqual(output.name, "Заказ 42.png")
        with Image.open(output) as image:
            self.assertEqual((image.format, image.size), ("PNG", (4, 3)))

    def test_existing_extension_is_preserved_and_file_is_never_overwritten(self):
        output = self.folder / "order.PNG"
        output.write_bytes(b"original")
        with self.assertRaises(FileExistsError):
            self.storage.save(self.screenshot, self.folder, "order.PNG")
        self.assertEqual(output.read_bytes(), b"original")

    def test_explicit_overwrite_replaces_existing_file_with_complete_png(self):
        output = self.folder / "order.png"
        output.write_bytes(b"old screenshot")
        result = self.storage.save(self.screenshot, self.folder, "order", overwrite=True)
        self.assertEqual(result, output)
        with Image.open(output) as image:
            self.assertEqual(image.getpixel((0, 0)), (255, 0, 0))
        self.assertEqual(list(self.folder.iterdir()), [output])

    def test_failed_overwrite_keeps_old_file_and_removes_temporary_file(self):
        output = self.folder / "order.png"
        output.write_bytes(b"old screenshot")

        def fail(_screenshot, stream):
            stream.write(b"partial")
            raise OSError("encoding failed")

        with patch.object(Screenshot, "write_png", fail), self.assertRaises(OSError):
            self.storage.save(self.screenshot, self.folder, "order", overwrite=True)
        self.assertEqual(output.read_bytes(), b"old screenshot")
        self.assertEqual(list(self.folder.iterdir()), [output])

    def test_filesystem_replacement_error_preserves_original(self):
        output = self.folder / "order.png"
        output.write_bytes(b"old screenshot")
        with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(PermissionError):
            self.storage.save(self.screenshot, self.folder, "order", overwrite=True)
        self.assertEqual(output.read_bytes(), b"old screenshot")
        self.assertEqual(list(self.folder.iterdir()), [output])

    def test_concurrent_saves_leave_one_complete_file(self):
        def save():
            try:
                return self.storage.save(self.screenshot, self.folder, "same")
            except FileExistsError:
                return None

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(lambda _: save(), range(2)))
        self.assertEqual(results.count(None), 1)
        self.assertEqual(list(self.folder.iterdir()), [self.folder / "same.png"])
        with Image.open(self.folder / "same.png") as image:
            image.load()

    def test_invalid_windows_names_are_rejected(self):
        for name in ("", "  ", "..", "NUL.txt", "COM¹", "a/b", "a\\b", "C:x", ".png", "x.", "a\x01b"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.storage.save(self.screenshot, self.folder, name)
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_encoding_error_leaves_no_partial_files(self):
        def fail(_screenshot, stream):
            stream.write(b"partial")
            raise OSError("encoding error")

        with patch.object(Screenshot, "write_png", fail), self.assertRaises(OSError):
            self.storage.save(self.screenshot, self.folder, "order")
        self.assertEqual(list(self.folder.iterdir()), [])


class SettingsStoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "Настройки" / "settings.json"
        self.store = SettingsStore(self.path)

    def test_round_trip_preserves_folder_and_mode(self):
        settings = Settings(self.path.parent, DetectionMode.SNIPPING_TOOL)
        self.store.save(settings)
        self.assertEqual(self.store.load(), settings)

    def test_missing_or_corrupt_settings_use_defaults(self):
        self.assertEqual(self.store.load(), Settings())
        self.path.parent.mkdir()
        for invalid in (b"not json", b"[]", b"\xff"):
            self.path.write_bytes(invalid)
            self.assertEqual(self.store.load(), Settings())

    def test_unknown_detection_mode_does_not_lose_last_folder(self):
        self.path.parent.mkdir()
        self.path.write_text('{"last_folder": "somewhere", "detection_mode": "future"}', encoding="utf-8")
        self.assertEqual(self.store.load(), Settings(Path("somewhere")))
