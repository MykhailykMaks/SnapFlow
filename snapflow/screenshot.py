"""Independent in-memory screenshots and previews."""

from __future__ import annotations

from datetime import datetime
from hashlib import blake2b
from io import BytesIO
from typing import BinaryIO

from PIL import Image


class Screenshot:
    """Own a copy of an image's pixels after the source is changed or closed."""

    def __init__(self, image: Image.Image) -> None:
        if image.width <= 0 or image.height <= 0:
            raise ValueError("A screenshot must have positive dimensions")
        self._created_at = datetime.now().astimezone()
        if image.mode in ("RGB", "RGBA") and "transparency" not in image.info:
            self._image = image.copy()
        else:
            has_alpha = image.mode in ("LA", "La", "PA", "RGBa") or "transparency" in image.info
            if image.mode == "La":
                with image.convert("LA") as straight_alpha:
                    self._image = straight_alpha.convert("RGBA")
            else:
                self._image = image.convert("RGBA" if has_alpha else "RGB")

    @classmethod
    def _decode(cls, data: bytes, format_name: str) -> Screenshot:
        with BytesIO(data) as stream, Image.open(stream, formats=[format_name]) as image:
            return cls(image)

    @property
    def created_at(self) -> datetime:
        """Return the local time at which the snapshot was created."""
        return self._created_at

    @property
    def size(self) -> tuple[int, int]:
        """Return the original image size in pixels."""
        return self._image.size

    @property
    def suggested_filename(self) -> str:
        """Return a timestamp-based filename without the PNG extension."""
        return self._created_at.strftime("Screenshot_%Y-%m-%d_%H-%M-%S_%f")[:-3]

    def preview(self, bounds: tuple[int, int]) -> Image.Image:
        """Return an independent preview within positive bounds, without upscaling."""
        max_width, max_height = bounds
        if max_width <= 0 or max_height <= 0:
            raise ValueError("Preview bounds must be positive")
        width, height = self.size
        scale = min(1.0, max_width / width, max_height / height)
        target = (max(1, round(width * scale)), max(1, round(height * scale)))
        return self._image.resize(target, Image.Resampling.LANCZOS, reducing_gap=2.0)

    def write_png(self, stream: BinaryIO) -> None:
        """Encode the full-size image as PNG into an open binary stream."""
        self._image.save(stream, format="PNG", compress_level=3)

    def _fingerprint(self) -> bytes:
        """Hash canonical pixels in strips to bound temporary memory usage."""
        digest = blake2b(digest_size=16)
        digest.update(str(self.size).encode("ascii"))
        for top in range(0, self._image.height, 128):
            box = (0, top, self._image.width, min(top + 128, self._image.height))
            with self._image.crop(box) as strip, strip.convert("RGBA") as canonical:
                digest.update(canonical.tobytes())
        return digest.digest()
