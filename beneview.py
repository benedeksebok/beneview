#!/usr/bin/env python3
"""BeneView - image viewer for macOS (PySide6 + Pillow).

Install:  pip install PySide6 Pillow rawpy   (rawpy is optional: full-resolution RAW decoding)
Run:      python3 beneview.py [folder or image]
"""
import bisect
import os
import random
import shutil
import stat
import subprocess
import sys
from html import escape
from pathlib import Path

from PIL import Image, ImageEnhance, ImageOps
try:
    import rawpy      # optional: decodes camera RAW files (LibRaw)
except ImportError:
    rawpy = None
from PySide6.QtCore import QEvent, QObject, QPointF, QRect, QRectF, QSettings, QSize, Qt, QTimer, Signal, QFile, QFileSystemWatcher, QMimeData, QUrl, QAbstractItemModel, QFileInfo, QModelIndex
from PySide6.QtGui import (QAction, QColor, QDrag, QIcon, QImage, QImageReader, QKeySequence, QPainter,
                           QPalette, QPen, QPixmap, QBrush, QTransform)
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QCheckBox, QColorDialog, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QInputDialog, QLabel,
                               QAbstractItemView, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                               QFileIconProvider, QPushButton, QSizePolicy, QSlider, QSpinBox, QSplitter, QStyle, QStyledItemDelegate, QToolButton, QTreeView, QVBoxLayout,
                               QWidget)

# Supported image extensions.
# Camera RAW extensions (decoded with rawpy; without it only the embedded preview is shown).
RAW_EXTS = {".dng", ".cr2", ".cr3", ".crw", ".nef", ".nrw", ".arw", ".srf", ".sr2", ".raf", ".orf",
            ".rw2", ".pef", ".srw", ".x3f", ".3fr", ".iiq", ".erf", ".mrw", ".kdc", ".dcr", ".mos", ".raw", ".rwl"}
EXTS = {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".tif", ".tiff"} | RAW_EXTS
# Application name, version and author (shown in the About window).
APP_NAME = "BeneView"
APP_VERSION = "1.9.2"
APP_AUTHOR = "Benedek Sebők"
# Application-wide persistent settings (QSettings).
S = QSettings(APP_NAME, APP_NAME)
# Delay (ms) for the macOS exit-full-screen animation.
FS_EXIT_MS = 1000


# Read a setting from QSettings, converted to the type of the default value.
def cfg(key, default):
    return S.value(key, default, type=type(default))


# Convert a "12,34" style string into a list of n integers (None on error).
def parse_ints(text, n, positive=True):
    """“12,34” style setting -> list of n integers (None if the value is invalid)."""
    try:
        v = [int(x) for x in str(text).split(",")]
    except ValueError:
        return None
    if len(v) != n or (positive and not all(x > 0 for x in v)):
        return None
    return v


# Move a file to the Trash; if Qt cannot, Finder (osascript) does it on macOS.
def trash(path):
    """Move a file to the Trash. If Qt cannot (e.g. Dropbox File Provider folder, missing
    permission for the built app), Finder performs the deletion with its own rights."""
    if QFile.moveToTrash(path):
        return True
    if sys.platform != "darwin":
        return False
    esc = os.path.abspath(path).replace("\\", "\\\\").replace('"', '\\"')
    script = f'tell application "Finder" to delete POSIX file "{esc}"'
    try:
        r = subprocess.run(["osascript", "-e", script], capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0 and not os.path.exists(path)


# Sorted list of image files in the folder (excluding hidden files).
def images_in(folder):
    try:
        names = [p for p in Path(folder).iterdir()
                 if p.is_file() and p.suffix.lower() in EXTS and not p.name.startswith(".")]
    except OSError:
        return []
    return sorted((str(p) for p in names), key=lambda s: os.path.basename(s).lower())


# Sorted list of subfolders in the folder (excluding hidden folders).
def dirs_in(folder):
    try:
        names = [p for p in Path(folder).iterdir() if p.is_dir() and not p.name.startswith(".")]
    except OSError:
        return []
    return sorted((str(p) for p in names), key=lambda s: os.path.basename(s).lower())


# Build a non-colliding file name (with a "… copy", "… copy 2" suffix).
def unique_path(p):
    if not os.path.exists(p):
        return p
    stem, ext = os.path.splitext(p)
    n = 1
    while True:
        c = f"{stem} copy{'' if n == 1 else ' ' + str(n)}{ext}"
        if not os.path.exists(c):
            return c
        n += 1


# Whether the file is a camera RAW file (by extension).
def is_raw(path):
    return Path(path).suffix.lower() in RAW_EXTS


# Rotation angle belonging to LibRaw's "flip" value (0, 3: 180°, 5: 90° CCW, 6: 90° CW).
RAW_FLIP = {3: 180, 5: 270, 6: 90}
_raw_cache = []        # last full RAW decodes: [((path, mtime), QImage)], at most 2


# Decode a RAW file into a QImage; with maxside the embedded JPEG preview or a half-size decode is enough.
def read_raw(path, maxside=None):
    if rawpy is None:                       # fallback: Pillow reads the embedded TIFF preview of DNG files
        try:
            with Image.open(path) as im:
                im = ImageOps.exif_transpose(im)
                if maxside:
                    im.thumbnail((maxside, maxside))
                return pil_to_qimage(im)
        except Exception:
            return QImage()
    try:
        key = (path, os.path.getmtime(path))
        for k, img in _raw_cache:
            if k == key:
                return img.scaled(maxside, maxside, Qt.KeepAspectRatio, Qt.SmoothTransformation) \
                    if maxside and max(img.width(), img.height()) > maxside else img
        with rawpy.imread(path) as r:
            angle = RAW_FLIP.get(r.sizes.flip, 0)
            w, h = r.sizes.width, r.sizes.height
            if maxside:
                try:
                    th = r.extract_thumb()
                    img = QImage.fromData(th.data) if th.format == rawpy.ThumbFormat.JPEG else QImage()
                    if not img.isNull() and max(img.width(), img.height()) >= min(maxside, max(w, h)):
                        if angle:
                            img = img.transformed(QTransform().rotate(angle))
                        return img.scaled(maxside, maxside, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                except Exception:
                    pass
            half = bool(maxside) and max(w, h) // 2 >= maxside
            a = r.postprocess(use_camera_wb=True, half_size=half, output_bps=8)   # flip already applied
        img = QImage(a.tobytes(), a.shape[1], a.shape[0], a.shape[1] * 3, QImage.Format_RGB888).copy()
        if not half:
            _raw_cache[:] = ([(key, img)] + _raw_cache)[:2]
        if maxside and max(img.width(), img.height()) > maxside:
            img = img.scaled(maxside, maxside, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        return img
    except Exception:
        return QImage()


# Pixel size of an image (RAW files included) without decoding it.
def image_size(path):
    if is_raw(path) and rawpy is not None:
        try:
            with rawpy.imread(path) as r:
                w, h = r.sizes.width, r.sizes.height
                return QSize(h, w) if r.sizes.flip in (5, 6) else QSize(w, h)
        except Exception:
            return QSize()
    return QImageReader(path).size()


# Open an image as a Pillow image with EXIF rotation applied (RAW files are developed first).
def open_pil(path):
    if is_raw(path) and rawpy is not None:
        with rawpy.imread(path) as r:
            return Image.fromarray(r.postprocess(use_camera_wb=True, output_bps=8))
    return ImageOps.exif_transpose(Image.open(path))


# EXIF tags that describe how the file itself stores its pixels (mostly from TIFF): wrong in a new file.
# So is the orientation (274), because open_pil() has already applied it.
_LAYOUT_TAGS = (254, 255, 256, 257, 258, 259, 262, 266, 273, 274, 277, 278, 279, 284, 317, 320, 322, 323, 324, 325,
                330, 338, 339, 347, 513, 514, 529, 530, 532, 34675)


# The colour profile and EXIF data of an image file, for write_image(). Read before the file is overwritten.
def read_metadata(path):
    if is_raw(path):
        return None, None
    try:
        with Image.open(path) as im:          # not from open_pil(): rotating a TIFF drops its EXIF data
            icc = im.info.get("icc_profile")
            if not icc or icc[16:20] != b"RGB ":      # the edited image is RGB: a CMYK or gray profile would be wrong
                icc = None
            try:
                ex = im.getexif()
                for tag in _LAYOUT_TAGS:
                    ex.pop(tag, None)
                return icc, ex.tobytes()
            except Exception:                 # damaged EXIF must not cost the colour profile
                return icc, None
    except Exception:
        return None, None


# The EXIF data for an image of the given size; without the camera maker's private data if it is over the limit.
def exif_for(data, size, limit=None):
    if not data:
        return None
    try:
        ex = Image.Exif()
        ex.load(data)
        shot = ex.get_ifd(0x8769)
        for tag, value in ((0xA002, size[0]), (0xA003, size[1])):
            if tag in shot:
                shot[tag] = value
        if not len(ex):
            return None
        out = ex.tobytes()
        if limit and len(out) > limit:
            shot.pop(0x927C, None)
            out = ex.tobytes()
        return out if not limit or len(out) <= limit else None
    except Exception:
        return None


# Write an edited image (quality 95 for JPEG) with the colour profile and EXIF data of the original.
def write_image(im, path, metadata=(None, None)):
    ext = Path(path).suffix.lower()
    jpeg = ext in (".jpg", ".jpeg")
    if jpeg or ext == ".bmp":
        im = im.convert("RGB")
    icc, exif = metadata
    exif = exif_for(exif, im.size, 65000 if jpeg else None)     # a JPEG holds at most 64 KB of EXIF
    im.info.pop("icc_profile", None)          # some formats would take it from here, even a CMYK one
    options = {"quality": 95} if jpeg else {}
    if icc:
        options["icc_profile"] = icc
    if exif:
        options["exif"] = exif
    im.save(path, **options)


# Read an image into a QImage with EXIF rotation, optionally downscaled to a maximum side length.
def read_image(path, maxside=None):
    if is_raw(path):
        return read_raw(path, maxside)
    r = QImageReader(path)
    r.setAutoTransform(True)
    if maxside and r.size().isValid() and max(r.size().width(), r.size().height()) > maxside:
        r.setScaledSize(r.size().scaled(maxside, maxside, Qt.KeepAspectRatio))
    return r.read()


# Load an image into a QPixmap with EXIF rotation, optionally downscaled to a maximum side length.
def load_pixmap(path, maxside=None):
    img = read_image(path, maxside)
    return QPixmap.fromImage(img) if not img.isNull() else QPixmap()


# Create a QImage (RGBA) from a Pillow image.
def pil_to_qimage(im):
    im = im.convert("RGBA")
    return QImage(im.tobytes("raw", "RGBA"), im.width, im.height, im.width * 4,
                  QImage.Format_RGBA8888).copy()


# Read camera, aperture, shutter speed and ISO from EXIF into a single text line.
def exif_text(path):
    try:
        with Image.open(path) as im:
            ex = im.getexif()
            x = ex.get_ifd(0x8769)
            out = []
            if ex.get(272):
                out.append(str(ex.get(272)))
            if x.get(33437):
                out.append(f"f/{float(x[33437]):.1f}")
            if x.get(33434):
                t = float(x[33434])
                out.append(f"1/{round(1 / t)} s" if 0 < t < 1 else f"{t:g} s")
            if x.get(34855):
                out.append(f"ISO {x[34855]}")
            return " · ".join(out)
    except Exception:
        return ""


# Image display canvas with zooming, scrolling and dragging.
class Canvas(QWidget):
    """Displays an image with zooming and dragging."""
    changed = Signal(float, float, float)

    # Initial canvas state: empty image, fitted view, background color from settings.
    def __init__(self):
        super().__init__()
        self.pm = QPixmap()
        self.rot = 0           # display rotation in degrees (multiple of 90)
        self.scale = 1.0
        self.off = QPointF(0, 0)
        self.fit = True
        self._force = False
        self.drag = None
        self.bg = QColor(cfg("bg", "#0e0e10"))
        self.setMouseTracking(True)

    # Set a new image and rotation; with keep=False the view is fitted again.
    def set_pixmap(self, pm, keep=False, rot=0):
        self.pm, self.rot = pm, rot % 360
        if keep:
            self.update()
        else:
            self.fit_view()

    # Fit the image to the canvas (force=True: small images are upscaled too).
    def fit_view(self, force=False):
        """force=True: fit to the screen (small images are upscaled too)."""
        self.fit, self._force = True, force
        self.off = QPointF(0, 0)
        if not self.pm.isNull() and self.width() > 0 and self.height() > 0:
            w, h = self.pm.width(), self.pm.height()
            if self.rot % 180:
                w, h = h, w
            s = min(self.width() / w, self.height() / h)
            self.scale = s if (force or not cfg("noupscale", True)) else min(s, 1.0)
        self.update()

    # Set actual size (100%), centered.
    def actual(self):
        self.fit, self.scale, self.off = False, 1.0, QPointF(0, 0)
        self._emit()

    # Zoom in/out by factor f around the given point (or the center).
    def zoom(self, f, anchor=None):
        self.fit = False
        mid = QPointF(self.width() / 2, self.height() / 2)
        anchor = anchor or mid
        new = max(0.02, min(32.0, self.scale * f))
        c = anchor + (mid + self.off - anchor) * (new / self.scale)
        self.off, self.scale = c - mid, new
        self._emit()

    # Repaint the canvas and signal the zoom/offset change.
    def _emit(self):
        self.update()
        self.changed.emit(self.scale, self.off.x(), self.off.y())

    # Take zoom and offset from outside (for a linked view).
    def set_view(self, s, x, y):
        self.fit, self.scale, self.off = False, s, QPointF(x, y)
        self.update()

    # On resize, refit the image when in fitted mode.
    def resizeEvent(self, e):
        if self.fit:
            self.fit_view(self._force)

    # Draw the background and the zoomed/panned/rotated image (no image copy is made for rotation).
    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), self.bg)
        if self.pm.isNull():
            return
        p.setRenderHint(QPainter.SmoothPixmapTransform, self.scale < 1)
        w, h = self.pm.width() * self.scale, self.pm.height() * self.scale
        cx, cy = self.width() / 2 + self.off.x(), self.height() / 2 + self.off.y()
        if self.rot:                   # snap to whole pixels so the rotated image stays sharp too
            dw, dh = (h, w) if self.rot % 180 else (w, h)
            cx, cy = round(cx - dw / 2) + dw / 2, round(cy - dh / 2) + dh / 2
        p.translate(cx, cy)
        p.rotate(self.rot)
        p.drawPixmap(QRectF(-w / 2, -h / 2, w, h), self.pm, QRectF(self.pm.rect()))

    # Mouse wheel: zoom around the mouse cursor position.
    def wheelEvent(self, e):
        dy = e.angleDelta().y()
        if dy:
            self.zoom(1.0015 ** dy, e.position())

    # Double click: toggle between the fitted view and 100%.
    def mouseDoubleClickEvent(self, e):
        if self.fit:
            self.actual()
        else:
            self.fit_view(True)
            self.changed.emit(self.scale, 0.0, 0.0)

    # Middle button: fit; left button: start dragging (panning).
    def mousePressEvent(self, e):
        if e.button() == Qt.MiddleButton:
            self.fit_view(True)
            self.changed.emit(self.scale, 0.0, 0.0)
        elif e.button() == Qt.LeftButton:
            self.drag = (e.position(), QPointF(self.off))

    # Move the image while dragging.
    def mouseMoveEvent(self, e):
        if self.drag:
            self.fit = False
            self.off = self.drag[1] + e.position() - self.drag[0]
            self._emit()

    # End of dragging when the mouse button is released.
    def mouseReleaseEvent(self, e):
        self.drag = None


# Canvas that also supports selecting a crop area, for the editor.
class CropCanvas(Canvas):
    # Initial state of crop mode and selection.
    def __init__(self):
        super().__init__()
        self.crop_mode = False
        self.sel = QRectF()
        self.a = None

    # Convert a canvas coordinate into an image coordinate.
    def to_img(self, p):
        w, h = self.pm.width() * self.scale, self.pm.height() * self.scale
        ox = self.width() / 2 + self.off.x() - w / 2
        oy = self.height() / 2 + self.off.y() - h / 2
        return QPointF((p.x() - ox) / self.scale, (p.y() - oy) / self.scale)

    # In crop mode, the selection's starting point; otherwise the default behavior.
    def mousePressEvent(self, e):
        if self.crop_mode and e.button() == Qt.LeftButton:
            self.a, self.sel = e.position(), QRectF()
        else:
            super().mousePressEvent(e)

    # In crop mode, update the selection rectangle while dragging.
    def mouseMoveEvent(self, e):
        if self.crop_mode and self.a is not None:
            self.sel = QRectF(self.a, e.position()).normalized()
            self.update()
        else:
            super().mouseMoveEvent(e)

    # Finalize the selection, end of dragging.
    def mouseReleaseEvent(self, e):
        self.a = None
        super().mouseReleaseEvent(e)

    # Draw the blue dashed selection frame.
    def paintEvent(self, e):
        super().paintEvent(e)
        if self.crop_mode and not self.sel.isNull():
            p = QPainter(self)
            p.setPen(QPen(QColor("#4c8dff"), 2, Qt.DashLine))
            p.drawRect(self.sel)

    # The selection in image pixels, clipped to the image (None if the area is too small).
    def crop_rect(self):
        if self.sel.isNull() or self.pm.isNull():
            return None
        r = QRectF(self.to_img(self.sel.topLeft()), self.to_img(self.sel.bottomRight()))
        r = r.intersected(QRectF(self.pm.rect())).toRect()
        return r if r.width() > 8 and r.height() > 8 else None


# Single-line label that shortens text longer than its space with "…".
class ElidedLabel(QLabel):
    """Single-line label; text that does not fit ends in "…", the full text is shown in a tooltip."""

    # The label claims no width of its own, it only fills the space it is given.
    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)

    # Draw the text shortened to the available width.
    def paintEvent(self, e):
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width())
        QPainter(self).drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter, text)


