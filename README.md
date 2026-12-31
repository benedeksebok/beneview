# BeneView

**Image viewer and manager for macOS**, written in Python on top of PySide6 (Qt), Pillow and rawpy (LibRaw).

A fast folder browser with thumbnails, a preview, a full-screen viewer, a slideshow, image comparison and a simple built-in image editor – all in a single source file (`beneview.py`).

[Download for macOS (.dmg)](https://github.com/benedeksebok/beneview/releases/)

<p align="center">
  <img src="screenshots/BeneView%20screenshot.png" alt="BeneView main window" width="100%"><br>
  <img src="screenshots/BeneView%20image%20editor%20screenshot.png" alt="BeneView image editor" width="100%">
</p>

![Python](https://img.shields.io/badge/python-3.10%2B-blue)
![PySide6](https://img.shields.io/badge/GUI-PySide6-41cd52)
![Platform](https://img.shields.io/badge/platform-macOS-lightgrey)

---

## Table of Contents

- [Features](#features)
- [Requirements](#requirements)
- [Installation](#installation)
- [Building the macOS App and DMG](#building-the-macos-app-and-dmg)
- [Running](#running)
- [Usage](#usage)
- [Keyboard Shortcuts](#keyboard-shortcuts)
- [Settings](#settings)
- [How It Works](#how-it-works)
- [Project Structure](#project-structure)
- [App Icon](#app-icon)
- [Known Limitations](#known-limitations)
- [Contributing](#contributing)
- [License](#license)

---

## Features

**Browsing**
- Three-panel main window: folder tree, thumbnail grid and preview, with resizable splitters.
- At the root of the folder tree, the mounted external, USB and network drives appear next to the boot volume (Macintosh HD), each with a drive icon; the list updates automatically when drives are mounted or unmounted.
- The active folder's icon is highlighted in ochre in the folder tree.
- Opens camera RAW files (DNG, CR2, CR3, NEF, ARW, RAF, ORF, RW2 and more) next to the common image formats.
- Adjustable thumbnail size (80–300 px); images load in small batches, so the interface stays responsive.
- Subfolders are listed at the start of the thumbnail grid and open with a double-click or Enter.
- Automatic refresh when the folder's contents change from outside.
- Panel sizes and the window's position and size are kept across restarts.

**Viewing**
- Full-screen viewer with a navigation panel (toggled with `W`).
- Mouse-wheel zoom around the cursor, drag to pan, double-click to switch between fit and 100%.
- Rotation in 90° steps.
- Image info on the viewer's navigation panel: file name, resolution, file size, EXIF data (camera, aperture, shutter speed, ISO), position.
- The preview can fill the whole window, with a navigation bar.

**Slideshow**
- Adjustable interval (1–60 s), looping and random order.

**Compare**
- Two images side by side, with optionally linked zooming and panning.

**Image Editor**
- Rotate, flip horizontally/vertically, crop to an area selected with the mouse.
- Brightness, contrast and saturation sliders.
- Undo (up to 8 steps) and reset.
- Save As, or overwrite the original (with confirmation). RAW originals are never overwritten: saving a RAW file always asks for a new name, suggesting a `.jpg` copy.

**File Management**
- Copy, cut and paste (files and folders); for a single image, the image data is also put on the clipboard.
- Rename: a single image, several images with a common name and sequence number, or a folder.
- Create new folders.
- Delete to the Trash (via Finder on macOS when needed).

**Integration**
- Single-instance behavior: a request launched from the command line or from Finder ("Open With") opens in the already running window.
- A separate new instance can be started with the `--new` switch or the *New Window* command.
- Dark theme.
- **About BeneView** in the Help menu (and in the macOS application menu) shows the app name, version and author.

## Requirements

| Component | Version |
|---|---|
| Python | 3.10 or later |
| [PySide6](https://pypi.org/project/PySide6/) | the version pinned in `requirements.txt` |
| [Pillow](https://pypi.org/project/Pillow/) | the version pinned in `requirements.txt` |
| [rawpy](https://pypi.org/project/rawpy/) | the version pinned in `requirements.txt` (optional: full-resolution RAW decoding; it also installs NumPy) |
| Operating system | macOS; the packaging script uses macOS tools |

The built app (`.app` / `.dmg`) contains Python and every dependency, so users do not need to install anything. It needs **macOS 14.4 or later** (required by Qt 6.12), and it runs only on the processor architecture it was built on: a build made on Apple Silicon does not run on Intel Macs.

## Installation

```bash
git clone <GitHub repository URL> BeneView
cd BeneView

python3 -m venv .venv
source .venv/bin/activate

python -m pip install -r requirements.txt
```

The runtime dependencies are listed in `requirements.txt`. Pinning exact versions makes the environment reproducible.

## Building the macOS App and DMG

Running from source does not need PyInstaller. The additional build dependency needed to produce the macOS `.app` and `.dmg` is listed in `requirements-build.txt`.

Prerequisites:

- macOS with the command-line developer tools (`sips`, `iconutil`, `codesign`, `hdiutil` and `security`).
- A local Python environment named `.venv`, used during the build.
- A code signing identity available in the Keychain. By default the script looks for an identity named `BeneView Local Signing`.

Build steps:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements-build.txt
./build_macos.sh
```

To use a different signing identity available in the Keychain:

```bash
CODESIGN_IDENTITY="Exact name of the certificate" ./build_macos.sh
```

The script generates the macOS `.icns` icon from the iconset, builds the app with PyInstaller, sets the `Info.plist` fields Finder needs, signs and verifies the app, and then creates the disk image. The disk image window has a background picture with the app, an arrow and a shortcut to the Applications folder, so it is installed by dragging ([packaging/make_dmg.sh](packaging/make_dmg.sh)); Finder arranges it during the build, so the first time macOS asks whether the terminal may control Finder: allow it. The DMG, built for the current machine's architecture, is written to `dist/beneview_app.dmg`; the app build output is `build/macos/dist/BeneView.app`.

This process uses local code signing only; it does not perform Apple Developer ID signing or notarization. Before public distribution, proper Apple signing and notarization must be set up separately.

## Running

```bash
python3 beneview.py [folder or image] [--new]
```

| Argument | Effect |
|---|---|
| *(none)* | Opens the configured startup folder, otherwise the last opened folder, and finally `~/Pictures`. |
| `folder` | Opens the given folder. |
| `image` | Opens the image's folder and shows the image in the viewer right away. |
| `--new` | Starts a new instance even if BeneView is already running. |

If an instance is already running and you don't pass `--new`, the path is handed to the running window and the new process exits.

## Usage

1. Choose a folder in the folder tree, or with the **Folder…** button (`Cmd+O`).
2. Click a thumbnail to preview it. To select several images, use `Cmd+click` or `Shift+click`.
3. `Enter` or double-click: open the full-screen viewer.
4. The right-click menu on images offers the viewer, the editor, clipboard, rename, delete and new folder actions.
5. The **Help** button shows all keyboard shortcuts inside the app.

**Compare** needs two selected images (it uses the first two).

## Keyboard Shortcuts

On macOS, Qt maps sequences written with `Ctrl` to the `Cmd` key.

### Main Window

| Action | Key |
|---|---|
| Open folder | `Cmd+O` |
| Open viewer | `Enter` |
| Slideshow | `F5` |
| Compare | `Cmd+K` |
| Image editor | `Cmd+E` |
| Rename | `F2`, `Cmd+R` |
| Copy / cut / paste | `Cmd+C` / `Cmd+X` / `Cmd+V` |
| Delete (to Trash) | `Delete`, `Cmd+Backspace` |
| Settings | `Cmd+,` |
| New window | `Cmd+N` |
| New folder | `Cmd+Shift+N` |
| Switch between panels | `Tab` / `Shift+Tab` |
| Full screen | `F` |
| Toggle folder tree | `Cmd+1` |
| Toggle thumbnails | `Cmd+2` |
| Full-window preview | `P` |
| Navigation panel (in full-window preview) | `W` |
| Restore preview | `Esc` |

In the full-window preview, `←` `↑` `PageUp` `Backspace` go to the previous image and `→` `↓` `PageDown` `Space` to the next.

### Viewer

| Action | Key |
|---|---|
| Previous image | `←` `↑` `PageUp` `Backspace` |
| Next image | `→` `↓` `PageDown` `Space` |
| Zoom in / out | `+` (or `=`) / `-` |
| Fit / 100% | `0` / `1` |
| Rotate right / left | `R` / `Shift+R` |
| Toggle slideshow | `S` |
| Toggle full screen | `F` |
| Toggle navigation panel | `W` |
| Close | `Esc`, `Enter` |

### Mouse on the Image

| Action | Effect |
|---|---|
| Wheel | Zoom around the mouse cursor |
| Drag (left button) | Pan |
| Double-click | Switch between fit and 100% |
| Middle button | Fit |

## Settings

The **Settings** window (`Cmd+,`) and the slideshow start dialog manage the following values.

| Setting | Description | Default |
|---|---|---|
| Viewer background color | Background of the viewer and the compare window | `#0e0e10` |
| Full-screen viewer | Whether the viewer opens full screen or in a window | on |
| Don't upscale small images when fitting | When fitting, small images are not enlarged above 100% | on |
| Startup folder | If empty, the last opened folder is used | empty |
| Time between images (slideshow) | 1–60 seconds | 3 s |
| Loop when finished | The slideshow wraps around | on |
| Random order | The slideshow picks a random image | off |

### Stored Values (QSettings)

Settings are stored with Qt's `QSettings` mechanism (`BeneView` / `BeneView`); on macOS this is a plist file in the user's `Library/Preferences` folder.

| Key | Content |
|---|---|
| `bg`, `fs`, `noupscale`, `start` | General settings |
| `ss_sec`, `ss_loop`, `ss_random` | Slideshow settings |
| `last` | Last opened folder |
| `thumb` | Thumbnail size |
| `ui/tree_on`, `ui/list_on` | Visibility of the folder tree and thumbnail panels |
| `ui/sz_v`, `ui/sz_h` | Panel sizes (vertical and horizontal splitter) |
| `ui/win`, `ui/max` | Window geometry and maximized state |

## How It Works

- **Supported formats:** JPG/JPEG, PNG, GIF, BMP, WebP, TIF/TIFF, and camera RAW files (DNG, CR2, CR3, CRW, NEF, NRW, ARW, SRF, SR2, RAF, ORF, RW2, PEF, SRW, X3F, 3FR, IIQ, ERF, MRW, KDC, DCR, MOS, RAW, RWL). Hidden files (names starting with a period) are skipped.
- **RAW files:** decoded with rawpy (LibRaw) using the camera's white balance and orientation. Thumbnails use the JPEG preview embedded in the RAW file, so they load quickly; the preview, the viewer, Compare and the editor develop the full-resolution image (about one second for a 12-megapixel file). The last two developed images are cached, so opening the viewer after the preview is instant. If rawpy is not installed, only the preview embedded in DNG files is shown.
- **Sorting:** by file name, case-insensitive; subfolders appear before images.
- **EXIF orientation:** both the display and the editor respect the images' orientation data.
- **Thumbnails:** images are read downscaled to twice the requested size, in small batches, in the background. Only the visible part and its surroundings are kept in memory; more distant images are reloaded when scrolled to.
- **Editor:** the preview works on a copy of at most 1600×1600 pixels; saving uses the full-resolution image. JPEG files are saved at quality 95. Transparency (alpha channel) is preserved for PNG, WebP and TIFF.
- **Paste:** if an item with the same name already exists in the target folder, a "… copy" suffix is added to the name. A folder cannot be copied into itself or one of its subfolders.
- **Delete:** files are moved to the Trash. If Qt cannot do this (for example in a cloud-synced folder), Finder performs the deletion on macOS. The next image then becomes active, or the previous one if the last image was deleted.
- **File watching:** the open folder and its images are watched; on a change, the list refreshes after a short delay.
- **Single instance:** the running instance listens on a local socket (`beneview-open`) for paths sent by other launches; if the listening instance exits, another one takes over.

## Project Structure

The whole program lives in the single file `beneview.py`. Every function and class in the code has a one-line English comment.

| File | Role |
|---|---|
| `beneview.py` | Application source code |
| `requirements.txt` | Runtime dependencies with pinned versions |
| `requirements-build.txt` | Runtime dependencies plus PyInstaller for packaging |
| `BeneView.spec` | PyInstaller app and macOS bundle settings (supported file types including RAW, minimum macOS version 14.4) |
| `build_macos.sh` | Icon generation, build, signing and DMG creation |
| `beneview.icon/` | App icon sources |
| `README.md` | Installation, usage and build documentation |

| Element | Role |
|---|---|
| `cfg`, `parse_ints` | Reading settings and parsing setting strings |
| `trash`, `images_in`, `dirs_in`, `unique_path` | File system helpers |
| `read_image`, `load_pixmap`, `image_size`, `open_pil`, `pil_to_qimage`, `exif_text` | Image loading (RAW included), conversion, size and EXIF reading |
| `is_raw`, `read_raw` | Detecting and decoding camera RAW files |
| `Canvas` | Image display with zooming and panning |
| `CropCanvas` | `Canvas` with crop selection |
| `Viewer` | Full-screen viewer and slideshow |
| `Compare` | Linked comparison of two images |
| `Editor` | Image editor |
| `SlideSettings`, `Settings` | Settings dialogs |
| `ThumbDelegate`, `ThumbList` | Drawing and handling the thumbnail grid |
| `DirTreeModel`, `DirNode` | Lazily loaded folder tree model (boot volume and mounted drives at root level), highlighting the active folder |
| `Main` | Main window, actions, menus, file management, Help and About windows |
| `OpenServer`, `forward_to_running` | Single-instance behavior over a local socket |
| `App` | `QApplication` handling Finder open events |
| `main` | Entry point |

## App Icon

The program loads its icon from `beneview.icon/Assets/BeneView.png`, in the folder next to `beneview.py`. If the file is missing, the app still starts without an icon.

`ICON_SVG` in the source code is an earlier icon design that the program does not currently use.

## Known Limitations

- Built primarily for macOS (Finder integration, Trash handling, `Cmd`-based shortcuts); untested on other systems.
- The folder tree shows folders only; files appear in the thumbnail grid. Hidden folders (and open folders on a hidden path) are not shown in the tree.
- The editor's undo history is limited to 8 steps.
- Compare always uses the first two images of the selection.
- RAW files are developed with LibRaw's default settings, so colors and contrast may differ from the camera's own JPEG; the editor has no RAW-specific adjustments (exposure, white balance, highlights).
- EXIF data of RAW formats that Pillow cannot read (for example CR3) is not shown in the viewer's info line.

## Contributing

Bug reports and suggestions are welcome on the Issues tab. Before opening a pull request, please check that the program starts (`python3 beneview.py`) and that the affected feature is still reachable with the shortcuts and menus above.

## License

The project is available under the MIT license; the full text is in the `LICENSE` file at the root of the repository.
