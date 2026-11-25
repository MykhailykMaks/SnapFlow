"""Persist the last save folder and the clipboard detection mode."""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from tempfile import NamedTemporaryFile

_LOG = logging.getLogger(__name__)


class DetectionMode(str, Enum):
    """Select all supported clipboard images or filter by clipboard owner."""

    ALL_IMAGES = "all_images"
    SNIPPING_TOOL = "snipping_tool"


@dataclass(frozen=True)
class Settings:
    """Preferences shared by the headless API and the desktop application."""

    last_folder: Path | None = None
    detection_mode: DetectionMode = DetectionMode.ALL_IMAGES


class SettingsStore:
    """Load and atomically replace a local JSON settings file."""

    def __init__(self, path: str | Path | None = None) -> None:
        local_data = os.environ.get("LOCALAPPDATA")
        default_root = Path(local_data) if local_data else Path.home() / ".config"
        self.path = Path(path) if path is not None else default_root / "SnapFlow" / "settings.json"

    def load(self) -> Settings:
        """Read preferences, using defaults for missing or unreadable values."""
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return Settings()
        except (OSError, ValueError):
            _LOG.debug("Could not read settings at %s", self.path, exc_info=True)
            return Settings()

        if not isinstance(data, dict):
            return Settings()
        folder = data.get("last_folder")
        try:
            mode = DetectionMode(data.get("detection_mode"))
        except ValueError:
            mode = DetectionMode.ALL_IMAGES
        return Settings(Path(folder) if isinstance(folder, str) and folder else None, mode)

    def save(self, settings: Settings) -> None:
        """Persist settings, raising OSError if the update cannot be written."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "last_folder": str(settings.last_folder) if settings.last_folder else None,
            "detection_mode": settings.detection_mode.value,
        }
        with NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.path.parent, prefix=".settings-", delete=False
        ) as stream:
            temporary = Path(stream.name)
            try:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.close()
                temporary.replace(self.path)
            finally:
                stream.close()
                temporary.unlink(missing_ok=True)