# Navigation panel: image info, paging, position, zoom, fit and rotate buttons.
class NavPanel(QWidget):
    """Navigation panel for the full-window preview and the full-screen viewer."""

    # The panel controls the given canvas; paging and rotating are done by the caller's functions.
    # buttons_right=True: the buttons sit at the right edge, leaving more room for the image info; otherwise centered.
    # on_exit: if given, an "Exit" button is placed at the right edge that calls it.
    def __init__(self, canvas, step, rotate, buttons_right=False, on_exit=None):
        super().__init__()
        self.setObjectName("previewNavigation")
        self.setAttribute(Qt.WA_StyledBackground)
        self.setStyleSheet(
            "QWidget#previewNavigation{background:#1e1f22}"
            "QPushButton{min-width:44px;padding:4px 12px}")
        self.info = ElidedLabel()      # image info at the left edge (filled in by the viewer)
        self.label = QLabel()
        self.label.setAlignment(Qt.AlignCenter)
        self.prev_button = self.make_button("‹", lambda: step(-1))
        self.next_button = self.make_button("›", lambda: step(1))
        self.controls = [self.make_button(text, callback) for text, callback in [
            ("−", lambda: canvas.zoom(1 / 1.25)),
            ("+", lambda: canvas.zoom(1.25)),
            ("100%", lambda: canvas.actual()),
            ("Fit", lambda: canvas.fit_view(True)),
            ("↺", lambda: rotate(-90)),
            ("↻", lambda: rotate(90)),
        ]]
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.addWidget(self.info, 1)
        for widget in (self.prev_button, self.label, self.next_button, *self.controls):
            layout.addWidget(widget)
        if not buttons_right:
            layout.addStretch(1)
        if on_exit is not None:
            self.exit_button = self.make_button("Exit", on_exit)
            self.exit_button.setToolTip("Exit the viewer (Esc or Enter)")
            layout.addWidget(self.exit_button)

    # Create a button that does not take focus.
    def make_button(self, text, callback):
        button = QPushButton(text)
        button.setFocusPolicy(Qt.NoFocus)
        button.clicked.connect(lambda: callback())
        return button

    # Show image info (name, size, EXIF) at the left edge.
    def set_info(self, text):
        self.info.setText(text)
        self.info.setToolTip(text)

    # Update the position and button states (i: image index, None: no image selected).
    def set_position(self, i, n):
        self.label.setText("0 / 0" if i is None else f"{i + 1} / {n}")
        self.prev_button.setEnabled(n > 1)
        self.next_button.setEnabled(n > 1)
        for button in self.controls:
            button.setEnabled(i is not None)


# Full-screen viewer with navigation panel and slideshow.
class Viewer(QWidget):
    """Full-screen viewer with navigation panel and slideshow."""
    closed = Signal(int)

    # Build the viewer: canvas, navigation panel, timer, display.
    def __init__(self, files, i, parent, slideshow=False):
        super().__init__(parent, Qt.Window | Qt.WindowFullscreenButtonHint)
        self.setAttribute(Qt.WA_DeleteOnClose)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setWindowTitle(APP_NAME)
        self.files, self.i, self.rot, self.pm0 = files, i, 0, QPixmap()
        self.canvas = Canvas()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        lay.addWidget(self.canvas, 1)
        self.nav_panel = NavPanel(self.canvas, self.go, self.rotate, buttons_right=True, on_exit=self.close)
        self.nav_panel.setVisible(not slideshow)      # hidden when a slideshow starts; can be shown with W
        lay.addWidget(self.nav_panel)
        self.slide = QTimer(self)
        self.slide.timeout.connect(self.tick)
        self.resize(1100, 750)     # a valid initial size is needed: macOS does not switch a 0×0 window to full screen
        self.load()
        if cfg("fs", True):
            self.showFullScreen()
        else:
            self.show()
        self.activateWindow()
        self.raise_()
        self.setFocus()
        if slideshow:
            self.toggle_slide()

    # Load the current image, update the panel's image info and position.
    def load(self):
        p = self.files[self.i]
        self.rot = 0
        self.pm0 = self.canvas.pm = QPixmap()     # release the old image before the new one is loaded
        self.pm0 = load_pixmap(p)
        self.canvas.set_pixmap(self.pm0)
        sz, mb = self.pm0.size(), os.path.getsize(p) / 1048576
        play = "   ▶" if self.slide.isActive() else ""
        info = [os.path.basename(p), f"{sz.width()}×{sz.height()} · {mb:.1f} MB", exif_text(p)]
        self.nav_panel.set_info("    ".join(x for x in info if x) + play)
        self.nav_panel.set_position(self.i, len(self.files))

    # Page by d steps (wraps around to the start/end).
    def go(self, d):
        self.i = (self.i + d) % len(self.files)
        self.load()

    # Rotate the image by the given angle.
    def rotate(self, a):
        self.rot = (self.rot + a) % 360
        self.canvas.set_pixmap(self.pm0, rot=self.rot)

    # Advance the slideshow (random order, loop or stop, according to the settings).
    def tick(self):
        n = len(self.files)
        if cfg("ss_random", False) and n > 1:
            j = self.i
            while j == self.i:
                j = random.randrange(n)
            self.i = j
        elif self.i + 1 >= n and not cfg("ss_loop", True):
            self.toggle_slide()
            return
        else:
            self.i = (self.i + 1) % n
        self.load()

    # Start/stop the slideshow.
    def toggle_slide(self):
        if self.slide.isActive():
            self.slide.stop()
        else:
            self.slide.start(cfg("ss_sec", 3) * 1000)
        self.load()

    # Keyboard shortcuts: paging, zoom, fit, rotate, slideshow, navigation panel, full screen, exit.
    def keyPressEvent(self, e):
        k = e.key()
        if k in (Qt.Key_Left, Qt.Key_Up, Qt.Key_PageUp, Qt.Key_Backspace):
            self.go(-1)
        elif k in (Qt.Key_Right, Qt.Key_Down, Qt.Key_PageDown, Qt.Key_Space):
            self.go(1)
        elif k in (Qt.Key_Plus, Qt.Key_Equal):
            self.canvas.zoom(1.25)
        elif k == Qt.Key_Minus:
            self.canvas.zoom(1 / 1.25)
        elif k == Qt.Key_0:
            self.canvas.fit_view(True)
        elif k == Qt.Key_1:
            self.canvas.actual()
        elif k == Qt.Key_R:
            self.rotate(-90 if e.modifiers() & Qt.ShiftModifier else 90)
        elif k == Qt.Key_S:
            self.toggle_slide()
        elif k == Qt.Key_W:
            self.nav_panel.setVisible(self.nav_panel.isHidden())
        elif k == Qt.Key_F:
            self.showNormal() if self.isFullScreen() else self.showFullScreen()
        elif k == Qt.Key_Escape:
            self.close()
        elif k in (Qt.Key_Return, Qt.Key_Enter):
            if not e.isAutoRepeat():     # holding down the Enter that opened the viewer must not close it
                self.close()
        else:
            super().keyPressEvent(e)

    # On close, stop the slideshow and signal the index of the last image.
    def closeEvent(self, e):
        self.slide.stop()
        self.closed.emit(self.i)
        super().closeEvent(e)


# Two images side by side, with linked zooming and panning.
class Compare(QDialog):
    """Two images side by side, with linked zooming."""

    # Build two canvases with labels, linking, and fit/100% buttons.
    def __init__(self, a, b, parent):
        super().__init__(parent)
        self.setWindowTitle("Compare")
        self.setAttribute(Qt.WA_DeleteOnClose)
        root = QVBoxLayout(self)
        row = QHBoxLayout()
        root.addLayout(row, 1)
        self.cv = []
        for path in (a, b):
            col = QVBoxLayout()
            pm = load_pixmap(path)
            mb = os.path.getsize(path) / 1048576
            lab = QLabel(f"{os.path.basename(path)} — {pm.width()}×{pm.height()} · {mb:.1f} MB")
            c = Canvas()
            c.set_pixmap(pm)
            col.addWidget(lab)
            col.addWidget(c, 1)
            row.addLayout(col, 1)
            self.cv.append(c)
        self.link = QCheckBox("Link zoom and pan")
        self.link.setChecked(True)
        self.cv[0].changed.connect(lambda s, x, y: self.link.isChecked() and self.cv[1].set_view(s, x, y))
        self.cv[1].changed.connect(lambda s, x, y: self.link.isChecked() and self.cv[0].set_view(s, x, y))
        bar = QHBoxLayout()
        fit, act = QPushButton("Fit"), QPushButton("100%")
        fit.clicked.connect(lambda: [c.fit_view() for c in self.cv])
        act.clicked.connect(lambda: [c.actual() for c in self.cv])
        for w in (self.link, fit, act):
            bar.addWidget(w)
        bar.addStretch(1)
        root.addLayout(bar)
        self.resize(1200, 760)


# Rotate a Pillow image 90 degrees to the left.
def rot_left(im):
    return im.transpose(Image.Transpose.ROTATE_90)


# Rotate a Pillow image 90 degrees to the right.
def rot_right(im):
    return im.transpose(Image.Transpose.ROTATE_270)


