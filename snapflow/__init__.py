"""Public API for capturing clipboard images and saving them as PNG."""

from .clipboard import ClipboardMonitor
from .screenshot import Screenshot
from .settings import DetectionMode, Settings, SettingsStore
from .storage import PngStorage

__all__ = [
    "ClipboardMonitor",
    "DetectionMode",
    "PngStorage",
    "Screenshot",
    "Settings",
    "SettingsStore",
]
