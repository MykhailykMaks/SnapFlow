<div align="center">

# SnapFlow

**Capture a screenshot. Give it a name. Save it as PNG.**

A Python library and desktop app for Windows 10 and 11

**English** · [Українська](README.uk.md)

[Get started](#get-started) · [Architecture](#architecture) · [Python API](#python-api) · [Project materials](#project-materials)

[GitHub Releases](https://github.com/MykhailykMaks/SnapFlow/releases) · [Source code ZIP](https://github.com/MykhailykMaks/SnapFlow/archive/refs/heads/main.zip)

</div>

When a university assignment called for a Python library, I picked a problem I kept running into at work. Copying text to name a screenshot replaced the image on my clipboard. That library grew into SnapFlow, the Windows app I now use every day.

![SnapFlow save window with a sample document](docs/assets/save-window.png)

SnapFlow helps you name and organize screenshots as you take them. Press **Win + Shift + S** and a save window opens with a preview. You can switch apps, copy an order number or ticket ID and paste it as the filename. SnapFlow keeps its own copy of the image while you use the clipboard.

## Features

- Preview, filename and folder selection in a compact dark window.
- Normal **Ctrl+C / Ctrl+V**, **Enter** to save and **Esc** to dismiss.
- Automatic `.png` extension and a remembered save folder.
- Confirmation before replacing an existing PNG.
- A queue for successive screenshots, with one active save window.
- Tray controls for pause, detection mode and exit.
- Event-driven Windows clipboard monitoring.
- A standalone library API without launching the GUI.

Only one app instance runs per Windows session. A new save window opens on the foreground app's monitor and is brought to the front. It remains nonmodal, so you can switch to other apps. Image processing runs locally without servers or a runtime network connection.

## Get started

### Portable app

1. Find `SnapFlow-Windows-x64.zip` under **Assets** on the [GitHub Releases page](https://github.com/MykhailykMaks/SnapFlow/releases) and extract the entire `SnapFlow` folder.
2. Run `SnapFlow.exe` from that folder. The bundle includes Python and the app's dependencies.
3. Look for SnapFlow in the Windows notification area, including the hidden icons menu, then take a screenshot.

### Run from source

Extract the [source archive](https://github.com/MykhailykMaks/SnapFlow/archive/refs/heads/main.zip) or clone this repository. Install **Python 3.10+** with **Tcl/Tk**, then run `install.bat` followed by `run.bat` from the project folder. The installer creates a local `.venv`.

Alternatively, install from the project folder with pip.

```powershell
# Library only
python -m pip install .

# Library and desktop app
python -m pip install ".[gui]"
python -m snapflow
```

To install the library directly from this repository, with Git installed, use the command below. This installs the library without the optional GUI. The repository ZIP is the complete source download. SnapFlow is not currently published to PyPI.

```powershell
python -m pip install "git+https://github.com/MykhailykMaks/SnapFlow.git"
```

The current desktop UI uses Russian labels. The README is available in English and Ukrainian. The report and defense slides are in Ukrainian.

For offline installation, prepare wheels for your Python version and architecture, including Pillow, pywin32, CustomTkinter, its dependencies and setuptools. Then run `.\install.bat --no-index --find-links "C:\wheels"`.

## Daily use

1. Take a screenshot with **Win + Shift + S** and wait for the save window.
2. Enter a filename and folder, or choose a folder with **Обзор…**. You can switch to another app, copy text and paste it into the filename.
3. Press **Enter** or **Сохранить PNG**. If the file exists, confirm replacement or return to editing the name. The last successfully used folder is remembered.
4. Press **Esc**, **Не сохранять** or close the window to discard SnapFlow's copy. The system clipboard is left intact. The next queued screenshot opens automatically.

The tray menu lets you pause or resume detection, change the detection mode and exit. Pausing preserves already captured images. Exiting discards unsaved images held in memory. Settings are stored locally at `%LOCALAPPDATA%\SnapFlow\settings.json`.

### Detection and limitations

The default **all clipboard images** mode accepts PNG, CF_DIBV5 and CF_DIB. Copying an image from a browser or editor can also open the save window.

The optional **Snipping Tool source** filter checks the clipboard owner's process name. This is approximate and can miss images published by another process or when the process name is unavailable. Switch back to all images if screenshots are missed.

Clipboard reads are triggered by Windows notifications. If the clipboard is replaced before the listener reads an image, only the new content may be available. Every image already captured is kept independently in the queue.

Repeated publications of identical pixels within **1.5 seconds** are merged, including PNG and DIB versions of the same image. Different screenshots are accepted immediately. Two separate identical screenshots taken within that interval are also merged. Set `ClipboardMonitor(duplicate_window=0)` to disable this behavior in the API. Copying text between images resets duplicate comparison.

The project targets Windows 10 and 11. Practical verification has been performed on **Windows 10 with Python 3.13**. Windows 11 still needs separate verification.

## Architecture

```mermaid
flowchart LR
    A["Windows clipboard"] -->|"Win32 notification"| B["ClipboardMonitor"]
    B -->|"Screenshot"| C["FIFO queue in RAM"]
    C --> D["SaveDialog"]
    C --> E["Python caller"]
    D --> F["PngStorage"]
    E --> F
    F --> G["PNG file"]
```

The background listener subscribes to `WM_CLIPBOARDUPDATE` through a hidden Win32 window. It retries briefly if the clipboard is busy and tries another image format if decoding fails. Pillow decodes the image into an independent `Screenshot`, which enters a thread-safe queue. On the Tk thread, `SnapFlowApp` checks that queue every 120 ms and opens one modeless `SaveDialog` at a time. Library users can start their own `ClipboardMonitor` and read from its queue.

`PngStorage` validates Windows filenames and encodes images into a temporary file in the destination folder before publishing the PNG. `SettingsStore` remembers the last folder and detection mode. `TrayIcon` handles pause, mode selection and exit.

| Module | Responsibility |
| --- | --- |
| [`clipboard.py`](snapflow/clipboard.py) | Win32 notifications via pywin32, format fallback, duplicate filtering and FIFO queue |
| [`screenshot.py`](snapflow/screenshot.py) | Independent pixel copy, previews and PNG encoding with Pillow |
| [`storage.py`](snapflow/storage.py) | Filename validation and protected file writing |
| [`settings.py`](snapflow/settings.py) | Local settings loading and saving |
| [`gui.py`](snapflow/gui.py) | Application lifecycle and modeless CustomTkinter save dialog |
| [`tray.py`](snapflow/tray.py) | Windows notification area icon and menu |

Start with [`__init__.py`](snapflow/__init__.py) for the public library exports or [`__main__.py`](snapflow/__main__.py) for desktop startup.

### Graphify code graph

[**Open the interactive graph**](https://mykhailykmaks.github.io/SnapFlow/) to search for a class or click a node and inspect its connections.

Graphify mapped 183 nodes and 339 relationships from the eight Python modules. Select the image to open the full-size SVG.

[![Graphify graph of SnapFlow showing the main classes and their connections](docs/assets/graphify.svg)](docs/assets/graphify.svg)

## Python API

Importing the library does not launch the GUI or tray. The destination folder must exist in this example.

```python
from pathlib import Path
from queue import Empty
from snapflow import ClipboardMonitor, DetectionMode, PngStorage

folder = Path.home() / "Pictures"
storage = PngStorage()

with ClipboardMonitor(DetectionMode.ALL_IMAGES) as monitor:
    try:
        screenshot = monitor.get(timeout=30)
    except Empty:
        print("No image received")
    else:
        path = storage.save(screenshot, folder, screenshot.suggested_filename)
        print(f"Saved {path}")
```

`get_nowait()` retrieves the oldest queued image or raises `queue.Empty`. Use `pause()` and `resume()` to control new captures. Change `detection_mode` while monitoring to switch filters.

`PngStorage.save()` returns the saved path and raises `FileExistsError` on a filename conflict by default. Pass `overwrite=True` for explicit replacement. Encoding completes in a temporary file before replacement, so encoding or replacement failure preserves the old file.

You can also supply an image from another source. `Screenshot` copies its pixels on construction.

```python
from pathlib import Path
from PIL import Image
from snapflow import PngStorage, Screenshot

with Image.open("input.jpg") as image:
    screenshot = Screenshot(image)

with screenshot.preview((400, 240)) as preview:
    print(preview.size)

PngStorage().save(screenshot, Path.cwd(), "output.png")
```

### Public API reference

| Object | Main operations |
| --- | --- |
| `ClipboardMonitor(detection_mode=DetectionMode.ALL_IMAGES, *, duplicate_window=1.5)` | `start()` / `stop(timeout=3.0)` or a `with` block |
| `ClipboardMonitor` | `get(timeout=None)`, `get_nowait()`, `pause()`, `resume()` |
| `ClipboardMonitor` | Read `running`, `paused` and `pending_count`. Read or set `detection_mode`. |
| `Screenshot(image)` | Read `size`, `created_at` and `suggested_filename`. Create `preview(bounds)` or call `write_png(stream)`. |
| `PngStorage` | `save(screenshot, folder, filename, *, overwrite=False)` returns a `Path`. |
| `SettingsStore(path=None)` | `load()` returns `Settings`. `save(settings)` persists it. |
| `Settings` | `last_folder` and `detection_mode` preferences |
| `DetectionMode` | `ALL_IMAGES` and `SNIPPING_TOOL` |

Handle `queue.Empty` when waiting for an image times out, `ValueError` for invalid names or arguments, `FileExistsError` for a filename conflict, and filesystem `OSError` failures. Listener startup can raise `OSError` or `TimeoutError`. `stop()` can raise `TimeoutError` if a clipboard owner delays shutdown.

### Local data

The app contains no accounts, API keys, telemetry or upload code. Captured images stay in RAM until processed, and PNGs are written to the folder you choose. There is no persistent screenshot history. The queue has no fixed size limit, so many unprocessed screenshots increase memory use.

Local settings contain your chosen folder path. Keep that file and personal screenshots out of source control. The repository includes neutral demonstration images. `.gitignore` excludes environments, local build folders, `.env` files and logs.

## Project materials

- [Ukrainian Word report with screenshots and code](docs/SnapFlow-report.docx)
- [Ukrainian defense presentation](presentation/SnapFlow-defense.pptx)
- [Save window with queued screenshots](docs/assets/screenshot-queue.png)

## Tests

After installation, run the test suite from the project folder.

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
```

The 39 tests cover independent image storage, queue handling, pause, filtering, PNG writing, filename conflicts, concurrent saves and settings. Win32 tests exercise the listener lifecycle. GUI tests require the GUI extra and an interactive Windows desktop session.