# Simple editor: rotate, flip, crop, brightness/contrast/saturation.
class Editor(QDialog):
    """Simple editor: rotate, flip, crop, brightness/contrast/saturation."""
    saved = Signal(str)

    # Build the editor: load the image, sliders and action buttons.
    def __init__(self, path, parent):
        super().__init__(parent)
        self.path = path
        self.setWindowTitle("Edit — " + os.path.basename(path))
        self.resize(1100, 720)
        self.metadata = read_metadata(path)
        self.orig = open_pil(path).convert("RGBA")
        self.base, self.small = self.orig, None
        self.ops, self.undo = [], []       # operations on the original image; undo steps
        self.canvas = CropCanvas()
        panel = QVBoxLayout()
        self.sl = {}
        for key, label in (("b", "Brightness"), ("c", "Contrast"), ("s", "Saturation")):
            s = QSlider(Qt.Horizontal)
            s.setRange(-100, 100)
            s.valueChanged.connect(lambda _=0: self.show_img())
            self.sl[key] = s
            panel.addWidget(QLabel(label))
            panel.addWidget(s)
        self.crop_btn = QPushButton("Select crop area")
        self.crop_btn.setCheckable(True)
        self.crop_btn.toggled.connect(self.toggle_crop)
        btns = [("↺ Rotate left", lambda: self.geo(rot_left, rot_right)),
                ("↻ Rotate right", lambda: self.geo(rot_right, rot_left)),
                ("Flip horizontally", lambda: self.geo(ImageOps.mirror, ImageOps.mirror)),
                ("Flip vertically", lambda: self.geo(ImageOps.flip, ImageOps.flip)),
                (None, None), ("crop_btn", None), ("Apply crop", self.apply_crop), ("Undo", self.undo_last),
                ("Reset", self.reset), (None, None),
                ("Save As…", self.save_as), ("Save (overwrite)", self.save_over), ("Cancel", self.reject)]
        for t, f in btns:
            if t is None:
                panel.addSpacing(10)
                continue
            if t == "crop_btn":                 # the toggle button sits directly above "Apply crop"
                panel.addWidget(self.crop_btn)
                continue
            b = QPushButton(t)
            b.clicked.connect(f)
            panel.addWidget(b)
        panel.addStretch(1)
        side = QWidget()
        side.setFixedWidth(250)
        side.setLayout(panel)
        lay = QHBoxLayout(self)
        lay.addWidget(self.canvas, 1)
        lay.addWidget(side)
        self.new_base(self.orig)

    # Apply brightness, contrast and saturation to the image (transparency is preserved).
    def adjust(self, im):
        a = im.getchannel("A")
        rgb = im.convert("RGB")
        for k, E in (("b", ImageEnhance.Brightness), ("c", ImageEnhance.Contrast), ("s", ImageEnhance.Color)):
            rgb = E(rgb).enhance(1 + self.sl[k].value() / 100)
        rgb.putalpha(a)
        return rgb

    # Show the downscaled preview modified by the adjustments.
    def show_img(self, fit=False):
        pm = QPixmap.fromImage(pil_to_qimage(self.adjust(self.small)))
        self.canvas.set_pixmap(pm, keep=not fit)

    # Record an undo step (max. 8): the previous operation list and the operation's inverse (if any), without an image copy.
    def push_undo(self, inverse=None):
        self.undo = (self.undo + [(self.ops, inverse)])[-8:]

    # Set a new base image and refresh the preview.
    def new_base(self, im):
        self.base = im
        self.small = im.copy()
        self.small.thumbnail((1600, 1600))
        self.canvas.sel = QRectF()
        self.show_img(fit=True)

    # Perform an undoable operation on the base image (inverse: function that reverses the operation).
    def geo(self, fn, inverse=None):
        im = fn(self.base)
        self.push_undo(inverse)
        self.ops = self.ops + [fn]
        self.new_base(im)

    # Toggle crop selection mode on/off.
    def toggle_crop(self, on):
        self.canvas.crop_mode = on
        self.canvas.sel = QRectF()
        self.canvas.setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)
        self.canvas.update()

    # Crop the selected area from the full-resolution image.
    def apply_crop(self):
        r = self.canvas.crop_rect()
        if not r:
            QMessageBox.information(self, "Crop", "First select an area by turning on “Select crop area”.")
            return
        f = self.base.width / self.small.width
        box = (int(r.left() * f), int(r.top() * f),
               int((r.left() + r.width()) * f), int((r.top() + r.height()) * f))
        self.geo(lambda im: im.crop(box))
        self.crop_btn.setChecked(False)

    # Undo the last step: with the inverse operation, or, failing that, recomputed from the original image.
    def undo_last(self):
        if not self.undo:
            return
        self.ops, inverse = self.undo.pop()
        if inverse:
            im = inverse(self.base)
        else:
            self.base = im = self.orig         # release the current base image before recomputing
            for fn in self.ops:
                im = fn(im)
        self.new_base(im)

    # Release the images and delete the window after closing.
    def release(self):
        self.orig = self.base = self.small = None
        self.ops, self.undo = [], []
        self.canvas.pm = QPixmap()
        self.deleteLater()

    # Reset the sliders and return to the original image.
    def reset(self):
        for s in self.sl.values():
            s.blockSignals(True)
            s.setValue(0)
            s.blockSignals(False)
        self.push_undo()
        self.ops = []
        self.new_base(self.orig)

    # Save the edited image to the given path, keeping the original's colour profile and EXIF data.
    def save(self, path):
        try:
            write_image(self.adjust(self.base), path, self.metadata)
        except Exception as ex:
            QMessageBox.critical(self, "Save Error", str(ex))
            return
        self.saved.emit(path)
        self.accept()

    # Save by overwriting the original file (after confirmation); a RAW original is never overwritten.
    def save_over(self):
        if is_raw(self.path):
            self.save_as()
            return
        if QMessageBox.question(self, "Save", "Overwrite the original file?") == QMessageBox.Yes:
            self.save(self.path)

    # Save As: ask for a file name, PNG if there is no extension.
    def save_as(self):
        start = str(Path(self.path).with_suffix(".jpg")) if is_raw(self.path) else self.path
        p, _ = QFileDialog.getSaveFileName(self, "Save As", start,
                                           "Images (*.png *.jpg *.jpeg *.bmp *.webp *.tif)")
        if p:
            self.save(p if Path(p).suffix else p + ".png")


# Slideshow settings window (interval, loop, random order).
class SlideSettings(QDialog):
    # Build the slideshow settings form with the saved values.
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Slideshow Settings")
        f = QFormLayout(self)
        self.sec = QSpinBox()
        self.sec.setRange(1, 60)
        self.sec.setSuffix(" s")
        self.sec.setValue(cfg("ss_sec", 3))
        self.loop = QCheckBox("Loop when finished")
        self.loop.setChecked(cfg("ss_loop", True))
        self.rnd = QCheckBox("Random order")
        self.rnd.setChecked(cfg("ss_random", False))
        f.addRow("Time between images", self.sec)
        f.addRow(self.loop)
        f.addRow(self.rnd)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.button(QDialogButtonBox.Ok).setText("Start")
        box.button(QDialogButtonBox.Cancel).setText("Cancel")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        f.addRow(box)

    # Save the slideshow settings.
    def accept(self):
        S.setValue("ss_sec", self.sec.value())
        S.setValue("ss_loop", self.loop.isChecked())
        S.setValue("ss_random", self.rnd.isChecked())
        super().accept()


# General settings window.
class Settings(QDialog):
    # Settings form: background color, full screen, no upscaling, startup folder.
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Settings")
        f = QFormLayout(self)
        self.bg = QColor(cfg("bg", "#0e0e10"))
        self.bgb = QPushButton(self.bg.name())
        self.bgb.clicked.connect(self.pick)
        self.fs = QCheckBox("Full-screen viewer")
        self.fs.setChecked(cfg("fs", True))
        self.nu = QCheckBox("Don't upscale small images when fitting")
        self.nu.setChecked(cfg("noupscale", True))
        self.folder = QLineEdit(cfg("start", ""))
        self.folder.setPlaceholderText("Last opened folder")
        br = QPushButton("Browse…")
        br.clicked.connect(self.browse)
        row = QHBoxLayout()
        row.addWidget(self.folder, 1)
        row.addWidget(br)
        f.addRow("Viewer background color", self.bgb)
        f.addRow(self.fs)
        f.addRow(self.nu)
        f.addRow("Startup folder", row)
        box = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        f.addRow(box)

    # Choose the background color with a color picker.
    def pick(self):
        c = QColorDialog.getColor(self.bg, self)
        if c.isValid():
            self.bg = c
            self.bgb.setText(c.name())

    # Choose the startup folder by browsing.
    def browse(self):
        d = QFileDialog.getExistingDirectory(self, "Startup Folder", self.folder.text() or str(Path.home()))
        if d:
            self.folder.setText(d)

    # Save the general settings.
    def accept(self):
        S.setValue("bg", self.bg.name())
        S.setValue("fs", self.fs.isChecked())
        S.setValue("noupscale", self.nu.isChecked())
        S.setValue("start", self.folder.text())
        super().accept()


