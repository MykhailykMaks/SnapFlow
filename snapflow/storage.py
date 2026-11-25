"""Write complete PNGs with explicit control over replacing existing files."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .screenshot import Screenshot

_RESERVED_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{prefix}{digit}" for prefix in ("COM", "LPT") for digit in "123456789¹²³"
}


class PngStorage:
    """Save snapshots under valid Windows filenames in an existing folder."""

    def save(
        self,
        screenshot: Screenshot,
        folder: str | Path,
        filename: str,
        *,
        overwrite: bool = False,
    ) -> Path:
        """Save a complete PNG and return its path.

        Raise ValueError for invalid names and FileExistsError for a collision
        unless overwrite=True. Replacement commits only after encoding finishes.
        Filesystem and encoding errors are reported to the caller.
        """
        candidate = filename.strip()
        has_extension = candidate.lower().endswith(".png")
        stem = candidate[:-4] if has_extension else candidate
        if (
            not stem
            or stem.endswith((".", " "))
            or stem.split(".", 1)[0].rstrip().upper() in _RESERVED_NAMES
            or any(char in '<>:"/\\|?*' or ord(char) < 32 for char in filename)
        ):
            raise ValueError("Invalid Windows filename")
        if not has_extension:
            candidate += ".png"

        directory = Path(folder).expanduser().absolute()
        target = directory / candidate
        if not overwrite and (target.exists() or target.is_symlink()):
            raise FileExistsError(target)

        with NamedTemporaryFile(dir=directory, prefix=".snapflow-", suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            try:
                screenshot.write_png(stream)
                stream.close()
                if overwrite:
                    temporary.replace(target)
                elif os.name == "nt":
                    # Windows rename fails atomically when the destination exists.
                    temporary.rename(target)
                else:
                    os.link(temporary, target)
            finally:
                stream.close()
                temporary.unlink(missing_ok=True)
        return target
