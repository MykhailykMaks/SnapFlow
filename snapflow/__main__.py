"""Entry point for the optional Windows desktop application."""

from __future__ import annotations

import ctypes
import logging
import sys


def main() -> int:
    """Launch SnapFlow and report startup errors even without a console."""
    if sys.platform != "win32":
        print("Графическое приложение SnapFlow требует Windows 10 или 11.", file=sys.stderr)
        return 1
    logging.basicConfig(level=logging.WARNING)
    try:
        from .gui import run_gui

        run_gui()
    except ImportError:
        message = "Установите зависимости SnapFlow через install.bat. Python должен включать Tcl/Tk."
    except Exception as error:
        logging.exception("SnapFlow could not start or continue")
        message = f"Не удалось запустить SnapFlow.\n\n{error}"
    else:
        return 0

    if sys.stderr is not None:
        print(message, file=sys.stderr)
    else:
        ctypes.windll.user32.MessageBoxW(None, message, "SnapFlow", 0x10)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