# Draw a thumbnail with its file name and selection frame.
class ThumbDelegate(QStyledItemDelegate):
    """Thumbnail with the file name directly below it; when selected, a light gray rounded frame (no blue background)."""

    # Draw one thumbnail item: icon, selection frame, file name elided in the middle.
    def paint(self, p, opt, idx):
        t = opt.decorationSize.width()
        r = opt.rect
        box = QRect(r.x() + (r.width() - t) // 2, r.y() + 6, t, t)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        icon = idx.data(Qt.DecorationRole)
        if isinstance(icon, QIcon) and not icon.isNull():
            icon.paint(p, box, Qt.AlignCenter)
        if opt.state & (QStyle.State_Selected | QStyle.State_HasFocus):   # selected or active (focused) item
            p.setPen(QPen(QColor("#d0d0d0"), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRoundedRect(QRectF(box).adjusted(-3, -3, 3, 3), 9, 9)
        fg = idx.data(Qt.ForegroundRole)
        p.setPen(fg.color() if isinstance(fg, QBrush) else opt.palette.color(QPalette.Text))
        p.setFont(opt.font)
        fm = opt.fontMetrics
        tr = QRect(r.x() + 2, box.y() + t + 7, r.width() - 4, fm.height())
        p.drawText(tr, Qt.AlignHCenter | Qt.AlignTop,
                   fm.elidedText(idx.data(Qt.DisplayRole) or "", Qt.ElideMiddle, tr.width()))
        p.restore()


# Refined, slowed-down scrolling for the thumbnail grid (handles touchpad and mouse wheel).
def scroll_wheel(view, e, remainder, step_sizes, default_handler):
    bars = ((view.verticalScrollBar(), Qt.Vertical),
            (view.horizontalScrollBar(), Qt.Horizontal))
    angle = e.angleDelta()
    if angle.isNull():
        before = [(bar, axis, bar.value()) for bar, axis in bars]
        default_handler(e)
        for bar, axis, old_value in before:
            delta = bar.value() - old_value
            scaled = delta / 3 + remainder[axis]
            movement = round(scaled)
            step = step_sizes[axis]
            max_movement = max(1, (step + 2) // 3)
            if abs(movement) > max_movement:
                movement = max_movement if movement > 0 else -max_movement
                remainder[axis] = 0.0
            else:
                remainder[axis] = scaled - movement
            bar.setValue(old_value + movement)
        return

    for bar, axis in bars:
        delta = angle.y() if axis == Qt.Vertical else angle.x()
        step = step_sizes[axis]
        scaled = -delta * (step / 3) / 120 + remainder[axis]
        movement = round(scaled)
        max_movement = max(1, (step + 2) // 3)
        if abs(movement) > max_movement:
            movement = max_movement if movement > 0 else -max_movement
            remainder[axis] = 0.0
        else:
            remainder[axis] = scaled - movement
        bar.setValue(bar.value() + movement)
    e.accept()


# Thumbnail grid; Enter opens the selected image.
class ThumbList(QListWidget):
    """Thumbnail grid; Enter opens the selected image."""
    openRequested = Signal()
    moveRequested = Signal(list, str)
    resized = Signal()

    # Initialize storage of the scroll remainder.
    def __init__(self, parent=None):
        super().__init__(parent)
        self._wheel_remainder = {Qt.Vertical: 0.0, Qt.Horizontal: 0.0}

    # On resize, signal that other thumbnails may have become visible.
    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.resized.emit()

    # Selected items go into the drag-and-drop data as file URLs.
    def mimeData(self, items):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(item.data(Qt.UserRole)) for item in items])
        return data

    # Qt's built-in Move action must not delete the grid items; the main window does the moving.
    def startDrag(self, supported_actions):
        items = self.selectedItems()
        if not items:
            return
        drag = QDrag(self)
        drag.setMimeData(self.mimeData(items))
        drag.exec(Qt.MoveAction)

    # Allow moving only valid local files onto a folder target.
    def can_drop(self, event):
        if not event.mimeData().hasUrls():
            return False
        item = self.itemAt(event.position().toPoint())
        if item is None:
            return False
        destination = item.data(Qt.UserRole)
        if not os.path.isdir(destination):
            return False
        destination = os.path.realpath(destination)
        for url in event.mimeData().urls():
            if not url.isLocalFile():
                return False
            source = url.toLocalFile()
            if not (os.path.isfile(source) or os.path.isdir(source)):
                return False
            source_real = os.path.realpath(source)
            try:
                if os.path.isdir(source) and os.path.commonpath((destination, source_real)) == source_real:
                    return False
            except ValueError:
                return False
            if os.path.dirname(source_real) == destination:
                return False
        return True

    # Accept local files; the folder target is checked during the drag.
    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls() and all(url.isLocalFile() for url in event.mimeData().urls()):
            event.setDropAction(Qt.MoveAction)
            event.accept()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if self.can_drop(event):
            event.setDropAction(Qt.MoveAction)
            event.accept()
        else:
            event.ignore()

    # The main window moves the files on disk; the items are not reordered in the list.
    def dropEvent(self, event):
        if not self.can_drop(event):
            event.ignore()
            return
        item = self.itemAt(event.position().toPoint())
        paths = [url.toLocalFile() for url in event.mimeData().urls()]
        self.moveRequested.emit(paths, item.data(Qt.UserRole))
        event.setDropAction(Qt.MoveAction)
        event.accept()

    # Prevent the Enter/Return key from clashing with shortcuts.
    def event(self, e):
        if e.type() == QEvent.ShortcutOverride and e.key() in (Qt.Key_Return, Qt.Key_Enter):
            e.accept()
            return True
        return super().event(e)

    # Scroll with a step size matched to the grid size.
    def wheelEvent(self, e):
        grid_size = self.gridSize()
        scroll_wheel(self, e, self._wheel_remainder,
                     {Qt.Vertical: grid_size.height(), Qt.Horizontal: grid_size.width()},
                     super().wheelEvent)

    # Signal an open request when Enter is pressed.
    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Return, Qt.Key_Enter):
            if not e.isAutoRepeat():     # holding down the Enter that closed the viewer must not reopen it
                self.openRequested.emit()
        else:
            super().keyPressEvent(e)


# Tint an icon ochre (to mark the active folder).
def ochre_icon(icon):
    """Tint the icon ochre (shading and transparency are preserved)."""
    out = QIcon()
    for n in (16, 32, 64, 128):
        img = icon.pixmap(QSize(n, n)).toImage().convertToFormat(QImage.Format_RGBA8888)
        if img.isNull():
            continue
        im = Image.frombuffer("RGBA", (img.width(), img.height()), bytes(img.constBits()),
                              "raw", "RGBA", img.bytesPerLine(), 1)
        alpha = im.getchannel("A")
        h, sat, v = im.convert("RGB").convert("HSV").split()
        h = h.point(lambda _: 28)                                  # ~40° = ochre hue
        sat = sat.point(lambda x: min(255, int(x * 1.1)))
        v = v.point(lambda x: int(x * 0.88))
        rgb = Image.merge("HSV", (h, sat, v)).convert("RGB")
        rgb.putalpha(alpha)
        pm = QPixmap.fromImage(pil_to_qimage(rgb))
        out.addPixmap(pm)
        out.addPixmap(pm, QIcon.Selected)     # no blue tint when selected either
    return out if not out.isNull() else icon


# Mount point table: path → (file system, options), cached for a short time.
_mounts = {"t": -1e9, "table": {}}


def mount_table():
    import time
    now = time.monotonic()
    if now - _mounts["t"] > 3:
        table = {}
        try:
            out = subprocess.run(["/sbin/mount"], capture_output=True, text=True, timeout=2).stdout
            for line in out.splitlines():
                # "device on /mount/point (file system, option, …)"
                if " on " in line and line.endswith(")") and " (" in line:
                    point, opts = line.split(" on ", 1)[1].rsplit(" (", 1)
                    opts = [o.strip() for o in opts[:-1].split(",")]
                    table[point] = (opts[0] if opts else "", set(opts[1:]))
        except (OSError, subprocess.SubprocessError):
            pass
        _mounts.update(t=now, table=table)
    return _mounts["table"]


# Mount points that are hidden in Finder too (nobrowse).
def nobrowse_mounts():
    return {p for p, (_, opts) in mount_table().items() if "nobrowse" in opts}


# Network file systems (SMB, AFP, NFS, WebDAV, FTP).
NET_FS = {"smbfs", "afpfs", "nfs", "webdav", "ftp", "cifs"}


def is_network_mount(path):
    return mount_table().get(path, ("", set()))[0] in NET_FS


# Drive icon: for network drives, Finder's server drive symbol in light gray;
# for local volumes, macOS's own volume icon.
_drive_icons = {}


def drive_icon(path, provider):
    if not is_network_mount(path):
        return provider.icon(QFileInfo(path))
    if "net" not in _drive_icons:
        src = QIcon("/System/Library/CoreServices/CoreTypes.bundle/Contents/Resources/SidebarServerDrive.icns")
        out = QIcon()
        for n in (16, 32, 64, 128):
            pm = src.pixmap(QSize(n, n))
            if pm.isNull():
                continue
            tinted = QPixmap(pm.size())
            tinted.setDevicePixelRatio(pm.devicePixelRatio())
            tinted.fill(Qt.transparent)
            g = QPainter(tinted)
            g.drawPixmap(0, 0, pm)
            g.setCompositionMode(QPainter.CompositionMode_SourceIn)   # the template's shape, in light gray
            g.fillRect(tinted.rect(), QColor("#d0d0d4"))
            g.end()
            out.addPixmap(tinted)
            out.addPixmap(tinted, QIcon.Selected)
        _drive_icons["net"] = out if not out.isNull() else provider.icon(QFileInfo(path))
    return _drive_icons["net"]


# Name of the boot volume (the name of the link under /Volumes pointing to "/", e.g. "Macintosh HD").
def boot_volume_name():
    try:
        for e in os.scandir("/Volumes"):
            if e.is_symlink() and os.path.realpath(e.path) == "/":
                return e.name
    except OSError:
        pass
    return "Macintosh HD"


# Paths of the mounted drives shown at root level (external, USB and network volumes).
def mounted_volumes():
    """Volumes under /Volumes that are also visible in Finder (without the link to the boot volume)."""
    out = []
    hidden = nobrowse_mounts()
    try:
        entries = list(os.scandir("/Volumes"))
    except OSError:
        return out
    for e in entries:
        path = e.path
        if e.name.startswith(".") or path in hidden:
            continue
        if e.is_symlink() and os.path.realpath(path) == "/":       # "Macintosh HD" → /
            continue
        if e.is_dir() and os.path.ismount(path):                    # orphaned empty folders are skipped
            out.append(path)
    return sorted(out, key=lambda x: os.path.basename(x).lower())


# List of visible subfolders for the folder tree (without hidden and dot-named folders).
def tree_subdirs(folder):
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return []
    out = []
    for e in entries:
        if e.name.startswith("."):
            continue
        try:
            if not e.is_dir() or e.stat(follow_symlinks=False).st_flags & stat.UF_HIDDEN:
                continue
        except OSError:
            continue
        out.append(e.path)
    return sorted(out, key=lambda x: os.path.basename(x).lower())


# One item of the folder tree.
class DirNode:
    __slots__ = ("path", "name", "parent", "children", "row", "icon")

    def __init__(self, path, parent, name=None):
        self.path, self.parent = path, parent
        self.name = name or os.path.basename(path) or path
        self.children = None          # None: not read yet
        self.row = 0
        self.icon = None


# Folder tree model: at root level the boot volume ("/", named Macintosh HD) and the mounted drives; the active folder's icon is ochre.
class DirTreeModel(QAbstractItemModel):
    """Folder tree read lazily (on expand). Root level: "/" and the drives under /Volumes."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.active = ""
        self._ochre = {}
        self._icons = QFileIconProvider()
        self.watcher = QFileSystemWatcher(self)
        self.watcher.directoryChanged.connect(self._dir_changed)
        self.roots = [DirNode("/", None, boot_volume_name())]
        self.roots += [DirNode(v, None) for v in mounted_volumes()]
        self._renumber(self.roots)
        if os.path.isdir("/Volumes"):
            self.watcher.addPath("/Volumes")       # drive mounted/unmounted

    @staticmethod
    def _renumber(nodes):
        for i, n in enumerate(nodes):
            n.row = i

    def _node(self, index):
        return index.internalPointer() if index.isValid() else None

    def _kids(self, node):
        return self.roots if node is None else (node.children or [])

    def _index_of(self, node):
        return self.createIndex(node.row, 0, node) if node is not None else QModelIndex()

    # --- QAbstractItemModel ---
    def index(self, row, column, parent=QModelIndex()):
        kids = self._kids(self._node(parent))
        if column != 0 or not 0 <= row < len(kids):
            return QModelIndex()
        return self.createIndex(row, 0, kids[row])

    def parent(self, index=None):
        if index is None:                       # QObject.parent()
            return QObject.parent(self)
        node = self._node(index)
        if node is None or node.parent is None:
            return QModelIndex()
        return self._index_of(node.parent)

    def rowCount(self, parent=QModelIndex()):
        if parent.column() > 0:
            return 0
        return len(self._kids(self._node(parent)))

    def columnCount(self, parent=QModelIndex()):
        return 1

    def hasChildren(self, parent=QModelIndex()):
        node = self._node(parent)
        return True if node is None or node.children is None else bool(node.children)

    def canFetchMore(self, parent):
        node = self._node(parent)
        return node is not None and node.children is None

    def fetchMore(self, parent):
        node = self._node(parent)
        if node is not None and node.children is None:
            self._load(node, parent)

    def flags(self, index):
        return Qt.ItemIsEnabled | Qt.ItemIsSelectable if index.isValid() else Qt.NoItemFlags

    def data(self, index, role=Qt.DisplayRole):
        node = self._node(index)
        if node is None:
            return None
        if role == Qt.DisplayRole:
            return node.name
        if role == Qt.ToolTipRole:
            return node.path
        if role == Qt.DecorationRole:
            if node.icon is None:
                node.icon = (drive_icon(node.path, self._icons) if node.parent is None
                             else self._icons.icon(QFileInfo(node.path)))
            if self.active and node.path == self.active:
                if node.path not in self._ochre:
                    self._ochre[node.path] = ochre_icon(node.icon)
                return self._ochre[node.path]
            return node.icon
        return None

    # --- loading and refreshing ---
    def _load(self, node, parent_index):
        paths = tree_subdirs(node.path)
        node.children = []
        if paths:
            self.beginInsertRows(parent_index, 0, len(paths) - 1)
            node.children = [DirNode(p, node) for p in paths]
            self._renumber(node.children)
            self.endInsertRows()
        else:
            self.dataChanged.emit(parent_index, parent_index)   # so the expand arrow disappears
        self.watcher.addPath(node.path)

    def _sync(self, parent_node, new_paths, fixed=0):
        """Sync the list of children with the new path list (the first `fixed` items stay)."""
        kids = self.roots if parent_node is None else parent_node.children
        pidx = self._index_of(parent_node)
        want = set(new_paths)
        for i in range(len(kids) - 1, fixed - 1, -1):          # delete from the back
            if kids[i].path not in want:
                self._unwatch(kids[i])
                self.beginRemoveRows(pidx, i, i)
                del kids[i]
                self.endRemoveRows()
        have = {n.path for n in kids}
        for p in new_paths:                                    # insert at the sorted position
            if p in have:
                continue
            key = os.path.basename(p).lower()
            pos = fixed
            while pos < len(kids) and kids[pos].name.lower() < key:
                pos += 1
            self.beginInsertRows(pidx, pos, pos)
            kids.insert(pos, DirNode(p, parent_node))
            self._renumber(kids)
            self.endInsertRows()
        self._renumber(kids)

    def _unwatch(self, node):
        if node.children is not None:
            self.watcher.removePath(node.path)
            for c in node.children:
                self._unwatch(c)

    def _dir_changed(self, path):
        if path == "/Volumes":
            _mounts["t"] = -1e9
            self._sync(None, mounted_volumes(), fixed=1)
            return
        node = self._find(path)
        if node is not None and node.children is not None:
            self._sync(node, tree_subdirs(node.path))
            if not os.path.isdir(node.path):
                return
            self.watcher.addPath(node.path)        # watching may stop after a delete/rename

    def _find(self, path, load=False):
        """The item for the path (load=True: reading the intermediate folders)."""
        path = os.path.normpath(path) if path else ""
        if not path.startswith("/"):
            return None
        root = self.roots[0]
        for v in self.roots[1:]:                 # the deepest matching drive
            if (path == v.path or path.startswith(v.path + "/")) and len(v.path) > len(root.path):
                root = v
        node = root
        rest = path[len(root.path):].strip("/")
        for part in rest.split("/") if rest else []:
            if node.children is None:
                if not load:
                    return None
                self._load(node, self._index_of(node))
            node = next((c for c in node.children if c.name == part), None)
            if node is None:
                return None
        return node

    # --- path-based helpers used by the main window ---
    def path_index(self, path):
        return self._index_of(self._find(path, load=True)) if path else QModelIndex()

    def filePath(self, index):
        node = self._node(index)
        return node.path if node is not None else ""

    def set_active(self, path):
        old, self.active = self.active, os.path.normpath(path) if path else ""
        self._ochre.clear()
        for pth in (old, self.active):
            node = self._find(pth) if pth else None
            if node is not None:
                i = self._index_of(node)
                self.dataChanged.emit(i, i, [Qt.DecorationRole])


# Help window: the keyboard shortcuts as rounded cards in two columns, with a note at the bottom.
class HelpDialog(QDialog):
    """Keyboard shortcuts, laid out like BeneDisk's Help window."""

    STYLE = """
        QDialog { background: #26272b; }
        QLabel { color: #e6e6e6; background: transparent; }
        #card { background: #1e1f22; border: 1px solid rgba(255,255,255,23); border-radius: 10px; }
        #cardHeader { background: #2e3035; border-top-left-radius: 9px; border-top-right-radius: 9px;
                      font-size: 11px; font-weight: bold; padding: 7px 12px; }
        #separator { background: rgba(255,255,255,23); }
        #keycap { background: #3a3b40; border: 1px solid rgba(255,255,255,23); border-radius: 5px;
                  font-size: 11px; font-weight: 600; padding: 2px 6px; }
        #rowText { font-size: 13px; }
        #note { background: #1e1f22; border: 1px solid rgba(255,255,255,23); border-radius: 10px; }
        #noteIcon { color: #9e9e9e; font-size: 16px; }
        #noteText { color: #b4b4b4; font-size: 11px; }
    """
    # Width of the key column, so the descriptions line up in every card.
    KEY_COLUMN = 180
    # Bare key symbols written out as words, like in BeneDisk's Help.
    KEY_NAMES = {"↩": "Return", "↵": "Return", "⌤": "Enter", "⇥": "Tab", "⇤": "⇧Tab", "⎋": "Esc",
                 "⌦": "Delete", "⌫": "Backspace", "␣": "Space"}

    # Keycap text of a shortcut in native (⌘⇧…) notation: a bare key symbol (and Tab) becomes a word.
    @classmethod
    def key_text(cls, text):
        for symbol, name in cls.KEY_NAMES.items():
            if text == symbol or (symbol == "⇥" and text.endswith(symbol)):
                return text[:-len(symbol)] + name
        return text

    # columns: list of columns; a column is a list of (title, [(keycaps, description), ...]).
    def __init__(self, columns, note, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Help – Keyboard Shortcuts")
        self.setStyleSheet(self.STYLE)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(16)
        row = QHBoxLayout()
        row.setSpacing(16)
        for sections in columns:
            col = QVBoxLayout()
            col.setSpacing(12)
            for title, rows in sections:
                col.addWidget(self.card(title, rows))
            col.addStretch(1)              # a shorter column must not stretch its cards
            row.addLayout(col, 1)
        root.addLayout(row)
        noteCard = QWidget(objectName="note")
        noteCard.setAttribute(Qt.WA_StyledBackground)
        noteRow = QHBoxLayout(noteCard)
        noteRow.setContentsMargins(12, 10, 12, 10)
        noteRow.setSpacing(8)
        noteRow.addWidget(QLabel("ⓘ", objectName="noteIcon"), 0, Qt.AlignVCenter)
        noteRow.addWidget(QLabel(note, objectName="noteText"), 1)
        root.addWidget(noteCard)
        self.setFixedSize(self.sizeHint())

    # A section: a title bar, then one row per shortcut, separated by faint lines.
    def card(self, title, rows):
        card = QWidget(objectName="card")
        card.setAttribute(Qt.WA_StyledBackground)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(1, 1, 1, 5)
        lay.setSpacing(0)
        lay.addWidget(QLabel(title.upper(), objectName="cardHeader"))
        for i, (caps, text) in enumerate(rows):
            if i:
                sep = QWidget(objectName="separator")
                sep.setAttribute(Qt.WA_StyledBackground)
                sep.setFixedHeight(1)
                lay.addWidget(sep)
            line = QWidget()
            line.setFixedHeight(30)
            h = QHBoxLayout(line)
            h.setContentsMargins(12, 0, 12, 0)
            h.setSpacing(10)
            keyBox = QWidget()
            keyBox.setFixedWidth(self.KEY_COLUMN)
            k = QHBoxLayout(keyBox)
            k.setContentsMargins(0, 0, 0, 0)
            k.setSpacing(4)
            for cap in caps:
                keycap = QLabel(cap, objectName="keycap")
                keycap.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)   # never squeezed or stretched
                k.addWidget(keycap, 0, Qt.AlignVCenter)
            k.addStretch(1)
            h.addWidget(keyBox)
            h.addWidget(QLabel(text, objectName="rowText"), 1)
            lay.addWidget(line)
        return card


# Main window: folder tree, thumbnails, preview, toolbar and file operations.
class Main(QMainWindow):
    # Build the main window: panels, actions, menus, toolbar, status bar, open the folder.
    def __init__(self, start, open_file=None):
        super().__init__()
        self.setWindowTitle(APP_NAME)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setWindowFlag(Qt.WindowFullscreenButtonHint, True)   # macOS: the green button gives real full screen
        self.files, self.queue, self.folder = [], [], ""
        self.thumbs = {}               # loaded thumbnails: row -> requested side length
        self.cut_set = set()
        self.viewer = None
        self.viewer_pending = False    # the viewer is waiting for full screen to exit
        # panel state (saved values from the settings)
        self.tree_on = cfg("ui/tree_on", True)      # whether the folder tree panel is visible
        self.list_on = cfg("ui/list_on", True)      # whether the thumbnail panel is visible
        self.sz_v = parse_ints(cfg("ui/sz_v", ""), 2) or [520, 240]    # [folder tree, preview]
        self.sz_h = parse_ints(cfg("ui/sz_h", ""), 2) or [280, 1000]   # [left column, thumbnails]
        self.nd = 0            # number of folders at the start of the thumbnail list
        self.pmax = False      # the preview fills the whole window
        self.pnav_on = False   # whether the navigation bar is visible in full-window preview
        self.preview_path = None
        self.preview_pm0 = QPixmap()
        self.preview_rot = 0
        self.resize(1280, 800)
        g = parse_ints(cfg("ui/win", ""), 4, positive=False)
        if g and g[2] > 300 and g[3] > 200:
            r = QRect(*g)
            if any(sc.availableGeometry().intersects(r) for sc in QApplication.screens()):
                self.setGeometry(r)
            else:
                self.resize(g[2], g[3])
        if cfg("ui/max", False):
            self.setWindowState(self.windowState() | Qt.WindowMaximized)
        self.loader = QTimer(self)
        self.loader.setInterval(0)
        self.loader.timeout.connect(self.load_some)
        self.thumb_update = QTimer(self)      # runs once after scrolling/re-layout
        self.thumb_update.setSingleShot(True)
        self.thumb_update.setInterval(0)
        self.thumb_update.timeout.connect(self.update_thumbs)
        self.folder_watcher = QFileSystemWatcher(self)
        self.folder_watcher.directoryChanged.connect(self.schedule_folder_refresh)
        self.folder_watcher.fileChanged.connect(self.schedule_folder_refresh)
        self.folder_refresh = QTimer(self)
        self.folder_refresh.setSingleShot(True)
        self.folder_refresh.setInterval(250)
        self.folder_refresh.timeout.connect(self.refresh_changed_folder)

        self.expanded = set()          # folders expanded in the folder tree (for rebuilding)
        self.model = self.make_model()
        self.tree = QTreeView()
        self.attach_model()
        self.tree.setHeaderHidden(True)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.tree_menu)
        self.tree.clicked.connect(self.tree.expand)      # a click expands the folder (collapse: with the arrow)
        self.tree.setExpandsOnDoubleClick(False)         # double click must not collapse it
        self.tree.expanded.connect(lambda i: self.expanded.add(self.model.filePath(i)))
        self.tree.collapsed.connect(lambda i: self.expanded.discard(self.model.filePath(i)))
        self.prev = Canvas()
        self.prev.bg = QColor("#18191b")
        self.prev.setMinimumHeight(200)
        self.vsplit = QSplitter(Qt.Vertical)
        self.vsplit.setChildrenCollapsible(False)
        self.vsplit.addWidget(self.tree)
        self.vsplit.addWidget(self.prev)
        self.vsplit.splitterMoved.connect(lambda *_: self.remember())

        self.list = ThumbList()
        self.list.setItemDelegate(ThumbDelegate(self.list))
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setMovement(QListWidget.Static)
        self.list.setSelectionMode(QListWidget.ExtendedSelection)
        self.list.setDragEnabled(True)
        self.list.setAcceptDrops(True)
        self.list.setDropIndicatorShown(True)
        self.list.setDragDropMode(QAbstractItemView.DragOnly)
        self.list.setAcceptDrops(True)
        self.list.setDefaultDropAction(Qt.MoveAction)
        self.list.moveRequested.connect(self.move_to_folder)
        self.list.setSpacing(4)
        self.list.itemSelectionChanged.connect(self.on_sel)
        self.list.itemDoubleClicked.connect(self.activate)
        self.list.openRequested.connect(lambda: self.activate())
        self.list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self.context_menu)
        self.list.resized.connect(self.thumb_update.start)
        self.list.verticalScrollBar().valueChanged.connect(lambda _: self.thumb_update.start())
        self.list.verticalScrollBar().rangeChanged.connect(lambda *_: self.thumb_update.start())
        self.hsplit = QSplitter()
        self.hsplit.setChildrenCollapsible(False)
        self.hsplit.addWidget(self.vsplit)
        self.hsplit.addWidget(self.list)
        self.hsplit.splitterMoved.connect(lambda *_: self.remember())
        self.nav_panel = NavPanel(self.prev, self.step, self.rotate_preview)
        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(0, 0, 0, 0)
        content_layout.setSpacing(0)
        content_layout.addWidget(self.hsplit, 1)
        content_layout.addWidget(self.nav_panel)
        self.setCentralWidget(content)

        self.act = {}
        specs = [
            ("help", "Help", [], self.show_help),
            ("about", f"About {APP_NAME}", [], self.show_about),
            ("about_app", f"About {APP_NAME}", [], self.show_about),
            ("open", "Folder…", [QKeySequence.Open], self.choose_folder),
            ("up", "↑ Up", [], self.go_parent),
            ("view", "Viewer", [QKeySequence("Return"), QKeySequence("Enter")], lambda: self.open_viewer()),
            ("slide", "Slideshow", [QKeySequence("F5")], self.slideshow),
            ("cmp", "Compare", [QKeySequence("Ctrl+K")], self.compare),
            ("edit", "Image Editor", [QKeySequence("Ctrl+E")], self.edit),
            ("rename", "Rename…", [QKeySequence("F2"), QKeySequence("Ctrl+R")], self.rename),
            ("copy", "Copy", [QKeySequence.Copy], lambda: self.copy()),
            ("cut", "Cut", [QKeySequence.Cut], lambda: self.copy(True)),
            ("paste", "Paste", [QKeySequence.Paste], self.paste),
            ("del", "Delete", [QKeySequence("Delete"), QKeySequence("Ctrl+Backspace")], self.delete),
            ("prefs", "Settings", [QKeySequence.Preferences], self.settings),
            ("newwin", "New Window", [QKeySequence.New], lambda: self.new_instance()),
            ("newdir", "New Folder…", [QKeySequence("Ctrl+Shift+N")], lambda: self.new_folder()),
            ("switch", "Switch Between Panels", [QKeySequence("Tab"), QKeySequence("Shift+Tab")],
             lambda: self.switch_panel()),
            ("full", "Full Screen", [QKeySequence("F")], self.toggle_full),
            ("esc", "Restore Preview", [QKeySequence("Escape")], lambda: self.set_pmax(False))]
        for key, text, keys, fn in specs:
            a = QAction(text, self)
            if key == "full":
                a.setCheckable(True)
                a.setChecked(self.isFullScreen())
            a.setShortcuts(keys)
            if key == "view":
                a.setAutoRepeat(False)     # a held Enter must not reopen the viewer it just closed
            # about_app: macOS moves it into the application menu; "about" stays in the Help menu.
            a.setMenuRole(QAction.AboutRole if key == "about_app" else QAction.NoRole)
            a.triggered.connect(lambda _=False, f=fn: f())
            self.act[key] = a
        # toggleable panel actions
        for key, text, seq, fn in [("tree", "Folder Tree", "Ctrl+1", self.toggle_tree),
                                   ("list", "Thumbnails", "Ctrl+2", self.toggle_list),
                                   ("pmax", "Full-Window Preview", "P", self.set_pmax),
                                   ("nav", "Navigation Panel", "W", self.toggle_nav_panel)]:
            a = QAction(text, self)
            a.setCheckable(True)
            a.setShortcut(QKeySequence(seq))
            a.setMenuRole(QAction.NoRole)
            a.triggered.connect(lambda on, f=fn: f(on))
            self.act[key] = a
        self.nav_button = QToolButton()
        self.nav_button.setText(self.act["nav"].text())
        self.nav_button.setCheckable(True)
        self.nav_button.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.nav_button.clicked.connect(self.toggle_nav_panel)
        self.addAction(self.act["esc"])      # ESC: not in any menu, but works in the window
        tb = self.addToolBar("Main")
        tb.setMovable(False)
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        tb.setStyleSheet("QToolButton:checked{background-color:#555}")
        self.act["about"].setIconText("About")      # short label on the toolbar; the menu keeps "About BeneView"
        for k in ("about", "help", "open", "view", "slide", "cmp", "edit", "del", "prefs"):
            tb.addAction(self.act[k])
        tb.addSeparator()
        for k in ("tree", "list", "full", "pmax"):
            tb.addAction(self.act[k])
        self.nav_button_action = tb.addWidget(self.nav_button)
        tb.addAction(self.act["up"])
        mb = self.menuBar()
        for title, keys in (("File", ("open", "newwin", "newdir", "view", "edit", "prefs")),
                            ("Edit", ("copy", "cut", "paste", None, "rename", "del")),
                            ("View", ("tree", "list", "pmax", "nav", "full", "switch", None, "slide", "cmp")),
                            ("Help", ("help", "about", "about_app"))):
            m = mb.addMenu(title)
            for k in keys:
                m.addSeparator() if k is None else m.addAction(self.act[k])

        self.stat = QLabel()
        self.stat.setContentsMargins(10, 0, 0, 0)
        self.statusBar().addWidget(self.stat, 1)
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setRange(80, 300)
        self.slider.setFixedWidth(160)
        self.slider.setValue(cfg("thumb", 150))
        self.slider.valueChanged.connect(self.resize_thumbs)
        self.statusBar().addPermanentWidget(QLabel("Thumbnail:"))
        self.statusBar().addPermanentWidget(self.slider)
        self.apply_thumb_size()

        self.apply_layout()
        self.open_folder(start, select=open_file)
        if open_file:
            QTimer.singleShot(0, lambda: self.open_viewer())

    # --- panel layout ---
    # Remember the current panel sizes.
    def remember(self):
        """Remember the current panel sizes (only if the panel is visible and there is no full-window preview)."""
        if self.pmax:
            return
        v, h = self.vsplit.sizes(), self.hsplit.sizes()
        if self.tree_on and all(x > 0 for x in v):
            self.sz_v = v
        if self.list_on and all(x > 0 for x in h):
            self.sz_h = h

    # Restore the remembered panel sizes.
    def fit_sizes(self):
        if self.pmax:
            return
        if self.tree_on:
            self.vsplit.setSizes(self.sz_v)
        if self.list_on:
            self.hsplit.setSizes(self.sz_h)

    # Update panel visibility and action states.
    def apply_layout(self):
        self.tree.setVisible(self.tree_on and not self.pmax)
        self.list.setVisible(self.list_on and not self.pmax)
        self.nav_panel.setVisible(self.pmax and self.pnav_on)
        for k, v in (("tree", self.tree_on), ("list", self.list_on), ("pmax", self.pmax),
                     ("nav", self.pnav_on)):
            self.act[k].setChecked(v)
        self.act["tree"].setEnabled(not self.pmax)
        self.act["list"].setEnabled(not self.pmax)
        self.act["esc"].setEnabled(self.pmax)
        self.act["switch"].setEnabled(not self.pmax)
        self.act["nav"].setEnabled(self.pmax)
        self.nav_button_action.setVisible(self.pmax)
        self.nav_button.setEnabled(self.pmax)
        self.nav_button.setChecked(self.pnav_on)
        self.fit_sizes()
        QTimer.singleShot(0, self.fit_sizes)      # once more after the newly visible panel has been laid out
        if self.tree_on and not self.pmax:
            QTimer.singleShot(0, lambda: self.tree.scrollTo(self.tree.currentIndex()))

    # Toggle the folder tree panel on/off.
    def toggle_tree(self, on):
        self.remember()
        self.tree_on = on
        self.apply_layout()

    # Toggle the thumbnail panel on/off.
    def toggle_list(self, on):
        self.remember()
        self.list_on = on
        self.apply_layout()

    # Toggle the full-window preview mode on/off.
    def set_pmax(self, on):
        """The preview fills the whole window (on) / returns to its previous size (off)."""
        if on == self.pmax:
            return
        if on:
            self.remember()          # previous sizes for restoring
        self.pmax = on
        self.pnav_on = False
        self.apply_layout()
        self.show_preview()          # higher-resolution preview for the full window
        if on:
            self.setFocus()
        else:
            (self.list if self.list_on else self).setFocus()

    # Toggle the navigation bar on/off in full-window preview.
    def toggle_nav_panel(self, on):
        self.pnav_on = on and self.pmax
        self.apply_layout()

    # Switch focus between the folder tree and the thumbnails (Tab).
    def switch_panel(self):
        """Tab: focus switches between the Folder Tree and Thumbnails panels (only among visible panels)."""
        if self.pmax:
            return
        target = self.list if self.tree.hasFocus() else self.tree
        if (target is self.tree and not self.tree_on) or (target is self.list and not self.list_on):
            target = self.list if self.list_on else (self.tree if self.tree_on else None)
        if target is not None:
            target.setFocus(Qt.TabFocusReason)

    # Toggle full screen.
    def toggle_full(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    # Load the preview of the selected image.
    def show_preview(self):
        rows = self.sel_rows()
        path = self.files[rows[-1]] if rows else None
        if path != self.preview_path:
            self.preview_rot = 0
        self.preview_path = path
        self.preview_pm0 = load_pixmap(path) if path else QPixmap()
        self.render_preview()

    # Draw the preview with the current rotation.
    def render_preview(self):
        self.prev.set_pixmap(self.preview_pm0, rot=self.preview_rot)

    # Rotate the preview by the given angle.
    def rotate_preview(self, angle):
        if self.preview_pm0.isNull():
            return
        self.preview_rot = (self.preview_rot + angle) % 360
        self.render_preview()

    # Move the selection to the previous/next image.
    def step(self, d):
        n = len(self.files)
        if not n:
            return
        rows = self.sel_rows()
        r = max(0, min(n - 1, (rows[-1] if rows else -1) + d))
        self.list.clearSelection()
        self.list.setCurrentRow(self.nd + r)

    # Update the state of the full screen button.
    def changeEvent(self, e):
        if e.type() == QEvent.WindowStateChange:
            now = self.isFullScreen()
            if hasattr(self, "act") and "full" in self.act:
                self.act["full"].setChecked(now)
        super().changeEvent(e)

    # In full-window preview, the arrow keys/Space/Backspace page through images.
    def keyPressEvent(self, e):
        k = e.key()
        if self.pmax and k in (Qt.Key_Left, Qt.Key_Up, Qt.Key_PageUp, Qt.Key_Backspace):
            self.step(-1)
        elif self.pmax and k in (Qt.Key_Right, Qt.Key_Down, Qt.Key_PageDown, Qt.Key_Space):
            self.step(1)
        else:
            super().keyPressEvent(e)

    # On exit, save panel sizes, window geometry and state.
    def closeEvent(self, e):
        self.remember()
        S.setValue("ui/tree_on", self.tree_on)
        S.setValue("ui/list_on", self.list_on)
        S.setValue("ui/sz_v", ",".join(map(str, self.sz_v)))
        S.setValue("ui/sz_h", ",".join(map(str, self.sz_h)))
        away = self.isMaximized() or self.isFullScreen()
        g = self.normalGeometry() if away else self.geometry()
        if g.width() > 0 and g.height() > 0:
            S.setValue("ui/win", f"{g.x()},{g.y()},{g.width()},{g.height()}")
        S.setValue("ui/max", self.isMaximized() and not self.isFullScreen())
        S.sync()
        super().closeEvent(e)

    # --- folder and thumbnails ---
    # Apply the thumbnail size to the icons and the grid.
    def apply_thumb_size(self):
        t = self.slider.value()
        self.list.setIconSize(QSize(t, t))
        self.list.setGridSize(QSize(t + 24, t + 34))
        for i in range(self.list.count()):
            self.list.item(i).setSizeHint(QSize(t + 24, t + 34))

    # When the slider changes, save the size and regenerate the thumbnails.
    def resize_thumbs(self):
        S.setValue("thumb", self.slider.value())
        self.apply_thumb_size()
        self.thumb_update.start()

    # Open the folder chooser dialog.
    def choose_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Open Folder", self.folder or str(Path.home()))
        if d:
            self.open_folder(d)

    # Go to the parent folder.
    def go_parent(self):
        current = os.path.abspath(self.folder)
        parent = os.path.dirname(current)
        if parent != current:
            self.open_folder(parent)

    # Create a new folder tree model (folders only; at root level "/" and the drives).
    def make_model(self):
        return DirTreeModel(self)

    # Attach the model to the folder tree, watch for folder changes.
    def attach_model(self):
        self.tree.setModel(self.model)
        self.tree.selectionModel().currentChanged.connect(lambda cur, _: self.open_folder(self.model.filePath(cur)))

    # Rebuild the folder tree from disk, keeping expanded folders.
    def refresh_tree(self, reveal=None):
        """Re-read the folder tree from disk (the macOS file watcher does not always report), keeping expanded folders."""
        keep = sorted((x for x in self.expanded if os.path.isdir(x)), key=lambda x: x.count("/"))
        if reveal and os.path.isdir(reveal):
            keep.append(reveal)
        self.expanded = set()
        old = self.model
        self.model = self.make_model()
        self.attach_model()
        old.deleteLater()
        for path in keep:
            self.tree.expand(self.model.path_index(path))
        if self.folder:
            sm = self.tree.selectionModel()
            sm.blockSignals(True)
            idx = self.model.path_index(self.folder)
            self.tree.setCurrentIndex(idx)
            self.tree.scrollTo(idx)
            sm.blockSignals(False)
            self.model.set_active(self.folder)

    # Full refresh after a file operation (folder tree and thumbnails).
    def reload(self, select=None):
        """After a file operation: refresh the folder tree and thumbnails."""
        self.refresh_tree()
        self.open_folder(self.folder, select=select)

    # Fingerprint of the folder contents for detecting changes.
    def listing_signature(self, files, dirs):
        image_state = []
        for path in files:
            try:
                stat = os.stat(path)
                image_state.append((path, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns))
            except OSError:
                image_state.append((path, None))
        return tuple(dirs), tuple(image_state)

    # Open a folder: build the list, watch files, load thumbnails.
    def open_folder(self, path, select=None):
        if not os.path.isdir(path):
            return
        self.folder = path
        self.act["up"].setEnabled(os.path.dirname(os.path.abspath(path)) != os.path.abspath(path))
        S.setValue("last", path)
        self.list.blockSignals(True)
        self.list.clear()
        self.queue, self.thumbs = [], {}
        self.list.blockSignals(False)
        self.files = images_in(path)
        dirs = dirs_in(path)
        self._folder_signature = self.listing_signature(self.files, dirs)
        watched = self.folder_watcher.directories() + self.folder_watcher.files()
        if watched:
            self.folder_watcher.removePaths(watched)
        failed_watches = self.folder_watcher.addPaths([path, *self.files])
        if failed_watches:
            self.statusBar().showMessage("Could not watch some files for changes.", 5000)
        self.nd = len(dirs)
        folder_icon = QFileIconProvider().icon(QFileIconProvider.Folder)
        for d in dirs:                      # subfolders first
            it = QListWidgetItem(folder_icon, os.path.basename(d))
            it.setData(Qt.UserRole, d)
            it.setSizeHint(self.list.gridSize())
            self.list.addItem(it)
        for f in self.files:
            it = QListWidgetItem(os.path.basename(f))
            it.setData(Qt.UserRole, f)
            it.setSizeHint(self.list.gridSize())
            self.list.addItem(it)
        self.thumb_update.start()
        self.setWindowTitle(f"{APP_NAME} — {path}")
        sm = self.tree.selectionModel()
        sm.blockSignals(True)
        idx = self.model.path_index(path)
        self.tree.setCurrentIndex(idx)
        self.tree.scrollTo(idx)
        sm.blockSignals(False)
        self.model.set_active(path)
        if select in self.files:
            self.list.setCurrentRow(self.nd + self.files.index(select))
        elif select in dirs:
            self.list.setCurrentRow(dirs.index(select))
        self.on_sel()

    # Schedule a delayed refresh on a file system change.
    def schedule_folder_refresh(self, _path):
        self.folder_refresh.start()

    # Re-read the folder if its contents actually changed.
    def refresh_changed_folder(self):
        if not os.path.isdir(self.folder):
            return
        signature = self.listing_signature(images_in(self.folder), dirs_in(self.folder))
        if signature == self._folder_signature:
            return
        current = self.list.currentItem()
        selected = current.data(Qt.UserRole) if current else None
        self.preview_path = None
        self.open_folder(self.folder, select=selected)

    # Range of image rows covering the visible area (with a margin of `screens` screen heights above and below).
    def rows_near(self, screens):
        h = self.list.viewport().height()
        rows = range(self.nd, self.list.count())
        rect = lambda r: self.list.visualItemRect(self.list.item(r))
        first = bisect.bisect_left(rows, -screens * h, key=lambda r: rect(r).bottom())
        last = bisect.bisect_right(rows, (1 + screens) * h, key=lambda r: rect(r).top())
        return rows[first:last]

    # Queue the thumbnails near the visible area, release the distant ones.
    def update_thumbs(self):
        keep = self.rows_near(3)
        for r in [r for r in self.thumbs if r not in keep]:
            del self.thumbs[r]
            self.list.item(r).setIcon(QIcon())
        side = self.slider.value() * 2
        visible = self.rows_near(0)
        self.queue = [r for r in self.rows_near(1) if self.thumbs.get(r) != side]
        self.queue.sort(key=lambda r: r not in visible)      # the actually visible ones first
        if self.queue:
            self.loader.start()

    # Load thumbnails in small batches to keep the UI responsive.
    def load_some(self):
        for _ in range(4):
            if not self.queue:
                self.loader.stop()
                return
            row = self.queue.pop(0)
            it = self.list.item(row)
            if it is None:
                continue
            side = self.slider.value() * 2
            self.thumbs[row] = side
            img = read_image(it.data(Qt.UserRole), side)
            if not img.isNull():
                it.setIcon(QIcon(QPixmap.fromImage(img)))

    # --- selection ---
    # Indexes of the selected images (folders skipped).
    def sel_rows(self):
        """Indexes of the selected images in the self.files list (folders are skipped)."""
        return sorted(r - self.nd for r in (self.list.row(i) for i in self.list.selectedItems())
                      if self.nd <= r < self.nd + len(self.files))

    # Paths of the selected items, in order.
    def sel_paths(self):
        return [item.data(Qt.UserRole)
                for item in sorted(self.list.selectedItems(), key=self.list.row)]

    # On selection change, enable actions, refresh the preview and status bar.
    def on_sel(self):
        rows = self.sel_rows()
        selected = self.list.selectedItems()
        folder_selected = len(selected) == 1 and self.list.row(selected[0]) < self.nd
        self.nav_panel.set_position(rows[-1] if rows else None, len(self.files))
        self.act["del"].setEnabled(bool(selected))
        self.act["edit"].setEnabled(bool(rows))
        for k in ("copy", "cut"):
            self.act[k].setEnabled(bool(selected))
        self.act["rename"].setEnabled(bool(rows) or folder_selected)
        if rows:
            p = self.files[rows[-1]]
            if p != self.preview_path:
                self.preview_path = p
                self.preview_rot = 0
                self.preview_pm0 = load_pixmap(p)
            self.render_preview()
            sz = image_size(p)
            extra = f" · {os.path.basename(p)} · {sz.width()}×{sz.height()} · {os.path.getsize(p) / 1048576:.1f} MB" if len(rows) == 1 else ""
        else:
            self.preview_path = None
            self.preview_pm0 = QPixmap()
            self.preview_rot = 0
            self.render_preview()
            extra = ""
        dirs = f" · {self.nd} folder{'s' if self.nd != 1 else ''}" if self.nd else ""
        n = len(self.files)
        self.stat.setText(f"{n} image{'s' if n != 1 else ''}{dirs} · {len(rows)} selected{extra}")

    # --- actions ---
    # Open the full-screen viewer at the selected image.
    def open_viewer(self, slideshow=False):
        """Open the viewer; if the main window is full screen, first switch back to windowed mode."""
        if not self.files or self.viewer_pending:
            return
        if self.isFullScreen() and cfg("fs", True):
            # macOS animates the exit and Qt does not report its end; no new full screen can be opened meanwhile.
            self.viewer_pending = True
            self.showNormal()
            QTimer.singleShot(FS_EXIT_MS, lambda: self.open_pending_viewer(slideshow))
            return
        rows = self.sel_rows()
        row = rows[0] if rows else 0
        v = Viewer(self.files[:], row, None, slideshow)
        v.closed.connect(self.on_viewer_closed)
        self.viewer = v

    # Open the pending viewer after full screen has been exited.
    def open_pending_viewer(self, slideshow):
        self.viewer_pending = False
        self.open_viewer(slideshow)

    # Double click/Enter: enter a folder, open the viewer for an image.
    def activate(self, item=None):
        """Double click / Enter: enter a folder; for an image, open the viewer."""
        it = item or self.list.currentItem()
        if it is not None and self.list.row(it) < self.nd:
            path = it.data(Qt.UserRole)
            QTimer.singleShot(0, lambda: self.open_folder(path))   # return from the signal before the list is cleared
        else:
            self.open_viewer()

    # After the viewer closes, the selection moves to the last image shown.
    def on_viewer_closed(self, i):
        self.viewer = None
        self.raise_()
        self.activateWindow()
        if 0 <= i < len(self.files):
            self.list.clearSelection()
            self.list.setCurrentRow(self.nd + i)
        self.list.setFocus()

    # Ask for the slideshow settings, then start it.
    def slideshow(self):
        if self.files and SlideSettings(self).exec():
            self.open_viewer(True)

    # Compare two selected images.
    def compare(self):
        rows = self.sel_rows()
        if len(rows) < 2:
            QMessageBox.information(self, "Compare", "Select two images (Cmd+click).")
            return
        Compare(self.files[rows[0]], self.files[rows[1]], self).showMaximized()

    # Open the selected image in the editor.
    def edit(self):
        rows = self.sel_rows()
        if not rows:
            return
        try:
            ed = Editor(self.files[rows[0]], self)
        except Exception as ex:
            QMessageBox.critical(self, "Error", f"The image could not be opened for editing:\n{ex}")
            return
        ed.saved.connect(lambda p: (setattr(self, 'folder', os.path.dirname(p)), self.reload(select=p)))
        ed.exec()
        ed.release()

    # The item that becomes active after a deletion.
    @staticmethod
    def next_after_delete(order, deleted, images_only):
        """The first remaining item after the last deleted one; if there is none, the nearest one before it.
        After deleting images only an image can follow, so a repeated Delete never lands on a folder."""
        last = max((i for i, p in enumerate(order) if p in deleted), default=-1)
        for path in order[last + 1:] + order[:last + 1][::-1]:
            if path not in deleted and not (images_only and os.path.isdir(path)):
                return path
        return None

    # Move the selected images and folders to the Trash after confirmation.
    def delete(self):
        paths = self.sel_paths()
        if not paths:
            return
        folders = sum(os.path.isdir(p) for p in paths)
        files = len(paths) - folders
        if folders and files:
            text = f"Move {files} file{'s' if files != 1 else ''} and {folders} folder{'s' if folders != 1 else ''} to the Trash?"
        elif folders:
            text = f"Move {folders} folder{'s' if folders != 1 else ''} to the Trash?"
        else:
            text = f"Move {files} file{'s' if files != 1 else ''} to the Trash?"
        if QMessageBox.question(self, "Delete", text) != QMessageBox.Yes:
            return

        order = [self.list.item(r).data(Qt.UserRole) for r in range(self.list.count())]
        failed, deleted = [], set()
        for path in paths:
            if trash(path):
                deleted.add(path)
            else:
                failed.append(os.path.basename(path))

        # If the current folder or one of its subfolders was deleted, go to the deleted
        # folder's parent so the active view does not stay invalid.
        for path in paths:
            try:
                if os.path.commonpath((os.path.abspath(self.folder), os.path.abspath(path))) == os.path.abspath(path):
                    parent = os.path.dirname(os.path.abspath(path))
                    if os.path.isdir(parent):
                        self.folder = parent
            except ValueError:
                pass
        self.reload(select=self.next_after_delete(order, deleted, images_only=files > 0) if deleted else paths[0])
        if failed:
            QMessageBox.warning(self, "Delete", "Could not move to the Trash:\n" + "\n".join(failed))

    # Rename an image (or several images, numbered); for a folder, rename the folder.
    def rename(self):
        selected = self.list.selectedItems()
        if len(selected) == 1 and self.list.row(selected[0]) < self.nd:
            self.rename_folder(selected[0].data(Qt.UserRole))
            return
        rows = self.sel_rows()
        if not rows:
            return
        paths = [self.files[r] for r in rows]
        bad = lambda n: "/" in n or n.startswith(".")
        if len(paths) == 1:
            old = os.path.basename(paths[0])
            name, ok = QInputDialog.getText(self, "Rename", "New file name:", QLineEdit.Normal, old)
            name = name.strip()
            if not ok or not name or name == old:
                return
            if bad(name):
                QMessageBox.warning(self, "Rename", "The name cannot contain “/” or start with a period.")
                return
            if not os.path.splitext(name)[1]:
                name += os.path.splitext(old)[1]
            targets = [os.path.join(self.folder, name)]
            clash = [t for t in targets if os.path.exists(t) and not os.path.samefile(t, paths[0])]
        else:
            base, ok = QInputDialog.getText(self, "Rename", f"Common name for {len(paths)} files (a number will be appended):",
                                            QLineEdit.Normal, "")
            base = base.strip()
            if not ok or not base:
                return
            if bad(base):
                QMessageBox.warning(self, "Rename", "The name cannot contain “/” or start with a period.")
                return
            w = len(str(len(paths)))
            targets = [os.path.join(self.folder, f"{base}_{i + 1:0{w}d}{os.path.splitext(p)[1]}")
                       for i, p in enumerate(paths)]
            clash = [t for t in targets if os.path.exists(t)]
        if clash:
            QMessageBox.warning(self, "Rename", "A file with this name already exists:\n" +
                                "\n".join(os.path.basename(t) for t in clash))
            return
        try:
            for p, t in zip(paths, targets):
                os.rename(p, t)
        except OSError as ex:
            QMessageBox.critical(self, "Rename", str(ex))
        self.cut_set = set()
        self.reload(select=targets[0])
        for t in targets:
            if t in self.files:
                self.list.item(self.nd + self.files.index(t)).setSelected(True)

    # Rename a folder with checks, updating the view's paths.
    def rename_folder(self, path):
        if not os.path.isdir(path):
            return
        old = os.path.basename(path)
        name, ok = QInputDialog.getText(self, "Rename Folder", "New folder name:",
                                        QLineEdit.Normal, old)
        name = name.strip()
        if not ok or not name or name == old:
            return
        if "/" in name or name.startswith("."):
            QMessageBox.warning(self, "Rename Folder",
                                "The name cannot contain “/” or start with a period.")
            return
        target = os.path.join(os.path.dirname(path), name)
        if os.path.exists(target):
            QMessageBox.warning(self, "Rename Folder", "A file or folder with this name already exists.")
            return

        # Map a path to the renamed folder's new location.
        def moved(p):
            if p:
                try:
                    if os.path.commonpath((os.path.abspath(p), os.path.abspath(path))) == os.path.abspath(path):
                        relative = os.path.relpath(p, path)
                        return target if relative == os.curdir else os.path.join(target, relative)
                except ValueError:
                    pass
            return p

        selected = self.list.currentItem()
        selected_path = selected.data(Qt.UserRole) if selected and self.list.row(selected) >= self.nd else None
        try:
            os.rename(path, target)
        except OSError as ex:
            QMessageBox.critical(self, "Rename Folder", str(ex))
            return
        self.folder = moved(self.folder)
        self.expanded = {moved(p) for p in self.expanded}
        self.refresh_tree(reveal=os.path.dirname(target))
        self.open_folder(self.folder, select=moved(selected_path))
        if os.path.dirname(target) == self.folder:
            dirs = dirs_in(self.folder)
            if target in dirs:
                self.list.setCurrentRow(dirs.index(target))

    # Move a folder to the Trash from the folder tree's context menu.
    def delete_folder(self, path):
        if not os.path.isdir(path):
            return
        name = os.path.basename(path)
        if QMessageBox.question(self, "Delete Folder",
                                f"Move the folder “{name}” to the Trash?") != QMessageBox.Yes:
            return
        if not trash(path):
            QMessageBox.warning(self, "Delete Folder",
                                f"Could not move to the Trash:\n{name}")
            return

        try:
            if os.path.commonpath((os.path.abspath(self.folder), os.path.abspath(path))) == os.path.abspath(path):
                parent = os.path.dirname(os.path.abspath(path))
                if os.path.isdir(parent):
                    self.folder = parent
        except ValueError:
            pass
        self.reload()

    # Copy/cut the selected items to the clipboard.
    def copy(self, cut=False):
        paths = self.sel_paths()
        if not paths:
            return
        md = QMimeData()
        if not cut and len(paths) == 1 and os.path.isfile(paths[0]):
            image = read_image(paths[0])
            if image.isNull():
                QMessageBox.warning(self, "Copy", "Could not read the image contents.")
            else:
                md.setImageData(image)
        md.setUrls([QUrl.fromLocalFile(p) for p in paths])
        QApplication.clipboard().setMimeData(md)
        self.cut_set = set(paths) if cut else set()
        for i in range(self.list.count()):
            self.list.item(i).setData(Qt.ForegroundRole, None)
        if cut:
            for item in self.list.selectedItems():
                item.setForeground(QBrush(QColor("#777777")))
        self.statusBar().showMessage(f"{len(paths)} item{'s' if len(paths) != 1 else ''} {'cut' if cut else 'copied'}", 3000)

    # Paste the clipboard contents into the current folder (copy or move).
    def paste(self):
        srcs = []
        for url in QApplication.clipboard().mimeData().urls():
            if not url.isLocalFile():
                continue
            src = url.toLocalFile()
            if os.path.isfile(src) or os.path.isdir(src):
                srcs.append(src)
        if not srcs or not self.folder:
            return
        move = bool(self.cut_set) and set(srcs) == self.cut_set
        destination = os.path.realpath(self.folder)
        for src in srcs:
            if not os.path.isdir(src):
                continue
            source = os.path.realpath(src)
            try:
                is_descendant = os.path.commonpath((destination, source)) == source
            except ValueError:
                is_descendant = False
            if is_descendant:
                QMessageBox.warning(self, "Paste",
                                    "A folder cannot be copied into itself or one of its subfolders.")
                return
        last = None
        try:
            for src in srcs:
                if move and os.path.dirname(os.path.realpath(src)) == destination:
                    continue
                dst = unique_path(os.path.join(self.folder, os.path.basename(src)))
                if move:
                    shutil.move(src, dst)
                elif os.path.isdir(src):
                    shutil.copytree(src, dst)
                else:
                    shutil.copy2(src, dst)
                last = dst
        except OSError as ex:
            QMessageBox.critical(self, "Paste", str(ex))
        if move:
            self.cut_set = set()
        self.reload(select=last)

    # Move files or folders into the subfolder targeted in the grid.
    def move_to_folder(self, paths, destination):
        if not os.path.isdir(destination):
            return
        destination_real = os.path.realpath(destination)
        active_real = os.path.realpath(self.folder)
        moved = []
        failed = []
        for source in paths:
            if not (os.path.isfile(source) or os.path.isdir(source)):
                failed.append(os.path.basename(source))
                continue
            source_real = os.path.realpath(source)
            try:
                if os.path.isdir(source) and os.path.commonpath((destination_real, source_real)) == source_real:
                    failed.append(os.path.basename(source))
                    continue
                if os.path.commonpath((active_real, source_real)) == source_real:
                    failed.append(os.path.basename(source))
                    continue
            except ValueError:
                failed.append(os.path.basename(source))
                continue
            if os.path.dirname(source_real) == destination_real:
                continue
            target = unique_path(os.path.join(destination, os.path.basename(source)))
            try:
                shutil.move(source, target)
            except OSError:
                failed.append(os.path.basename(source))
                continue
            moved.append(source)

        if moved:
            self.cut_set.difference_update(moved)
            self.reload()
            self.statusBar().showMessage(f"{len(moved)} item{'s' if len(moved) != 1 else ''} moved to: {destination}", 5000)
        if failed:
            QMessageBox.warning(self, "Move",
                                "Could not move:\n" + "\n".join(failed))

    # Context menu on the thumbnails.
    def context_menu(self, pos):
        it = self.list.itemAt(pos)
        if it is not None and not it.isSelected():
            self.list.clearSelection()
            it.setSelected(True)
            self.list.setCurrentItem(it)
        m = QMenu(self)
        for k in ("view", "edit", None, "copy", "cut", "paste", None, "rename", "del", None, "newdir"):
            m.addSeparator() if k is None else m.addAction(self.act[k])
        m.exec(self.list.viewport().mapToGlobal(pos))

    # Open a folder/image on external request, replacing the open viewer.
    def open_path(self, path):
        """External open request (another instance, Finder): switch to the folder, and for an image show it too."""
        path = os.path.abspath(path)
        if self.viewer is not None:                       # replace the open viewer
            v, self.viewer = self.viewer, None
            try:
                v.closed.disconnect(self.on_viewer_closed)
            except Exception:
                pass
            v.close()
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        if os.path.isfile(path):
            self.open_folder(os.path.dirname(path), select=path)
            if path in self.files:
                self.open_viewer()
        elif os.path.isdir(path):
            self.open_folder(path)

    # Start a new, separate BeneView instance with the current folder.
    def new_instance(self):
        """Start a new, separate BeneView instance with the current folder."""
        args = [self.folder] if self.folder else []
        if getattr(sys, "frozen", False):          # running as a bundled (.app) app
            cmd = [sys.executable, "--new"] + args
        else:
            cmd = [sys.executable, os.path.abspath(__file__), "--new"] + args
        try:
            subprocess.Popen(cmd, start_new_session=True)
        except OSError as ex:
            QMessageBox.critical(self, "New Window", str(ex))

    # Create a new folder, asking for the name and validating it.
    def new_folder(self, base=None):
        base = base or self.folder
        if not base or not os.path.isdir(base):
            return
        name, ok = QInputDialog.getText(self, "New Folder", f"Folder name (in {os.path.basename(base) or base}):",
                                        QLineEdit.Normal, "New Folder")
        name = name.strip()
        if not ok or not name:
            return
        if "/" in name or name.startswith("."):
            QMessageBox.warning(self, "New Folder", "The name cannot contain “/” or start with a period.")
            return
        target = os.path.join(base, name)
        if os.path.exists(target):
            QMessageBox.warning(self, "New Folder", "A file or folder with this name already exists.")
            return
        try:
            os.mkdir(target)
        except OSError as ex:
            QMessageBox.critical(self, "New Folder", str(ex))
            return
        self.refresh_tree(reveal=base)
        self.statusBar().showMessage(f"Folder created: {target}", 5000)

    # Context menu on the folder tree (rename, new folder).
    def tree_menu(self, pos):
        idx = self.tree.indexAt(pos)
        base = self.model.filePath(idx) if idx.isValid() else self.folder
        m = QMenu(self)
        if idx.isValid():
            m.addAction("Rename Folder…", lambda: self.rename_folder(base))
            m.addAction("Delete Folder…", lambda: self.delete_folder(base))
        m.addAction("New Folder…").triggered.connect(lambda: self.new_folder(base))
        m.exec(self.tree.viewport().mapToGlobal(pos))

    # Help window with the keyboard shortcuts, grouped into cards (same look as BeneDisk's Help).
    def show_help(self):
        # The current shortcuts of the given actions, as keycap texts.
        def keys(*names):
            return [HelpDialog.key_text(sequence.toString(QKeySequence.NativeText))
                    for name in names for sequence in self.act[name].shortcuts()]
        columns = [
            [
                ("Browsing", [
                    (keys("open"), "Open folder"),
                    (keys("view"), "Open viewer"),
                    (keys("switch"), "Switch between panels"),
                    (keys("newwin"), "New window"),
                    (keys("prefs"), "Settings"),
                ]),
                ("View", [
                    (keys("slide"), "Slideshow"),
                    (keys("cmp"), "Compare"),
                    (keys("full"), "Full screen"),
                    (keys("tree", "list"), "Folder tree / thumbnails"),
                    (keys("pmax"), "Full-window preview"),
                    (keys("nav"), "Navigation panel"),
                    (keys("esc"), "Restore preview"),
                ]),
            ],
            [
                ("Files", [
                    (keys("rename"), "Rename"),
                    (keys("cut", "copy", "paste"), "Cut / copy / paste"),
                    (keys("del"), "Delete"),
                    (keys("newdir"), "New folder"),
                    (keys("edit"), "Image editor"),
                ]),
                ("Viewer", [
                    (["←", "↑", "PgUp", "⌫"], "Previous image"),
                    (["→", "↓", "PgDn", "Space"], "Next image"),
                    (["+", "=", "−"], "Zoom in / zoom out"),
                    (["0", "1"], "Fit / 100%"),
                    (["R", "⇧R"], "Rotate right / left"),
                    (["S"], "Slideshow"),
                    (["F"], "Full screen"),
                    (["W"], "Navigation panel"),
                    (["Esc", "Enter"], "Close viewer"),
                ]),
            ],
        ]
        note = ("Click a thumbnail to show its preview; press Enter or double-click to open the Viewer.\n"
                "In the full-window preview the arrow keys also page through the images.")
        HelpDialog(columns, note, self).exec()

    # About window: the application's name, version and author.
    def show_about(self):
        QMessageBox.about(
            self, f"About {APP_NAME}",
            f"<h2>{APP_NAME}</h2>"
            f"<p>Version {APP_VERSION}</p>"
            f"<p>Image viewer for macOS</p>"
            f"<p>© {escape(APP_AUTHOR)}</p>")

    # Open the settings window.
    def settings(self):
        Settings(self).exec()


# Apply a dark Fusion palette to the application.
def dark(app):
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Dark)   # the native title bar is dark too, regardless of the system theme
    p = QPalette()
    for role, col in [(QPalette.Window, "#26272b"), (QPalette.WindowText, "#e6e6e6"),
                      (QPalette.Base, "#1e1f22"), (QPalette.AlternateBase, "#26272b"),
                      (QPalette.Text, "#e6e6e6"), (QPalette.Button, "#3a3b40"),
                      (QPalette.ButtonText, "#e6e6e6"), (QPalette.Highlight, "#2f4f86"),
                      (QPalette.HighlightedText, "#ffffff"), (QPalette.ToolTipBase, "#26272b"),
                      (QPalette.ToolTipText, "#e6e6e6")]:
        p.setColor(role, QColor(col))
    app.setPalette(p)


# Write an unhandled exception to stderr and show it in an error window.
def show_error(t, v, tb):
    import traceback
    msg = "".join(traceback.format_exception(t, v, tb))
    sys.stderr.write(msg)
    try:
        QMessageBox.critical(None, f"{APP_NAME} Error", msg[-1500:])
    except Exception:
        pass


# Old SVG icon design (not currently used by the program).
ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024" width="1024" height="1024" role="img" aria-label="macOS image viewer icon – Cyberpunk Neon dark variant">
  <defs>
    
    <linearGradient id="cyberBgGrad" x1="8%" y1="6%" x2="92%" y2="94%">
      <stop offset="0%" stop-color="#090D16" />
      <stop offset="52%" stop-color="#111026" />
      <stop offset="100%" stop-color="#07131E" />
    </linearGradient>

    
    <radialGradient id="cyberAmbientGlow" cx="24%" cy="20%" r="68%">
      <stop offset="0%" stop-color="#FF2A85" stop-opacity="0.24" />
      <stop offset="50%" stop-color="#00F0FF" stop-opacity="0.12" />
      <stop offset="100%" stop-color="#090D16" stop-opacity="0" />
    </radialGradient>

    
    <linearGradient id="cyberPaneGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#182238" stop-opacity="0.78" />
      <stop offset="55%" stop-color="#11182C" stop-opacity="0.68" />
      <stop offset="100%" stop-color="#1D1333" stop-opacity="0.82" />
    </linearGradient>

    
    <linearGradient id="cyberPaneStroke" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#00F0FF" stop-opacity="0.95" />
      <stop offset="50%" stop-color="#A855F7" stop-opacity="0.55" />
      <stop offset="100%" stop-color="#FF2A85" stop-opacity="0.9" />
    </linearGradient>

    
    <radialGradient id="cyberLensGrad" cx="35%" cy="30%" r="70%">
      <stop offset="0%" stop-color="#00F0FF" stop-opacity="0.28" />
      <stop offset="68%" stop-color="#0F172A" stop-opacity="0.72" />
      <stop offset="100%" stop-color="#FF2A85" stop-opacity="0.22" />
    </radialGradient>

    
    <linearGradient id="cyberLensRing" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#00F0FF" />
      <stop offset="55%" stop-color="#38BDF8" />
      <stop offset="100%" stop-color="#FF2A85" />
    </linearGradient>

    
    <linearGradient id="cyberSkyGrad" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#090B1A" />
      <stop offset="55%" stop-color="#1E1035" />
      <stop offset="100%" stop-color="#3B124C" />
    </linearGradient>

    
    <linearGradient id="cyberSunGrad" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#FFE600" />
      <stop offset="55%" stop-color="#FF2A85" />
      <stop offset="100%" stop-color="#9333EA" />
    </linearGradient>

    
    <linearGradient id="cyberMountainBack" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#00F0FF" />
      <stop offset="100%" stop-color="#0284C7" />
    </linearGradient>

    
    <linearGradient id="cyberMountainFront" x1="0%" y1="0%" x2="0%" y2="100%">
      <stop offset="0%" stop-color="#FF2A85" />
      <stop offset="100%" stop-color="#6D28D9" />
    </linearGradient>

    
    <linearGradient id="cyberBeamGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#00F0FF" stop-opacity="0.22" />
      <stop offset="100%" stop-color="#FF2A85" stop-opacity="0.03" />
    </linearGradient>

    
    <filter id="neonCyanGlow" x="-30%" y="-30%" width="160%" height="160%">
      <feDropShadow dx="0" dy="0" stdDeviation="10" flood-color="#00F0FF" flood-opacity="0.65" />
    </filter>

    <filter id="neonPinkGlow" x="-30%" y="-30%" width="160%" height="160%">
      <feDropShadow dx="0" dy="0" stdDeviation="12" flood-color="#FF2A85" flood-opacity="0.65" />
    </filter>

    <filter id="cyberPaneShadow" x="-20%" y="-20%" width="140%" height="145%">
      <feDropShadow dx="0" dy="22" stdDeviation="26" flood-color="#000000" flood-opacity="0.65" />
    </filter>

    
    <clipPath id="squircleClipCyber">
      <rect x="112" y="112" width="800" height="800" rx="184" ry="184" />
    </clipPath>

    
    <clipPath id="miniPhotoClipCyber">
      <rect x="348" y="346" width="328" height="236" rx="34" ry="34" />
    </clipPath>
  </defs>

  <g clip-path="url(#squircleClipCyber)">
    
    <rect x="112" y="112" width="800" height="800" fill="url(#cyberBgGrad)" />
    <rect x="112" y="112" width="800" height="800" fill="url(#cyberAmbientGlow)" />

    
    <rect x="112" y="112" width="800" height="5" fill="#00F0FF" opacity="0.55" />

    
    <g filter="url(#cyberPaneShadow)">
      <rect x="236" y="220" width="552" height="584" rx="76" ry="76" fill="url(#cyberPaneGrad)" />
      <rect x="237.5" y="221.5" width="549" height="581" rx="74.5" ry="74.5" fill="none" stroke="url(#cyberPaneStroke)" stroke-width="3.5" />

      
      <polygon points="236,360 440,220 545,220 236,445" fill="url(#cyberBeamGrad)" />

      
      <path d="M 292 356 L 292 316 Q 292 288 320 288 L 360 288" fill="none" stroke="#00F0FF" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" filter="url(#neonCyanGlow)" />
      <path d="M 664 288 L 704 288 Q 732 288 732 316 L 732 356" fill="none" stroke="#FF2A85" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" filter="url(#neonPinkGlow)" />
      <path d="M 292 608 L 292 648 Q 292 676 320 676 L 360 676" fill="none" stroke="#FF2A85" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" filter="url(#neonPinkGlow)" />
      <path d="M 664 676 L 704 676 Q 732 676 732 648 L 732 608" fill="none" stroke="#00F0FF" stroke-width="14" stroke-linecap="round" stroke-linejoin="round" filter="url(#neonCyanGlow)" />

      
      <g clip-path="url(#miniPhotoClipCyber)">
        <rect x="348" y="346" width="328" height="236" fill="url(#cyberSkyGrad)" />

        
        <circle cx="592" cy="414" r="32" fill="url(#cyberSunGrad)" filter="url(#neonPinkGlow)" />
        <line x1="556" y1="416" x2="628" y2="416" stroke="#1E1035" stroke-width="3" />
        <line x1="560" y1="426" x2="624" y2="426" stroke="#1E1035" stroke-width="3.5" />

        
        <path d="M 332 582 L 456 444 L 580 582 Z" fill="url(#cyberMountainBack)" opacity="0.88" />

        
        <path d="M 438 582 L 566 462 L 702 582 Z" fill="url(#cyberMountainFront)" />

        
        <polyline points="332,582 456,444 580,582" fill="none" stroke="#A5F3FC" stroke-width="2.5" opacity="0.85" />
        <polyline points="438,582 566,462 702,582" fill="none" stroke="#FBCFE8" stroke-width="2.5" opacity="0.85" />
      </g>

      
      <rect x="348" y="346" width="328" height="236" rx="34" ry="34" fill="none" stroke="#00F0FF" stroke-width="3.5" opacity="0.8" />

      
      <line x1="364" y1="642" x2="432" y2="642" stroke="#00F0FF" stroke-width="12" stroke-linecap="round" filter="url(#neonCyanGlow)" />
      <line x1="458" y1="642" x2="482" y2="642" stroke="#FF2A85" stroke-width="12" stroke-linecap="round" filter="url(#neonPinkGlow)" />

      
      <g filter="url(#neonCyanGlow)">
        
        <line x1="636" y1="652" x2="684" y2="700" stroke="#FF2A85" stroke-width="22" stroke-linecap="round" />
        <line x1="636" y1="652" x2="684" y2="700" stroke="#FBCFE8" stroke-width="3" stroke-linecap="round" opacity="0.75" />
        
        <circle cx="596" cy="612" r="56" fill="url(#cyberLensGrad)" stroke="url(#cyberLensRing)" stroke-width="16" />
        
        <path d="M 566 594 A 34 34 0 0 1 596 578" fill="none" stroke="#FFFFFF" stroke-width="5" stroke-linecap="round" opacity="0.8" />
      </g>
    </g>
  </g>
</svg>"""


# Load the application icon from beneview.icon/Assets/BeneView.png.
def app_icon():
    """Load the application icon from the PNG asset of the beneview.icon bundle."""
    icon_path = Path(__file__).with_name("beneview.icon") / "Assets" / "BeneView.png"
    return QIcon(str(icon_path))


# Name of the local socket used for communication between instances.
SERVER_NAME = "beneview-open"


# Forward an open request to the already running instance (True if it succeeded).
def forward_to_running(path):
    """If BeneView is already running, pass it the path to open (True = passed on)."""
    sock = QLocalSocket()
    sock.connectToServer(SERVER_NAME)
    if not sock.waitForConnected(300):
        return False
    sock.write(path.encode("utf-8"))
    sock.waitForBytesWritten(1000)
    sock.disconnectFromServer()
    if sock.state() != QLocalSocket.UnconnectedState:
        sock.waitForDisconnected(500)
    return True


# Listens on a local socket for open requests coming from other launches.
class OpenServer(QObject):
    """Listens for open requests coming from other launches (command line)."""

    # Start the local server and the retrying listener timer.
    def __init__(self, win):
        super().__init__(win)
        self.win = win
        self.srv = QLocalServer(self)
        self.srv.newConnection.connect(self.accept)
        self.timer = QTimer(self)             # if the listening instance quits, another one takes over
        self.timer.timeout.connect(self.listen)
        self.timer.start(3000)
        self.listen()

    # Start listening if there is no listening instance yet (removing a stale socket).
    def listen(self):
        if self.srv.isListening():
            return
        probe = QLocalSocket()
        probe.connectToServer(SERVER_NAME)
        if probe.waitForConnected(100):           # a listening instance already exists
            probe.abort()
            return
        QLocalServer.removeServer(SERVER_NAME)    # remove a stale socket file
        self.srv.listen(SERVER_NAME)

    # Accept incoming connections and collect data.
    def accept(self):
        while self.srv.hasPendingConnections():
            s = self.srv.nextPendingConnection()
            buf = bytearray()
            s.readyRead.connect(lambda s=s, b=buf: b.extend(s.readAll().data()))
            s.disconnected.connect(lambda s=s, b=buf: self.done(s, b))

    # Process the received path and open it in the main window.
    def done(self, s, buf):
        buf.extend(s.readAll().data())
        s.deleteLater()
        path = bytes(buf).decode("utf-8", "ignore").strip()
        if path:
            self.win.open_path(path)


# QApplication that handles macOS Finder "Open With" (QFileOpenEvent).
class App(QApplication):
    """macOS: "Open With" requests from Finder (QFileOpenEvent) arrive at the already running instance."""

    # Initialize the main window and the store of pending open requests.
    def __init__(self, argv):
        super().__init__(argv)
        self.win, self.pending = None, []

    # Handle Finder's file open event (immediately or after startup).
    def event(self, e):
        if e.type() == QEvent.FileOpen:
            path = e.file() or e.url().toLocalFile()
            if path:
                self.win.open_path(path) if self.win else self.pending.append(path)
            return True
        return super().event(e)


# Entry point: process arguments, single-instance behavior, start the main window.
def main():
    sys.excepthook = show_error
    app = App(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    new = "--new" in sys.argv[1:]
    args = [a for a in sys.argv[1:] if a != "--new"]
    arg = args[0] if args else ""
    if arg and not new and os.path.exists(arg) and forward_to_running(os.path.abspath(arg)):
        return                                        # the running instance shows it
    app.setWindowIcon(app_icon())
    dark(app)
    open_file = None
    if os.path.isfile(arg):
        open_file, start = os.path.abspath(arg), os.path.dirname(os.path.abspath(arg))
    elif os.path.isdir(arg):
        start = os.path.abspath(arg)
    else:
        start = cfg("start", "") or cfg("last", str(Path.home() / "Pictures"))
    w = Main(start, open_file)
    w.show()
    w.server = OpenServer(w)
    app.win = w
    for path in app.pending:                          # Finder requests that arrived during startup
        QTimer.singleShot(0, lambda pth=path: w.open_path(pth))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
