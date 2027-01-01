"""Photobooth Ceria — full 5-screen UI redesign.

Screens (held by a QStackedWidget):
  0. Homepage         — big title + START button
  1. Capture session  — REC indicator, framed live view, countdown, "Foto N/4"
  2. Frame picker     — 2-col grid of frame cards with a checkmark badge
  3. Printing         — fake progress bar (0→100%) while we save files
  4. Done             — final photo thumb + dummy QR + KEMBALI KE HOME

Icons are pulled from Twemoji on jsdelivr (free, predictable URLs, no key).
They load asynchronously; the UI is fully usable before icons land.
"""

import sys
import time
import datetime
import platform
import math
import random
import re
import zipfile
import json
import threading
import logging
import traceback
import gc
from pathlib import Path
from functools import partial


def _enable_crash_log():
    """A crash inside a DLL (camera, printer, MediaPipe, Qt) ends the app without a Python
    error. faulthandler still writes "Windows fatal exception" + the code that was running
    into the day's log, and a [BOOT] line shows the start got this far (set up before the
    imports below, which load those DLLs)."""
    import faulthandler
    import os
    try:
        base = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).parent
        (base / "logs").mkdir(parents=True, exist_ok=True)
        now = datetime.datetime.now()
        f = open(base / "logs" / f"photobooth_{now:%Y%m%d}.log", "a", encoding="utf-8")
        f.write(f"{now:%Y-%m-%d %H:%M:%S} [BOOT] starting (pid {os.getpid()})\n")
        f.flush()
        faulthandler.enable(file=f, all_threads=True)
        return f
    except Exception:
        return None


_CRASH_LOG = _enable_crash_log()      # keep open: faulthandler writes to it

import cv2
import numpy as np
from PIL import Image
from effects import EFFECT_IDS, EFFECT_LABELS, apply_effect, detect_faces
import dnp_status
import stickers
import beauty
import fotobareng
import remote_sync
import guide
from looks import LOOK_IDS, LOOK_LABELS, apply_look
from PyQt5.QtWidgets import (
    QApplication, QMainWindow, QWidget, QLabel, QPushButton,
    QVBoxLayout, QHBoxLayout, QGridLayout, QScrollArea, QSizePolicy, QMessageBox,
    QStackedWidget, QFrame, QProgressBar, QGraphicsDropShadowEffect, QScroller, QCheckBox,
    QScrollerProperties,
    QLineEdit, QToolButton
)
from PyQt5.QtCore import (
    Qt, QTimer, QThread, pyqtSignal, QSize, QUrl, QByteArray, QPointF, QRectF, QEvent,
    QRegExp
)
from PyQt5.QtGui import (QPixmap, QImage, QIcon, QFont, QFontMetrics, QPainter, QColor,
                         QLinearGradient, QRadialGradient, QBrush, QFontDatabase,
                         QRegExpValidator, QPen)
from PyQt5.QtNetwork import QNetworkAccessManager, QNetworkRequest

# Version of this build. Raise it before building an update (tools/publish_update.py reads it).
APP_VERSION = "2027.01.01.4"


# --- CONFIG ---
def _resolve_base_dir():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent
    return Path(__file__).parent

BASE_DIR  = _resolve_base_dir()
FRAME_DIR = BASE_DIR / "frames"
SAVE_DIR  = BASE_DIR / "captures"
LOG_DIR   = BASE_DIR / "logs"
FRAME_DIR.mkdir(exist_ok=True)
SAVE_DIR.mkdir(parents=True, exist_ok=True)
LOG_DIR.mkdir(parents=True, exist_ok=True)


def _setup_logging():
    """The log file keeps only what went wrong (WARNING and ERROR: a print that failed,
    an upload that will be retried, the backup website in use, ...) plus one [START]
    line per start. Normal progress messages are not written. For testing a build,
    start it with --log-semua: then everything (INFO too) goes into the file. Running
    from source (not the exe) also shows the INFO messages in the console."""
    log_file = LOG_DIR / f"photobooth_{datetime.datetime.now().strftime('%Y%m%d')}.log"
    logger = logging.getLogger()
    frozen = getattr(sys, "frozen", False)
    log_all = "--log-semua" in sys.argv
    logger.setLevel(logging.INFO if (log_all or not frozen) else logging.WARNING)
    for h in list(logger.handlers):
        logger.removeHandler(h)
    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S")
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setLevel(logging.INFO if log_all else logging.WARNING)
    fh.setFormatter(fmt)
    logger.addHandler(fh)
    if not getattr(sys, "frozen", False):
        ch = logging.StreamHandler()
        ch.setLevel(logging.INFO)
        ch.setFormatter(fmt)
        logger.addHandler(ch)
    def _excepthook(exc_type, exc_value, exc_tb):
        if issubclass(exc_type, KeyboardInterrupt):
            sys.__excepthook__(exc_type, exc_value, exc_tb)
            return
        logger.error("Uncaught exception",
                     exc_info=(exc_type, exc_value, exc_tb))
    sys.excepthook = _excepthook
    class _LogWriter:
        def __init__(self, level):
            self._level = level
            self._buf = ""
        def write(self, msg):
            self._buf += msg
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                if line.strip():
                    logger.log(self._level, line.rstrip())
        def flush(self):
            if self._buf.strip():
                logger.log(self._level, self._buf.rstrip())
            self._buf = ""
    if getattr(sys, "frozen", False):
        sys.stdout = _LogWriter(logging.INFO)
        sys.stderr = _LogWriter(logging.ERROR)
    # One line per start (WARNING so it reaches the file): errors after it belong to this run.
    logger.warning(f"[START] NeoPhoto {APP_VERSION} | Python {sys.version.split()[0]} | "
                   f"{platform.system()} {platform.release()} | {BASE_DIR}")
    return logger

LOG = _setup_logging()


def _setup_qt_plugins():
    """Point Qt at PyQt5's own plugin folder (platforms\\qwindows.dll) before the
    QApplication is made. Without it Qt can stop with 'Could not find the Qt platform
    plugin "windows"': a path to another Qt left by other software (QT_PLUGIN_PATH /
    QT_QPA_PLATFORM_PLUGIN_PATH set in Windows), or a bundle where Qt does not find
    its folder by itself. Writes in the log where it looked when nothing is there."""
    import importlib.util
    roots = []
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", None) or Path(sys.executable).parent)
        roots += [base / "PyQt5" / "Qt5" / "plugins", base / "PyQt5" / "Qt" / "plugins",
                  base / "qt5_plugins",
                  Path(sys.executable).parent]        # a "platforms" folder copied next to the exe
    try:
        spec = importlib.util.find_spec("PyQt5")
        for loc in (spec.submodule_search_locations or []) if spec else []:
            roots += [Path(loc) / "Qt5" / "plugins", Path(loc) / "Qt" / "plugins"]
    except Exception:
        pass
    for r in roots:
        plug = r / "platforms"
        if plug.is_dir() and (platform.system() != "Windows" or any(plug.glob("qwindows*.dll"))):
            r = r.resolve()
            for k in ("QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH"):
                old = _os_env.get(k)
                if old and Path(old).resolve() not in (r, r / "platforms"):
                    LOG.warning(f"[QT] ignoring {k}={old} (another program's Qt)")
            _os_env["QT_PLUGIN_PATH"] = str(r)
            _os_env["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(r / "platforms")
            _check_qwindows(r / "platforms")
            return str(r)
    LOG.error("[QT] platforms\\qwindows.dll not found in: " + "; ".join(str(r) for r in roots)
              + " -> rebuild with build.bat (PyQt5 in .venv-build complete, no UPX)")
    return None


def _log_memory(when=""):
    """Windows: the app's memory and the PC's free RAM. Written as a WARNING (so it is in
    the log) only when the app is big or the PC low on RAM, else as INFO."""
    if platform.system() != "Windows":
        return
    try:
        import ctypes
        from ctypes import wintypes

        class PMC(ctypes.Structure):
            _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + \
                [(n, ctypes.c_size_t) for n in ("PeakWorkingSetSize", "WorkingSetSize",
                 "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage", "QuotaPeakNonPagedPoolUsage",
                 "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]

        class MSX(ctypes.Structure):
            _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + \
                [(n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                 "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual", "ullAvailExtendedVirtual")]
        pmc = PMC(cb=ctypes.sizeof(PMC))
        k32 = ctypes.windll.kernel32
        ctypes.windll.psapi.GetProcessMemoryInfo(k32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb)
        msx = MSX(dwLength=ctypes.sizeof(MSX))
        k32.GlobalMemoryStatusEx(ctypes.byref(msx))
        app_mb = pmc.PagefileUsage / 2**20
        free_mb, total_mb = msx.ullAvailPhys / 2**20, msx.ullTotalPhys / 2**20
        low = free_mb < 0.15 * total_mb or app_mb > 0.5 * total_mb
        (LOG.warning if low else LOG.info)(
            f"[MEM] {when}: app {app_mb:.0f} MB, RAM free {free_mb:.0f} / {total_mb:.0f} MB"
            + (" - LOW: close other programs or restart the app" if low else ""))
    except Exception as e:
        LOG.info(f"[MEM] not read: {e}")


_INSTANCE_MUTEX = None


def _single_instance():
    """Windows: False when NeoPhoto already runs (a second double-click): two apps would
    fight over the camera and the printer. Checked after an update's old app has closed."""
    global _INSTANCE_MUTEX
    if platform.system() != "Windows":
        return True
    try:
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = ctypes.c_void_p
        _INSTANCE_MUTEX = k32.CreateMutexW(None, False, "Local\\NeoPhotoBooth")
        return k32.GetLastError() != 183            # ERROR_ALREADY_EXISTS
    except Exception as e:
        LOG.warning(f"[APP] single-instance check failed: {e}")
        return True


def _check_qwindows(plug_dir):
    """Load qwindows.dll once by hand, so the log says WHY Qt would not take it: Qt
    only says 'could not find' when the file is there but cannot load (a DLL it needs
    is missing: Visual C++ runtime; blocked by antivirus / Smart App Control; a folder
    name Qt 5 cannot read)."""
    if platform.system() != "Windows":
        return
    dll = next(iter(sorted(Path(plug_dir).glob("qwindows*.dll"))), None)
    if dll is None:
        return
    try:
        str(dll).encode("ascii")
    except UnicodeEncodeError:
        LOG.error(f"[QT] the plugin folder has non-ASCII letters, Qt 5 may not load it: {dll}")
    try:
        import ctypes
        for name in ("vcruntime140.dll", "msvcp140.dll"):
            try:
                ctypes.WinDLL(name)
            except OSError:
                LOG.error(f"[QT] {name} missing: install the Microsoft Visual C++ 2015-2022 "
                          f"Redistributable (x64) on this PC")
        ctypes.WinDLL(str(dll))
    except OSError as e:
        LOG.error(f"[QT] Windows cannot load {dll}: {e}")


from os import environ as _os_env   # noqa: E402


def _setup_tls():
    """Let HTTPS verify certificates the way Windows does. Python's own check
    only sees the root certificates already in the Windows store; Windows
    fetches missing roots on demand, and antivirus "HTTPS scanning" adds its
    own root. Without this the booth fails with CERTIFICATE_VERIFY_FAILED /
    "self-signed certificate in certificate chain" while browsers work."""
    import ssl
    try:
        import truststore
        truststore.inject_into_ssl()
        LOG.info("[TLS] using the Windows certificate store (truststore)")
        return
    except Exception as e:
        LOG.warning(f"[TLS] truststore unavailable ({e}); falling back to certifi")
    try:
        import certifi
        ctx = ssl.create_default_context(cafile=certifi.where())
        ctx.load_default_certs()
        ssl._create_default_https_context = lambda *a, **k: ctx
        LOG.info("[TLS] using certifi + Windows root certificates")
    except Exception as e:
        LOG.warning(f"[TLS] certifi unavailable ({e}); using Python defaults")


_setup_tls()

MAX_SLOTS = 12   # poses (max 8) + bonus shots

_FALLBACK_DEFAULTS = {
    "countdown_seconds":       10,
    # Seconds to let the camera start (fresh connection each session)
    # before the first shot's countdown begins.
    "camera_warmup_seconds":   5,
    # Mirror preview + photos (selfie view: customer's left stays on the left).
    "mirror":                  True,
    "max_retakes_per_shot":    2,
    "review_auto_confirm_seconds": 5,
    "shots_per_session":       4,
    # Bonus shots on top of the layout's poses. Guest shoots poses+extra,
    # then picks which ones go into the frame. 0 = no picking step.
    "extra_shots":             2,
    # Every shot (retakes + bonus) saved locally as its own JPG and uploaded
    # to the session's Drive folder (subfolder "foto-individu"); with
    # "upload_all": false only the photos the customer picked are uploaded.
    "individual_photos": {
        "save":          True,
        "upload":        True,
        "upload_all":    True,
        # Frame screen lists every shot of the session (picks first), so a
        # photo not picked can still be swapped into the frame.
        "edit_all_photos": True,
        "apply_filter":  True,
        "jpeg_quality":  95,
    },
    # Auto-enhance every photo (brightness lift for low light + skin warmth +
    # gentle smoothing). 0 = off, 0.5 = subtle (default), 1.0 = medium,
    # up to ~2.0 = strong.
    # True colour: keep the camera's colours exactly (no live-view colour
    # match, no skin-tone fix, no beautify). Filters/effects the customer
    # picks still apply.
    "true_color":              True,
    "beautify_strength":       0.5,
    "slot_order":              "legacy",
    "camera": {
        # "opencv" = webcam via cv2 (default). "canon" = Canon DSLR via EDSDK.
        "source":     "canon",
        "index":      "auto",
        "backend":    "any",
        "width":      "auto",
        "height":     "auto",
        "fit_mode":   "cover",
        # Canon-only. Empty = look for EDSDK\Dll next to canon_edsdk.py.
        "edsdk_dll_dir":      "",
        # Cap the long side of the full-res DSLR shot. 4x6 @300dpi needs 1800px,
        # so 3000 is plenty and keeps beautify/filters fast. 0 = no cap.
        "canon_max_long_side": 3000,
        # true = autofocus each shot, falls back to NonAF if focus can't lock.
        # false = never AF (lens on MF, fixed-distance booth) - fastest/reliable.
        "canon_use_af":        True,
        # No live-view frame + no capture for this many seconds -> shut EDSDK
        # down and release the camera instead of keeping it stuck.
        "canon_fail_timeout_s": 30,
        # Give the full-res DSLR photo the colour/brightness of the live view.
        "match_liveview_color": True,
        # Correct greenish/yellow skin caused by coloured backdrops (auto WB).
        "skin_tone_fix": True,
    },
    "camera_index":            None,
    # Prices (Rupiah). Each layout in "layouts" can override any of these
    # with its own "price", "free_photos", "bonus_price", "extra_print_price".
    "pricing": {
        "price":             35000,  # package price (QRIS before the session)
        "free_photos":       0,      # kept photos included; 0 = same as poses
        "bonus_price":       5000,   # per kept photo above free_photos
        "extra_print_price": 10000,  # per extra printed copy
    },
    "layouts": [
       {
      "id": "grid4",
      "name": "4 Foto — Grid 2×2",
      "paper": "4x6 portrait",
      "poses": 4,
      "frame_dir": "frames/a",
      "cut": "none"
    },
        {"id": "8dup", "name": "8 Foto — Strip dgn Duplikat (CUT)", "poses": 8,
         "frame_dir": "frames/ST8dup", "slot_to_pose": [0, 0, 1, 1, 2, 2, 3, 3],
         "cut": "2inch", "paper_name": "PR (2x6)*2"},
        {"id": "8poseCut", "name": "8 Foto — Strip dgn Duplikat (CUT)", "poses": 8,
         "frame_dir": "frames/ST8dup", "slot_to_pose": [0, 4, 1, 5, 2, 6, 3, 7],
         "cut": "2inch", "paper_name": "PR (2x6)*2"},
        {"id": "strip6", "name": "6 Foto Landscape (CUT)", "poses": 6,
         "frame_dir": "frames/ST6dup", "cut": "2inch", "paper_name": "PR (2x6)*2"},
        {"id": "test", "name": "3 Foto", "poses": 3,
         "frame_dir": "frames/test", "cut": "none"},
    ],
    "default_layout_id":       "grid4",
    "video_fps":               25,
    "bts_speed":               0.8,
    "bts_max_duration_s":      30.0,
    "moving_clip_s":           3.0,
    "moving_speed":            1.0,
    "video_short_side_px":     480,
    "print_bar_phase1_pct":    60,
    "print_bar_step":          2,
    "print_tick_ms":           40,
    "printing": {
        "enabled":            True,
        "mode":               "DSRX",
        "printer_cut":        "ds-rx1-1 (cut)",
        "printer_non_cut":    "ds-rx1-1 (non_cut)",
        "preferred_printer":  "",
        "paper_size":         "4x6",
        "dpi":                300,
        # Free "extra print" stepper on the frame screen: 0..max extra copies.
        "max_extra_prints":   3,
        # Paper left, read from the DNP printer itself (CyStat.dll).
        "media": {
            "enabled":          True,
            "warn_below":       50,    # home screen shows "Kertas tinggal N"
            "block_when_empty": True,  # disable "Mulai Sesi" when the roll is
                                       # empty or the printer needs attention
            "printer_name":     "DS-RX1",  # Windows printer the status is read from
            "dnp_dll_dir":      "",    # folder with CyStat.dll ("" = search)
            "poll_s":           15,
        },
        "other": {
            "printer":     "",
            "paper_w_mm":  100,
            "paper_h_mm":  150,
            "quality":     "best",
            "media_type":  "matte",
            "paper_name":  "",
            "fit_mode":    "driver",
        },
    },
    "gdrive": {
        "enabled":              True,
        "event_name":           "Wedding-Event",
        "folder_id":            "PASTE_YOUR_FOLDER_ID_HERE",
        "client_secrets_path":  "client_secret.json",
        "token_path":           "oauth_token.json",
    },
    # Frames from a public Drive folder (sub-folder = frames/<name>), read with a
    # Google API key; products and app updates come from the app's own Drive folder.
    "remote": {
        "frames_folder_id":     "",
        "drive_api_key":        "",
        "sync_minutes":         30,
    },
    # Per-booth changes on top of the shared product list: {product id: {field: value}}.
    "product_overrides":       {},
    "stamp": {
        "qr_size_pct":          0.06,
        "qr_position":          "bottom-left",
        "password_position":    "bottom-right",
        "password_font_pct":    0.020,
        # How far each element is pushed IN from the edges, as a fraction of
        # the image dimension. Separate X (horizontal) + Y (vertical) control.
        # Bigger = further from the border. Try 0.02–0.06.
        "qr_inset_x_pct":           0.03,
        "qr_inset_y_pct":           0.035,
        "password_inset_x_pct":     0.03,
        "password_inset_y_pct":     0.035,
    },
    # Access code gate. "free" = anyone can start a session. "paid" = user
    # must enter a valid 9-digit code from codes.json before each session.
    "access_code": {
        "mode": "free",
    },
    # full_frame: photos are taken at the camera's full frame (like the timelapse)
    # instead of cut to the frame hole while shooting; the guest moves / zooms each
    # photo inside its hole on the frame screen. false = old behaviour (cut at capture).
    "capture": {
        "full_frame": True,
        # Full-frame shooting: the live view shows only the part that fills the frame
        # hole (the photo, videos and clips are still the whole camera frame). False:
        # the whole camera view with the rest dimmed.
        "crop_preview": True,
        # Live view before the first shot: guests pick a sticker and press MULAI FOTO;
        # a paid session starts by itself after this many seconds.
        "ready_seconds": 60,
        # "normal": review after every photo (retake / next).
        # "continuous": every pose is shot back to back, no review in between;
        # guests pick their favourites at the end (for rooms where the screen is
        # outside, e.g. high angle). Shoot a few extra (extra_shots) to pick from.
        "mode": "normal",
        "continuous_countdown": 5,     # countdown of the 2nd, 3rd ... photo
        "continuous_preview": 1.5,     # seconds the photo shows before the next pose
        # Remote HP: the guest scans a QR on the ready screen and shoots from their
        # phone (a page on the website, BOOTH_SITE_URL; no app). No waiting timer:
        # each FOTO press = one countdown + photo, up to remote_max_photos, SELESAI
        # ends early. remote_idle_minutes: safety for an abandoned session.
        "remote": False,
        "remote_max_photos": 20,
        "remote_countdown": 5,
        "remote_idle_minutes": 15,
    },
    # Time limits per session (minutes, 0 = no limit). photo_minutes runs from MULAI FOTO:
    # when it ends no new pose starts (missing poses are shot quickly, without review).
    # frame_minutes covers picking photos + the frame screen: when it ends the session
    # goes on to print with what is chosen (unpaid bonus photos / extra prints dropped).
    # The clock stops while a QRIS payment is on screen.
    "session_timer": {
        "photo_minutes": 5,
        "frame_minutes": 3,
        # With 1 minute left the guest sees a notice and "+ 1 menit" next to the clock.
        "extend_minutes": 1,   # 0 = no extra time on offer
        "max_extends": 1,      # times per part (photo / pick + frame)
    },
    # Face stickers (stickers/ folder): picked on the live view, kept per photo;
    # on the frame screen guests add extra stickers anywhere on the print.
    # video = also on the behind-the-scene / moving-picture videos; soft_file =
    # the saved / uploaded photos have them too (the print always has them).
    # Foto bareng: a PNG co-star (foto_bareng/<set>/) in the live view and in the
    # photos; guests pick a set (or none) next to the stickers.
    "foto_bareng": {
        "enabled": True,
    },
    "stickers": {
        "enabled": True,
        "live": True,
        "video": True,
        "soft_file": True,
    },
    # Beauty camera (beauty.py, needs MediaPipe): smoother skin, ring-light glow,
    # brighter eyes / teeth, light contouring. intensity 0..1. Only set here / in
    # the admin settings; live = also on the live view.
    "beauty": {
        "enabled": True,
        "intensity": 0.6,
        "live": True,
    },
    # Filter panel: photobooth film looks. extra_effects = also the old lens /
    # face effects (fisheye, big eyes, ...).
    "filters": {
        "extra_effects": False,
    },
    # How customers get a session:
    #   "qris"   = choose a layout, pay with QRIS (bonus photos / extra prints are paid too)
    #   "coupon" = type the code bought on the website (order_items.code); the order's
    #              printType picks the layout (layout "print_type", else its "id"),
    #              printCount = sheets printed; nothing else to pay, nothing sent back.
    # qris_provider: "midtrans" or "bca". When BOTH have their keys in NeoPhoto.py they
    # are used together automatically (each payment goes to Midtrans with a chance of
    # MIDTRANS_SHARE_PERCENT in NeoPhoto.py, else BCA; recorded the same either way);
    # with only one keyed provider that one is used. Keys and the share are set in
    # NeoPhoto.py, not here.
    # coupon_start_minutes: after the code is accepted, time to press MULAI FOTO;
    # the code is used up only when MULAI is pressed (timeout/cancel keeps it unused).
    "payment": {
        "mode": "qris",
        "qris_provider": "midtrans",
        "coupon_start_minutes": 5,
        # BCA QRIS: this machine's Terminal ID when each booth has its own
        # (empty = BCA_TERMINAL_ID in NeoPhoto.py).
        "bca_terminal_id": "",
    },
    # This photo machine's name / number and the outlet (location) it stands in;
    # saved on every order in the online database (orders.machine, orders.outlet).
    "booth_name": "NEO-01",
    "outlet": "",
    # Backup website (another domain, same app): the booth moves there by itself while
    # the main site is down. Several separated by commas.
    "website": {
        "backup_url": "",
    },
    # Sheets printed for sessions that went through the backup website (code found only
    # there, or the session saved there while the main site was down). Those sessions
    # are not in the central database. The paper count shown on the machine (home
    # screen, admin stats) and on the dashboard = printer's count + err.count; checks
    # (enough paper, empty) use the printer's own count. Counted up by the app, and set
    # back to 0 by itself when a new roll goes in (the printer's count goes up).
    "err": {
        "count": 0,
    },
    # Customer contact form after payment, before the photos.
    # required: any of "name", "phone", "email", "instagram".
    # Leaving the app: tap the top-left corner 3x (or press Esc), then this password.
    # Empty password = just a confirm button.
    "admin": {
        "exit_password": "1234",
        # Superadmin (owner / IT): Login Google Drive, Atur Produk and the sensitive
        # settings. Empty = the admin password opens everything (as before).
        "super_password": "",
    },
    "customer_form": {
        "enabled":  True,
        "required": ["name", "phone"],
        "optin_locked": True,   # promo/update checkbox always ticked
    },
    # Automatic storage cleanup (runs at start-up and every 24 h).
    # Session folders/files older than N days are removed. 0 = keep forever.
    # Soft file page: the QR on the print opens <site>/s/<code> (photos, time left,
    # member hold) instead of the bare Drive folder. Needs BOOTH_SITE_URL. The website
    # decides how long the photos stay; this booth removes the Drive folders it lists as
    # due (checked every hour). days / hold_label are only the text on the done screen.
    "softfile": {
        "page":       True,
        "days":       3,
        "hold_label": "3 bulan",
    },
    "cleanup": {
        "enabled":                False,
        "drive_days":             30,    # session folders in Google Drive
        "drive_permanent_delete": True,  # False = move to Drive trash (still uses quota ~30 days)
        "local_days":             30,    # captures/ on the booth PC
        "logs_days":              60,    # logs/
    },
    # Customer quick guide: "Cara foto" on the home screen and "? Cara pakai" on each step.
    # auto: the short tips open by themselves (once per session) before shooting, on the
    # pick screen and on the edit screen; read_seconds: they can be closed after that long.
    "guide": {
        "enabled": True,
        "auto": True,
        "read_seconds": 5,
    },
    "ui": {
        "studio_name":      "NEO PHOTO STUDIO",
        "app_title":        "Photobooth Ceria",
        "tagline":          "Abadikan momen seru kamu — empat foto, satu memori.",
        "start_button":     "Mulai Sesi  →",
        # Picture behind each step, e.g. "backgrounds/pink.jpg"; empty = background_image,
        # and when that is empty too, the plain paper backdrop.
        "backgrounds": {"home": "", "capture": "", "payment": "", "edit": "", "print": ""},
        "background_image": "",
    },  
    }

CONFIG = {}

def _deep_merge(dst, src):
    for k, v in src.items():
        if isinstance(v, dict) and isinstance(dst.get(k), dict):
            _deep_merge(dst[k], v)
        else:
            dst[k] = v
    return dst

def _add_missing(dst, defaults):
    """Copy the keys of defaults that dst lacks (at any depth) into dst;
    values already in dst are never changed. True when something was added."""
    added = False
    for k, v in defaults.items():
        if k not in dst:
            dst[k] = json.loads(json.dumps(v))
            added = True
        elif isinstance(v, dict) and isinstance(dst[k], dict) and v:
            added = _add_missing(dst[k], v) or added
    return added


# Settings that config.json no longer decides (now fixed in NeoPhoto.py): taken out of
# the file on start, so nobody thinks changing them there does anything.
_OBSOLETE_CONFIG = ("payment.midtrans_share_percent",)


def _drop_obsolete(cfg):
    """Remove _OBSOLETE_CONFIG keys from cfg (in place). True when one was there."""
    dropped = False
    for dotted in _OBSOLETE_CONFIG:
        *path, last = dotted.split(".")
        cur = cfg
        for k in path:
            cur = cur.get(k) if isinstance(cur, dict) else None
        if isinstance(cur, dict) and last in cur:
            del cur[last]
            dropped = True
    return dropped


def _fill_config_file(cfg_file, user_cfg):
    """New settings of this version written into config.json with their
    default values, so the file shows every setting (the values already in
    the file stay as they are). Keeps config.json.bak; never fatal."""
    import os, shutil
    try:
        dropped = _drop_obsolete(user_cfg)
        if not _add_missing(user_cfg, _FALLBACK_DEFAULTS) and not dropped:
            return
        shutil.copyfile(cfg_file, cfg_file.with_name(cfg_file.name + ".bak"))
        tmp = cfg_file.with_name(cfg_file.name + ".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(user_cfg, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, cfg_file)
        _cfg_print(f"[CONFIG] added new settings with their defaults to {cfg_file}")
    except Exception as e:
        _cfg_print(f"[CONFIG] could not add new settings to {cfg_file}: {e}")


def _resolve_config_path():
    import os
    for i, a in enumerate(sys.argv[1:], start=1):
        if a == "--config" and i + 1 <= len(sys.argv) - 1:
            return Path(sys.argv[i + 1])
        if a.startswith("--config="):
            return Path(a.split("=", 1)[1])
    env_path = os.environ.get("PHOTOBOOTH_CONFIG")
    if env_path:
        return Path(env_path)
    return BASE_DIR / "config.json"


def _cfg_print(msg):
    """print() that can never kill startup on a legacy-codepage console."""
    try:
        print(msg)
    except Exception:
        try:
            sys.stdout.write(msg.encode("ascii", "replace").decode("ascii") + chr(10))
        except Exception:
            pass


def _load_app_config():
    import copy
    cfg = copy.deepcopy(_FALLBACK_DEFAULTS)
    cfg_file = _resolve_config_path()
    print(f"[CONFIG] looking for config at: {cfg_file}")
    print(f"[CONFIG] base dir (exe folder): {BASE_DIR}")
    print(f"[CONFIG] frozen mode: {getattr(sys, 'frozen', False)}")
    if cfg_file.exists():
        try:
            with open(cfg_file, "r", encoding="utf-8-sig") as f:
                user_cfg = json.load(f)
            _deep_merge(cfg, user_cfg)
            _drop_obsolete(cfg)
            _cfg_print(f"[CONFIG] OK loaded from {cfg_file}")
            if isinstance(user_cfg, dict):
                _fill_config_file(cfg_file, user_cfg)
        except Exception as e:
            _cfg_print(f"[CONFIG] FAILED to read {cfg_file}: {e}")
    else:
        try:
            cfg_file.parent.mkdir(parents=True, exist_ok=True)
            with open(cfg_file, "w", encoding="utf-8") as f:
                json.dump(_FALLBACK_DEFAULTS, f, indent=2, ensure_ascii=False)
            _cfg_print(f"[CONFIG] no config found - wrote defaults to {cfg_file}")
        except Exception as e:
            _cfg_print(f"[CONFIG] FAILED to write default {cfg_file}: {e}")
    return cfg

def cfg_get(dotted, default=None):
    """CONFIG value by "a.b.c" path."""
    cur = CONFIG
    for k in dotted.split("."):
        if not isinstance(cur, dict) or k not in cur:
            return default
        cur = cur[k]
    return cur


def save_config_values(values):
    """Write {"a.b": value} into config.json (only those keys; the rest of the
    file is kept) and into the running CONFIG. Keeps config.json.bak."""
    import os, shutil
    path = _resolve_config_path()
    raw = {}
    if path.exists():
        with open(path, "r", encoding="utf-8-sig") as f:
            raw = json.load(f)          # unreadable file: raise, never overwrite it
        shutil.copyfile(path, path.with_name(path.name + ".bak"))
    for dotted, value in values.items():
        keys = dotted.split(".")
        for target in (raw, CONFIG):
            cur = target
            for k in keys[:-1]:
                if not isinstance(cur.get(k), dict):
                    cur[k] = {}
                cur = cur[k]
            cur[keys[-1]] = value
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(raw, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)
    LOG.info(f"[SETTINGS] saved {', '.join(sorted(values))} to {path}")


BACKGROUND_DIR = BASE_DIR / "backgrounds"


def screen_background(step):
    """Picture for a step (home, payment, capture, edit, print), else the general one."""
    ui = CONFIG.get("ui", {}) or {}
    return str(((ui.get("backgrounds") or {}).get(step)) or ui.get("background_image") or "")

# Settings screen: (section, [(config key, label, kind, choices)]).
# kind: "text", "int", "choice" (choices = [(value, label)]), "background".
_YES_NO = [(True, "Ya"), (False, "Tidak")]
SETTINGS_SPEC = [
    ("Mesin", [
        ("booth_name", "Nama / nomor mesin", "text", None),
        ("outlet", "Outlet", "text", None),
        ("website.backup_url", "URL website cadangan (dipakai otomatis kalau website utama mati)",
         "text", None),
        ("admin.exit_password", "Password admin / karyawan (kosong = tanpa password)", "text", None),
        ("admin.super_password", "Password superadmin (kosong = password admin bisa semua)", "text", None),
    ]),
    ("Pembayaran", [
        ("payment.mode", "Cara mulai sesi", "choice", [("qris", "Bayar QRIS"), ("coupon", "Kode kupon")]),
        ("payment.qris_provider", "Penyedia QRIS", "choice", [("midtrans", "Midtrans"), ("bca", "BCA")]),
        ("payment.bca_terminal_id", "Terminal ID BCA mesin ini (kosong = bawaan)", "text", None),
        ("payment.coupon_start_minutes", "Waktu tekan MULAI (menit)", "int", None),
        ("pricing.price", "Harga paket (Rp)", "int", None),
        ("pricing.free_photos", "Foto gratis (0 = pose + bonus)", "int", None),
        ("pricing.bonus_price", "Harga foto bonus (Rp)", "int", None),
        ("pricing.extra_print_price", "Harga cetak tambahan (Rp)", "int", None),
    ]),
    ("Sesi foto", [
        ("session_timer.photo_minutes", "Batas waktu sesi foto (menit, 0 = tanpa batas)", "int", None),
        ("session_timer.frame_minutes", "Batas waktu pilih foto & frame (menit, 0 = tanpa batas)", "int", None),
        ("session_timer.extend_minutes", "Tambah waktu saat sisa 1 menit (menit, 0 = tidak ada)", "int", None),
        ("session_timer.max_extends", "Maks. tambah waktu per bagian (foto / pilih & frame)", "int", None),
        ("countdown_seconds", "Hitung mundur (detik)", "int", None),
        ("camera_warmup_seconds", "Persiapan kamera (detik)", "int", None),
        ("capture.crop_preview", "Layar kamera dipotong pas lubang frame (foto tetap diambil penuh)", "choice", _YES_NO),
        ("capture.mode", "Mode foto", "choice",
         [("normal", "Normal: review tiap foto"), ("continuous", "Beruntun: pilih di akhir")]),
        ("capture.continuous_countdown", "Hitung mundur pose berikutnya, mode beruntun (detik)", "int", None),
        ("capture.remote", "Remote HP (scan QR, foto dari HP customer)", "choice", _YES_NO),
        ("capture.remote_max_photos", "Remote HP: maks. foto per sesi", "int", None),
        ("capture.remote_countdown", "Remote HP: hitung mundur setelah tekan FOTO (detik)", "int", None),
        ("capture.remote_idle_minutes", "Remote HP: selesai sendiri kalau diam (menit)", "int", None),
        ("extra_shots", "Foto bonus per sesi", "int", None),
        ("max_retakes_per_shot", "Maks. foto ulang per pose", "int", None),
        ("review_auto_confirm_seconds", "Lanjut otomatis setelah (detik)", "int", None),
        ("mirror", "Tampilan cermin", "choice", _YES_NO),
        ("customer_form.enabled", "Form data customer (mode QRIS)", "choice", _YES_NO),
        ("beauty.enabled", "Beauty camera", "choice", _YES_NO),
        ("beauty.intensity", "Kekuatan beauty", "choice", [(0.3, "Tipis"), (0.6, "Normal"), (0.9, "Kuat")]),
        ("beauty.live", "Beauty di live view", "choice", _YES_NO),
        ("filters.extra_effects", "Efek tambahan: fisheye, big eyes, ... (buka ulang app)", "choice", _YES_NO),
        ("stickers.enabled", "Sticker wajah", "choice", _YES_NO),
        ("stickers.live", "Sticker live di kamera", "choice", _YES_NO),
        ("stickers.video", "Sticker di video BTS & moving", "choice", _YES_NO),
        ("stickers.soft_file", "Sticker di soft file (foto yang disimpan & di-upload)", "choice", _YES_NO),
        ("foto_bareng.enabled", "Foto bareng (PNG di live view & foto)", "choice", _YES_NO),
    ]),
    ("Cetak", [
        ("printing.enabled", "Cetak foto", "choice", _YES_NO),
        ("printing.max_extra_prints", "Maks. cetak tambahan", "int", None),
    ]),
    ("Google Drive & soft file", [
        ("gdrive.enabled", "Upload ke Google Drive", "choice", _YES_NO),
        ("gdrive.event_name", "Nama event (folder Drive)", "text", None),
        ("softfile.page", "QR soft file membuka halaman website (sisa waktu, simpan member)",
         "choice", _YES_NO),
        ("softfile.days", "Teks layar selesai: soft file disimpan (hari)", "int", None),
        ("individual_photos.upload_all", "Soft file: semua foto, termasuk yang tidak dipilih customer",
         "choice", [(False, "Hanya yang dipilih"), (True, "Semua foto")]),
        ("individual_photos.edit_all_photos", "Halaman edit: foto yang bisa ditukar ke frame",
         "choice", [(True, "Semua foto sesi"), (False, "Hanya yang dipilih")]),
    ]),
    ("Frame, produk & update", [
        ("remote.frames_folder_id", "ID folder frame di Google Drive (folder publik)", "text", None),
        ("remote.drive_api_key", "Google API key (untuk baca folder frame)", "text", None),
        ("remote.sync_minutes", "Cek frame, produk & update tiap (menit, 0 = manual)", "int", None),
    ]),
    ("Tampilan", [
        ("guide.enabled", "Panduan customer (tombol Cara foto / Cara pakai)", "choice", _YES_NO),
        ("guide.auto", "Panduan muncul sendiri: sebelum foto, pilih foto, edit", "choice", _YES_NO),
        ("guide.read_seconds", "Waktu baca panduan sebelum bisa ditutup (detik)", "int", None),
        ("ui.studio_name", "Nama studio", "text", None),
        ("ui.app_title", "Judul halaman awal", "text", None),
        ("ui.tagline", "Tagline", "text", None),
        ("ui.start_button", "Tulisan tombol mulai", "text", None),
        ("ui.backgrounds.home", "Background: halaman awal", "background", None),
        ("ui.backgrounds.payment", "Background: bayar / kode", "background", None),
        ("ui.backgrounds.capture", "Background: ambil foto", "background", None),
        ("ui.backgrounds.edit", "Background: pilih foto & frame", "background", None),
        ("ui.backgrounds.print", "Background: cetak & selesai", "background", None),
    ]),
]


# Sections only the superadmin sees (when admin.super_password is set).
SUPER_SECTIONS = {"Mesin", "Pembayaran", "Google Drive & soft file", "Frame, produk & update"}


def _load_gdrive_config():
    return CONFIG.get("gdrive", {})

# ================= QRIS PAYMENT (MIDTRANS) =================
# Hard-wired here on purpose (not in config.json).
#
# Leave MIDTRANS_SERVER_KEY empty  ->  MOCK mode: the payment screen shows a
# demo QR (no real payment) and a "Simulasi lunas" button for staff.
#
# Before filling these in, Midtrans needs:
#   - A verified merchant account at dashboard.midtrans.com
#       individual: KTP + NPWP + bank account in the owner's name
#       company (PT/CV): NIB, NPWP badan, akta/SK, company bank account
#   - QRIS (and/or GoPay) payment channel ACTIVATED on that account
#     (otherwise charges fail with "One or more merchant settings is invalid")
#   - Server Key from Dashboard > Settings > Access Keys
#       sandbox:    "SB-Mid-server-..."  (test, no real money)
#       production: "Mid-server-..."     (real money) + MIDTRANS_IS_PRODUCTION = True
#   - Internet at the booth (status is polled; no webhook/server needed)
# The Server Key is a secret: anyone who has it can charge/cancel on your account.
PAYMENT_ENABLED         = True
MIDTRANS_SERVER_KEY     = "Mid-server-jVVTZF1E1sM~1OP.dHdStWqp"        # fill in on the booth PC before building the exe
MIDTRANS_IS_PRODUCTION  = True      # production key (Mid-server-...)
MIDTRANS_MERCHANT_ID    = "G265312901"
QRIS_ACQUIRER           = "gopay"
# BCA + Midtrans both keyed: share of the payments (percent) that go to Midtrans, the
# rest to BCA. Fixed here on purpose: config.json cannot change it.
MIDTRANS_SHARE_PERCENT  = 5
PAYMENT_TIMEOUT_MINUTES = 5
PAYMENT_ITEM_NAME       = "NEO PHOTO Photobooth"
# Prices live in config.json: "pricing" (defaults) + per-layout overrides.
SHOW_MOCK_PAY_BUTTON    = True      # mock mode only

# Safer than typing the key above: set it once on the booth PC as a Windows
# environment variable (nothing in this folder, nothing to push by mistake):
#   setx NEO_MIDTRANS_SERVER_KEY "Mid-server-..."
#   setx NEO_MIDTRANS_PRODUCTION 1
#   setx NEO_MIDTRANS_MERCHANT_ID "G..."
# then open a NEW command window and start the app. A key typed above wins.
import os as _os
if not MIDTRANS_SERVER_KEY:
    MIDTRANS_SERVER_KEY = _os.environ.get("NEO_MIDTRANS_SERVER_KEY", "").strip()
    if MIDTRANS_SERVER_KEY:
        MIDTRANS_IS_PRODUCTION = _os.environ.get("NEO_MIDTRANS_PRODUCTION", "0").strip() in ("1", "true", "True")
        MIDTRANS_MERCHANT_ID = _os.environ.get("NEO_MIDTRANS_MERCHANT_ID", MIDTRANS_MERCHANT_ID)


class QrisError(RuntimeError):
    pass


class QrisClient:
    """Midtrans Core API for QRIS (stdlib only), or a mock when no key is set.
      POST {base}/v2/charge  payment_type=qris -> qr_string / generate-qr-code url
      GET  {base}/v2/{order_id}/status        -> transaction_status
      POST {base}/v2/{order_id}/cancel
      Auth: HTTP Basic, username = server key, empty password."""
    PAID = {"settlement", "capture"}
    FAILED = {"expire", "cancel", "deny", "failure"}
    PROVIDER = "midtrans"

    def __init__(self):
        self.server_key = (MIDTRANS_SERVER_KEY or "").strip()
        self.production = bool(MIDTRANS_IS_PRODUCTION)
        self.mock = not self.server_key
        self.base = ("https://api.midtrans.com" if self.production
                     else "https://api.sandbox.midtrans.com")
        self._mock_paid = set()
        self._details = {}          # order_id -> last Midtrans status response
        self._lock = threading.Lock()
        if not self.mock:
            sb = self.server_key.startswith("SB-")
            if self.production and sb:
                LOG.warning("[QRIS] production mode with a sandbox (SB-) key - charges will fail")
            if not self.production and not sb:
                LOG.warning("[QRIS] sandbox mode with a production key - charges will fail")

    def _req(self, method, path, body=None, timeout=15):
        import base64, urllib.request, urllib.error
        auth = base64.b64encode(f"{self.server_key}:".encode()).decode()
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method, headers={
            "Accept": "application/json", "Content-Type": "application/json",
            "Authorization": f"Basic {auth}"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                out = json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            try:
                out = json.loads(e.read().decode() or "{}")
            except Exception:
                raise QrisError(f"HTTP {e.code}") from e
        except Exception as e:
            raise QrisError(f"tidak bisa terhubung ke Midtrans ({e})") from e
        code = str(out.get("status_code", ""))
        if code and not code.startswith("2") and code != "407":   # 407 = expired
            raise QrisError(f"{code} {out.get('status_message', '')}".strip())
        return out

    def charge(self, order_id, amount):
        amount = int(amount)
        if self.mock:
            LOG.info(f"[QRIS] MOCK charge {order_id} Rp{amount}")
            return {"qr_string": f"MOCK-QRIS|{order_id}|{amount}|BUKAN-PEMBAYARAN-ASLI",
                    "qr_url": None}
        out = self._req("POST", "/v2/charge", {
            "payment_type": "qris",
            "transaction_details": {"order_id": order_id, "gross_amount": amount},
            "item_details": [{"id": "session", "price": amount, "quantity": 1,
                              "name": PAYMENT_ITEM_NAME[:50]}],
            "qris": {"acquirer": QRIS_ACQUIRER or "gopay"},
            "custom_expiry": {"expiry_duration": int(PAYMENT_TIMEOUT_MINUTES), "unit": "minute"},
        })
        qr_url = next((a.get("url") for a in out.get("actions", [])
                       if a.get("name") == "generate-qr-code"), None)
        if not out.get("qr_string") and not qr_url:
            raise QrisError("respon Midtrans tanpa QR")
        LOG.info(f"[QRIS] charge {order_id} Rp{amount} -> {out.get('transaction_status')}")
        return {"qr_string": out.get("qr_string"), "qr_url": qr_url}

    def status(self, order_id):
        if self.mock:
            with self._lock:
                return "settlement" if order_id in self._mock_paid else "pending"
        out = self._req("GET", f"/v2/{order_id}/status")
        self._details[order_id] = out
        return str(out.get("transaction_status") or "pending")

    def detail(self, order_id):
        """Last Midtrans status response for this order (approval_code,
        transaction_id, issuer, ...); {} if none yet."""
        if self.mock:
            return {"transaction_id": f"MOCK-{order_id}", "approval_code": "", "issuer": "mock"}
        return dict(self._details.get(order_id) or {})

    def cancel(self, order_id):
        if self.mock:
            return
        try:
            self._req("POST", f"/v2/{order_id}/cancel")
            LOG.info(f"[QRIS] cancelled {order_id}")
        except QrisError as e:
            LOG.info(f"[QRIS] cancel {order_id}: {e}")

    def mark_mock_paid(self, order_id):
        with self._lock:
            self._mock_paid.add(order_id)


# ================= QRIS via BCA (SNAP BI "QRIS MPM") =================
# Used when config.json "payment": {"qris_provider": "bca"}. Everything below comes
# from BCA after the merchant's API registration (developer.bca.co.id). Fill in on the
# booth PC before building the exe; empty = demo QR (like Midtrans without a key).
#   BCA_PRIVATE_KEY_PEM: the RSA private key whose PUBLIC key was given to BCA
#   (paste the whole "-----BEGIN ... PRIVATE KEY-----" block between the quotes).
# Per BCA's Technical Documentation: SNAP QR MPM Generate QR v2.4, Inquiry v2.4,
# QRIS Notification v2.1, OpenAPI OAuth & Signature v2.0.
BCA_IS_PRODUCTION   = False
BCA_BASE_URL        = ""        # empty = UAT (devapi), or api.klikbca.com when BCA_IS_PRODUCTION
BCA_CLIENT_ID       = ""        # X-CLIENT-KEY
BCA_CLIENT_SECRET   = ""
BCA_PARTNER_ID      = "0062"        # X-PARTNER-ID: Kode Grup (merchant reguler) / partner name
BCA_CHANNEL_ID      = "95251"   # CHANNEL-ID (EDC WSID, per BCA's document)
BCA_MERCHANT_ID     = "004096097"        # Merchant ID from BCA (same for every booth)
BCA_TERMINAL_ID     = "A1AAY811"        # Terminal ID; a booth with its own: Settings > Pembayaran
BCA_PRIVATE_KEY_PEM = """"""
BCA_SANDBOX_URL     = "https://devapi.klikbca.com"     # BCA's UAT environment
BCA_PRODUCTION_URL  = "https://devapi.klikbca.com"
BCA_PATH_TOKEN      = "/openapi/v1.0/access-token/b2b"
BCA_PATH_GENERATE   = "/openapi/v1.0/qr/qr-mpm-generate"
BCA_PATH_QUERY      = "/openapi/v1.0/qr/qr-mpm-query"
BCA_SERVICE_CODE    = "47"      # SNAP service code for QRIS MPM


class BcaQrisClient:
    """BCA SNAP QRIS MPM (stdlib + RSA signing from cryptography / google-auth),
    or a mock when the keys are empty. Same interface as QrisClient:
      access token: X-SIGNATURE = RSA-SHA256(client_id|timestamp), private key
      other calls:  X-SIGNATURE = HMAC-SHA512(secret,
                      METHOD:path:token:sha256hex(minified body):timestamp)
    Statuses are mapped onto Midtrans' names so the payment screen stays the same."""
    PAID = QrisClient.PAID
    FAILED = QrisClient.FAILED
    PROVIDER = "bca"
    STATUS = {"00": "settlement", "04": "refund", "05": "cancel", "06": "failure"}
    GRACE_S = 75     # after the countdown: keep checking on the payment screen this long
    # validityPeriod is NOT sent: BCA refuses it here (4004701 "Invalid Field Format
    # (validityPeriod)", also at 6 / 10 minutes) and accepts the request without it, as
    # tools/bca_test.py does. The QR then stays valid BCA's default 60 minutes. A BCA QR
    # can't be cancelled, so after the booth gives up it keeps checking in the background
    # until then (MainWindow._watch_late_payment) and logs a payment that comes in late.
    SEND_VALIDITY = False
    DEFAULT_VALIDITY_S = 3600       # BCA's validity when validityPeriod is not sent
    MIN_VALIDITY_S = 600            # used only with SEND_VALIDITY
    # BCA latestTransactionStatus: 00 paid, 03 pending (unpaid), 04 refunded, 06 failed / QR expired

    def __init__(self):
        self.production = bool(BCA_IS_PRODUCTION)
        self.base = (BCA_BASE_URL or (BCA_PRODUCTION_URL if self.production
                                      else BCA_SANDBOX_URL)).rstrip("/")
        self.merchant_id = str(BCA_MERCHANT_ID).strip()
        self.terminal_id = (str((CONFIG.get("payment", {}) or {}).get("bca_terminal_id") or "").strip()
                            or str(BCA_TERMINAL_ID).strip())
        self.mock = not (BCA_CLIENT_ID and BCA_CLIENT_SECRET and BCA_PRIVATE_KEY_PEM.strip()
                         and self.merchant_id and self.terminal_id)
        if not self.mock and not str(BCA_PARTNER_ID).strip():
            LOG.warning("[QRIS-BCA] BCA_PARTNER_ID kosong: Generate QR akan ditolak "
                        "(Unknown client). Isi dengan Kode Grup / X-PARTNER-ID dari BCA.")
        LOG.info(f"[QRIS-BCA] {'MOCK (keys / merchant / terminal empty)' if self.mock else 'live'} "
                 f"{'production' if self.production else 'sandbox'} {self.base} "
                 f"merchant={self.merchant_id or '-'} terminal={self.terminal_id or '-'}")
        self._token, self._token_until = None, 0.0
        self._refs = {}             # order_id -> BCA referenceNo
        self._expires = {}          # order_id -> when its QR stops working (time.time())
        self._prefs = {}            # order_id -> partnerReferenceNo sent to BCA (digits only)
        self._details = {}
        self._mock_paid = set()
        self._lock = threading.Lock()
        self._ext = 0

    _skew = 0.0      # BCA's clock minus this PC's clock (seconds), from the Date header

    @classmethod
    def _now(cls):
        """Now in WIB by BCA's clock: a booth PC running a minute slow would otherwise
        send times BCA reads as already old (timestamp / validityPeriod refused)."""
        return (datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
                + datetime.timedelta(seconds=cls._skew))

    @classmethod
    def _timestamp(cls):
        return cls._now().strftime("%Y-%m-%dT%H:%M:%S+07:00")

    @classmethod
    def _learn_clock(cls, headers):
        """Remember how far this PC's clock is from BCA's, from the access-token answer
        only: that gateway checks X-TIMESTAMP and keeps good time. (The UAT QR service
        behind it was seen running 4 minutes slow; following it would get the next token
        refused.) Only a real error (over a minute) is corrected; it means the Windows
        clock is wrong."""
        try:
            from email.utils import parsedate_to_datetime
            server = parsedate_to_datetime(headers.get("Date"))
            skew = (server - datetime.datetime.now(datetime.timezone.utc)).total_seconds()
        except Exception:
            return
        skew = skew if abs(skew) > 60 else 0.0
        if skew and abs(skew - cls._skew) > 5:
            LOG.warning(f"[QRIS-BCA] jam PC beda {skew:+.0f} detik dari server BCA; waktu yang "
                        f"dikirim ke BCA disesuaikan. Sinkronkan jam Windows (Sync now).")
        cls._skew = skew

    @staticmethod
    def _rsa_sign(data):
        import base64
        pem = BCA_PRIVATE_KEY_PEM.strip().encode()
        try:
            from cryptography.hazmat.primitives import hashes, serialization
            from cryptography.hazmat.primitives.asymmetric import padding
            key = serialization.load_pem_private_key(pem, password=None)
            sig = key.sign(data, padding.PKCS1v15(), hashes.SHA256())
        except ImportError:
            from google.auth.crypt import RSASigner
            sig = RSASigner.from_string(pem).sign(data)
        return base64.b64encode(sig).decode()

    def _post(self, path, body, headers, timeout=15):
        import urllib.request, urllib.error
        data = json.dumps(body, separators=(",", ":")).encode()
        req = urllib.request.Request(self.base + path, data=data, method="POST", headers=dict(
            {"Content-Type": "application/json", "Accept": "application/json"}, **headers))
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                if path == BCA_PATH_TOKEN:
                    self._learn_clock(r.headers)
                out = json.loads(r.read().decode() or "{}")
        except urllib.error.HTTPError as e:
            if path == BCA_PATH_TOKEN:
                self._learn_clock(e.headers)
            try:
                out = json.loads(e.read().decode() or "{}")
            except Exception:
                raise QrisError(f"BCA HTTP {e.code}") from e
        except Exception as e:
            raise QrisError(f"tidak bisa terhubung ke BCA ({e})") from e
        code = str(out.get("responseCode", ""))
        if not code.startswith("200"):
            msg = f"BCA {code} {out.get('responseMessage', '')}".strip()
            if "Unknown client" in msg and code[3:5] != "73":      # not the token call
                msg += (f" (CHANNEL-ID {BCA_CHANNEL_ID} + X-PARTNER-ID "
                        f"'{BCA_PARTNER_ID or 'KOSONG'}' tidak cocok dengan data BCA)")
            err = QrisError(msg)
            err.bca_code = code
            raise err
        return out

    def _access_token(self):
        with self._lock:
            if self._token and time.time() < self._token_until:
                return self._token
        ts = self._timestamp()
        out = self._post(BCA_PATH_TOKEN, {"grantType": "client_credentials"}, {
            "X-TIMESTAMP": ts, "X-CLIENT-KEY": BCA_CLIENT_ID,
            "X-SIGNATURE": self._rsa_sign(f"{BCA_CLIENT_ID}|{ts}".encode())})
        token = out.get("accessToken")
        if not token:
            raise QrisError("BCA: tidak dapat access token")
        with self._lock:
            self._token = token
            self._token_until = time.time() + max(60, int(out.get("expiresIn") or 900) - 60)
        return token

    def _call(self, path, body):
        import base64, hashlib, hmac
        token = self._access_token()
        ts = self._timestamp()
        minified = json.dumps(body, separators=(",", ":"))
        digest = hashlib.sha256(minified.encode()).hexdigest().lower()
        sig = hmac.new(BCA_CLIENT_SECRET.encode(),
                       f"POST:{path}:{token}:{digest}:{ts}".encode(), hashlib.sha512).digest()
        with self._lock:
            self._ext = (self._ext + 1) % 1000
            # X-EXTERNAL-ID: numeric, 32 (or 36) digits, unique within the day.
            ext = f"{int(time.time() * 1000):013d}{self._ext:03d}{random.randint(0, 10 ** 16 - 1):016d}"
        return self._post(path, body, {
            "Authorization": f"Bearer {token}", "X-TIMESTAMP": ts,
            "X-SIGNATURE": base64.b64encode(sig).decode(), "X-PARTNER-ID": BCA_PARTNER_ID,
            "X-EXTERNAL-ID": ext, "CHANNEL-ID": BCA_CHANNEL_ID})

    @staticmethod
    def _pref_for(order_id):
        """partnerReferenceNo for an order: digits only, like BCA's own examples
        ("2024090100000000000001"); BCA's sandbox refuses letters (4004700). The booth's
        NEO-<yyyymmddHHMMSS>-<hex> id becomes <yyyymmddHHMMSS><hex as 8 digits> (22 digits),
        so it can always be worked out again from the order id."""
        m = re.fullmatch(r"[A-Za-z]*-?(\d{14})-([0-9a-fA-F]{1,8})", order_id or "")
        if m:
            return m.group(1) + f"{int(m.group(2), 16) % 10 ** 8:08d}"
        import hashlib
        return str(int(hashlib.sha256((order_id or "").encode()).hexdigest(), 16))[:22]

    def charge(self, order_id, amount):
        amount = int(amount)
        if self.mock:
            LOG.info(f"[QRIS-BCA] MOCK charge {order_id} Rp{amount}")
            return {"qr_string": f"MOCK-QRIS-BCA|{order_id}|{amount}|BUKAN-PEMBAYARAN-ASLI",
                    "qr_url": None}
        # validityPeriod: see SEND_VALIDITY. Without it the QR lasts BCA's default.
        if self.SEND_VALIDITY:
            valid_s = max(self.MIN_VALIDITY_S, int(PAYMENT_TIMEOUT_MINUTES) * 60 + 20)
            validity = (self._now() + datetime.timedelta(seconds=valid_s)) \
                .strftime("%Y-%m-%dT%H:%M:%S+07:00")
        else:
            valid_s, validity = self.DEFAULT_VALIDITY_S, None
        sent_at = time.time()
        pref = self._pref_for(order_id)
        self._prefs[order_id] = pref
        body = {
            "partnerReferenceNo": pref,
            "amount": {"value": f"{amount}.00", "currency": "IDR"},
            "merchantId": self.merchant_id,
            "terminalId": self.terminal_id,
        }
        if validity:
            body["validityPeriod"] = validity
        body["additionalInfo"] = {"qrOption": "C"}       # QR content (default is an image only)
        try:
            out = self._call(BCA_PATH_GENERATE, body)
        except QrisError as e:
            if "validityPeriod" in str(e):
                pc = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=7)))
                LOG.error(f"[QRIS-BCA] validityPeriod ditolak: dikirim {validity or '(tidak dikirim)'}; jam PC "
                          f"{pc:%Y-%m-%d %H:%M:%S} WIB; koreksi jam {self._skew:+.0f} detik; "
                          f"versi {APP_VERSION}. Jalankan: py tools\\bca_test.py --validity-scan")
            raise
        if not out.get("qrContent"):
            raise QrisError("respon BCA tanpa QR")
        self._refs[order_id] = out.get("referenceNo") or ""
        self._expires[order_id] = sent_at + valid_s
        LOG.info(f"[QRIS-BCA] charge {order_id} (partnerReferenceNo {pref}) Rp{amount} "
                 f"ref={self._refs[order_id]}")
        return {"qr_string": out["qrContent"], "qr_url": None}

    def status(self, order_id):
        if self.mock:
            with self._lock:
                return "settlement" if order_id in self._mock_paid else "pending"
        pref = self._prefs.get(order_id) or self._pref_for(order_id)
        body = {"originalPartnerReferenceNo": pref, "serviceCode": BCA_SERVICE_CODE,
                "merchantId": self.merchant_id,
                "additionalInfo": {"terminalId": self.terminal_id}}
        if self._refs.get(order_id):
            body["originalReferenceNo"] = self._refs[order_id]
        try:
            out = self._call(BCA_PATH_QUERY, body)
        except QrisError as e:
            if getattr(e, "bca_code", "") == "4035100":         # Transaction Expired
                return "expire"
            raise
        self._details[order_id] = out
        return self.STATUS.get(str(out.get("latestTransactionStatus", "")), "pending")

    def detail(self, order_id):
        """approval_code / transaction_id for orders.apprcode, like Midtrans."""
        if self.mock:
            return {"transaction_id": f"MOCK-{order_id}", "approval_code": "", "issuer": "mock"}
        d = self._details.get(order_id) or {}
        info = d.get("additionalInfo") or {}
        return {"approval_code": str(d.get("approvalCode") or info.get("approvalCode") or ""),
                "transaction_id": str(d.get("originalReferenceNo") or self._refs.get(order_id) or ""),
                "issuer": str(info.get("issuerName") or d.get("issuerName") or "")}

    def cancel(self, order_id):
        pass                        # a BCA QR simply expires (watched until then)

    def mark_mock_paid(self, order_id):
        with self._lock:
            self._mock_paid.add(order_id)

    def payable_for(self, order_id):
        """Seconds this order's QR can still be paid (0 = expired / unknown)."""
        if self.mock:
            return 0
        return max(0, int(self._expires.get(order_id, 0) - time.time()))


def _payment_cfg():
    return CONFIG.get("payment", {}) or {}


def _session_limit(key):
    """Seconds allowed for a session phase (config "session_timer", minutes); 0 = none."""
    try:
        v = float((CONFIG.get("session_timer", {}) or {}).get(key, 0) or 0)
    except (TypeError, ValueError):
        v = 0
    return int(v * 60) if v > 0 else 0


def coupon_mode():
    """config.json "payment": {"mode": "coupon"} -> code from the website, no QRIS."""
    return str(_payment_cfg().get("mode", "qris")).strip().lower() in ("coupon", "kupon", "code")


class SplitQrisClient:
    """BCA and Midtrans together (on by itself when both have keys): each payment
    goes to Midtrans with a chance of MIDTRANS_SHARE_PERCENT (default 5), otherwise to
    BCA. When the chosen one cannot make a QR the other is tried, so the customer can
    still pay. Every payment is recorded exactly like with one provider, plus which
    provider took it (payment info "provider", session record "payment_provider")."""
    PAID = QrisClient.PAID
    FAILED = QrisClient.FAILED

    def __init__(self, share_percent=5, bca=None, midtrans=None):
        self.bca = bca or BcaQrisClient()
        self.midtrans = midtrans or QrisClient()
        try:
            self.share = max(0.0, min(100.0, float(share_percent)))
        except (TypeError, ValueError):
            self.share = 5.0
        self._by_order = {}
        self._current = None
        live = [c.PROVIDER for c in (self.bca, self.midtrans) if not c.mock]
        LOG.info(f"[QRIS] BCA + Midtrans: Midtrans {self.share:g}; "
                 f"live: {', '.join(live) or 'none (demo QR)'}")

    @property
    def mock(self):
        return self.bca.mock and self.midtrans.mock

    @property
    def production(self):
        return (self._current or self.bca).production

    @property
    def GRACE_S(self):
        return int(getattr(self._current or self.bca, "GRACE_S", 6))

    def _order(self):
        """Clients to try, first choice first. Only live ones (no demo QR next to a real
        one); with a single live provider every payment goes there."""
        live = [c for c in (self.bca, self.midtrans) if not c.mock]
        if not live:
            return [self.bca]
        if len(live) == 1:
            return live
        first = self.midtrans if random.random() * 100 < self.share else self.bca
        return [first, self.bca if first is self.midtrans else self.midtrans]

    def _client(self, order_id):
        return self._by_order.get(order_id) or self._current or self.bca

    def provider_for(self, order_id):
        return self._client(order_id).PROVIDER

    def charge(self, order_id, amount):
        last = None
        for client in self._order():
            try:
                res = client.charge(order_id, amount)
            except Exception as e:
                last = e
                LOG.warning(f"[QRIS] {client.PROVIDER} could not make the QR for {order_id} ({e}), "
                            f"trying the other provider")
                continue
            self._by_order[order_id] = self._current = client
            LOG.info(f"[QRIS] {order_id} via {client.PROVIDER}")
            return res
        raise last or QrisError("tidak ada penyedia QRIS yang bisa dipakai")

    def status(self, order_id):
        return self._client(order_id).status(order_id)

    def detail(self, order_id):
        return self._client(order_id).detail(order_id)

    def cancel(self, order_id):
        return self._client(order_id).cancel(order_id)

    def mark_mock_paid(self, order_id):
        return self._client(order_id).mark_mock_paid(order_id)

    def payable_for(self, order_id):
        f = getattr(self._client(order_id), "payable_for", None)
        return f(order_id) if f else 0


def make_qris_client():
    """Both BCA and Midtrans have keys: both on together (SplitQrisClient). Only one
    has keys: that one. Neither: demo QR of the provider chosen in Settings."""
    bca, midtrans = BcaQrisClient(), QrisClient()
    if not bca.mock and not midtrans.mock:
        return SplitQrisClient(MIDTRANS_SHARE_PERCENT, bca=bca, midtrans=midtrans)
    if not bca.mock:
        return bca
    if not midtrans.mock:
        return midtrans
    provider = str(_payment_cfg().get("qris_provider", "midtrans")).strip().lower()
    return bca if provider == "bca" else midtrans


def coupon_result_from(status, data, err, path="/booth/coupon"):
    """(status, data, error) from the bridge's POST /booth/coupon ->
    ("ok", data) / ("not_found" | "not_paid", message) / ("error", message)."""
    if status == 200 and isinstance(data, dict) and data.get("valid"):
        return "ok", data
    if status in (404, 409) and isinstance(data, dict) and "valid" in data:
        reason = data.get("reason")
        return (reason if reason in ("not_paid", "used") else "not_found"), \
            data.get("message") or "Kode tidak ditemukan"
    hint = _body_hint((err or "").encode("utf-8")) if err else json.dumps(data)[:200]
    LOG.warning(f"[COUPON] {path} failed: HTTP {status}: {hint}")
    why = {0: "tidak tersambung ke website", 401: "API key beda",
           404: f"route {path} belum ada di website", 419: "sesi web kedaluwarsa",
           500: "error di server/database"}.get(status, f"HTTP {status}")
    return "error", f"Kode belum bisa dicek ({why})"


def _price(layout_def, key):
    """Price setting for a layout: the layout's own value from config.json
    "layouts" (or the product list), else config.json "pricing"."""
    layout_def = layout_def or {}
    v = layout_def.get(key)
    if v is None or v == "":
        v = (CONFIG.get("pricing", {}) or {}).get(key, 0)
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


def _qris_price(layout_def):
    """Package price for this layout."""
    return _price(layout_def, "price")


def _free_photos(layout_def, poses):
    """Photos a customer may keep for free: the layout's "free_photos", else
    poses + bonus shots (config "extra_shots")."""
    return (_price(layout_def, "free_photos")
            or int(poses) + max(0, int(CONFIG.get("extra_shots", 0) or 0)))


# ================= PRODUCTS (online list from your cPanel domain) =================
# URL of server/neophoto/products.php uploaded to your hosting, e.g.
#   "https://namadomainkamu.com/neophoto/products.php"
# Empty = use "layouts" from config.json like before.
PRODUCTS_URL = ""
PRODUCTS_REFRESH_MIN = 10          # re-read the list every N minutes
PRODUCTS_CACHE = BASE_DIR / "products_cache.json"   # last good list, for offline


def _product_to_layout(p, base_by_id):
    """One row of products.php -> the layout dict the app uses."""
    pid = str(p.get("id", "")).strip()
    base = dict(base_by_id.get(pid, {}))
    poses = int(p.get("poses") or base.get("poses") or 4)
    lay = base
    lay.update({
        "id":                pid,
        "name":              p.get("name") or base.get("name") or pid,
        "type":              p.get("type") or "",
        "poses":             poses,
        "frame_dir":         p.get("frame_dir") or base.get("frame_dir") or "frames",
        "cut":               p.get("cut") or base.get("cut") or "none",
        "price":             int(p.get("price") or 0),
        "free_photos":       int(p.get("free_photos") or poses),
        "bonus_price":       int(p.get("bonus_price") or 0),
        "extra_print_price": int(p.get("extra_print_price") or 0),
    })
    if p.get("paper_name"):
        lay["paper_name"] = p["paper_name"]
    return lay


def fetch_products(timeout=5):
    """Download the product list. Returns a list of layout dicts or None."""
    if not PRODUCTS_URL:
        return None
    import urllib.request
    try:
        req = urllib.request.Request(PRODUCTS_URL, headers={"Accept": "application/json",
                                                            "User-Agent": "NeoPhoto"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read().decode("utf-8-sig"))
        rows = data.get("products", data) if isinstance(data, dict) else data
        base = {str(l.get("id")): l for l in CONFIG.get("layouts", [])}
        out = [_product_to_layout(p, base) for p in rows
               if str(p.get("active", 1)) not in ("0", "false", "False")]
        if not out:
            raise ValueError("empty product list")
        try:
            PRODUCTS_CACHE.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
        except Exception as e:
            LOG.warning(f"[PRODUCTS] cache write failed: {e}")
        LOG.info(f"[PRODUCTS] {len(out)} product(s) from {PRODUCTS_URL}")
        return out
    except Exception as e:
        LOG.warning(f"[PRODUCTS] could not load {PRODUCTS_URL}: {e}")
        return None


# Shared product list: products.json in the app's own Drive folder, written from
# Menu Admin > Atur Produk on any booth; kept here for offline use.
PRODUCTS_CENTRAL = BASE_DIR / "products_central.json"
PRODUCTS_CENTRAL_NAME = "products.json"
UPDATE_INFO_NAME = "update.json"      # written by tools/publish_update.py
_UPDATED_FROM = ""                    # set by --updated-from= on the first start after an update


def _wait_for_old_app():
    """First start after an update (--wait-pid=<old app, launcher> --updated-from=<old version>):
    wait until the old app has closed (it releases the camera), then tidy _update/.
    Runs before the window and the camera exist."""
    global _UPDATED_FROM
    args = dict(a[2:].split("=", 1) for a in sys.argv[1:] if a.startswith("--") and "=" in a)
    if "wait-pid" not in args:
        return
    _UPDATED_FROM = args.get("updated-from", "") or "?"
    pids = [int(p) for p in args["wait-pid"].split(",") if p.strip().isdigit()]
    stem = Path(sys.executable).stem
    LOG.info(f"[UPDATE] started after an update from {_UPDATED_FROM} (loaded fine); "
             f"telling the old app, then waiting for it {pids}")
    if args.get("ready-file"):
        try:
            Path(args["ready-file"]).write_text(f"ready {APP_VERSION}", encoding="ascii")
        except OSError as e:
            LOG.error(f"[UPDATE] could not write {args['ready-file']}: {e}")
    for i, pid in enumerate(pids):
        # The app (first pid) closes within ~45 s (camera, video); its launcher just tidies up.
        gone = remote_sync.wait_pid(pid, 75 if i == 0 else 30, stem, terminate=(i == 0))
        LOG.info(f"[UPDATE] old pid {pid}: {'closed' if gone else 'still running'}")
    import shutil
    upd = BASE_DIR / remote_sync.UPDATE_DIR
    shutil.rmtree(upd / "new", ignore_errors=True)
    leftovers = (list(upd.glob("*.zip")) + list(upd.glob("ready-*.txt"))
                 + [upd / "apply_update.bat", upd / "result.txt"])
    for f in leftovers:                   # zips and files of the old script-based update
        try:
            f.unlink()
        except OSError:
            pass
    prevs = sorted(upd.glob(f"{stem}.prev-*.exe"), key=lambda f: f.stat().st_mtime, reverse=True)
    for old in prevs[1:]:                 # keep only the newest previous exe
        try:
            old.unlink()
        except OSError:
            pass
PRODUCT_FIELDS = ("name", "poses", "frame_dir", "cut", "paper_name", "price", "free_photos",
                  "bonus_price", "extra_print_price", "active", "booth_sale")


def _central_products():
    try:
        data = json.loads(PRODUCTS_CENTRAL.read_text(encoding="utf-8"))
        rows = data.get("products") if isinstance(data, dict) else data
        return [dict(p) for p in rows if isinstance(p, dict) and str(p.get("id", "")).strip()] or None
    except FileNotFoundError:
        return None
    except Exception as e:
        LOG.warning(f"[PRODUCTS] {PRODUCTS_CENTRAL.name} unreadable: {e}")
        return None


def base_products():
    """The shared list before this booth's own changes (inactive ones included)."""
    central = _central_products()
    if central:
        return central
    return _legacy_products()


def apply_product_overrides(base):
    """base + config "product_overrides" (changed fields, booth-only products)."""
    over = CONFIG.get("product_overrides") or {}
    out, seen = [], set()
    for p in base:
        pid = str(p.get("id"))
        q = dict(p)
        q.update(over.get(pid) or {})
        out.append(q)
        seen.add(pid)
    for pid, extra in over.items():
        if pid not in seen and isinstance(extra, dict) and extra.get("name"):
            out.append(dict(extra, id=pid))
    return out


def _is_active(p):
    return str(p.get("active", True)) not in ("0", "false", "False", "")


def sold_at_booth(p):
    """False for packages sold only at the cashier website: the machine does not offer them
    for QRIS, the customer comes with a code (coupon) instead. Product field "booth_sale";
    when it is not set, BigRoom packages are cashier-only."""
    v = p.get("booth_sale")
    if v is None or v == "":
        return "bigroom" not in str(p.get("name", "")).lower().replace(" ", "")
    return str(v) not in ("0", "false", "False")


def frame_product_check(products, synced_folders):
    """Lines for the "Update frame" popup: which frame folder each package on this machine
    uses and how many frames it has, packages whose folder is empty, and folders from
    Drive that no package uses (their frames never show up on the machine)."""
    def norm(d):
        return str(d or "").replace("\\", "/").strip().strip("/").lower()
    lines, used = [], set()
    for p in products:
        rel = str(p.get("frame_dir") or "frames").replace("\\", "/").strip()
        used.add(norm(rel))
        folder = BASE_DIR / rel
        n = len(list(folder.glob("*.png"))) if folder.is_dir() else 0
        lines.append(f"  \u2022 {p.get('name') or p.get('id')}: {rel} ({n} frame)"
                     + ("" if n else " - KOSONG, frame tidak akan muncul"))
        LOG.info(f"[FRAMES] paket {p.get('id')} {p.get('name')!r}: {rel}, {n} frame")
    unused = [f for f in synced_folders if norm("frames/" + f) not in used]
    if unused:
        lines.append(f"  \u2022 Folder Drive belum dipakai paket mana pun: {', '.join(unused)} "
                     f"(Menu Admin > Atur Produk > Folder frame)")
        LOG.warning(f"[FRAMES] folder tidak dipakai paket: {', '.join(unused)}")
    return ([f"Paket di mesin ({len(products)}):"] + lines) if products else ["Paket di mesin: tidak ada"]


def store_central_products(products):
    """Save a shared list fetched from (or sent to) Drive as the local copy."""
    tmp = PRODUCTS_CENTRAL.with_suffix(".tmp")
    tmp.write_text(json.dumps({"products": products}, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(PRODUCTS_CENTRAL)


def load_products():
    """Shared list (Drive copy, else products.php / config.json) + this booth's changes,
    active products only."""
    return [p for p in apply_product_overrides(base_products()) if _is_active(p)]


def _legacy_products():
    """Online list -> last cached list -> config.json layouts."""
    live = fetch_products()
    if live:
        return live
    if PRODUCTS_URL and PRODUCTS_CACHE.exists():
        try:
            cached = json.loads(PRODUCTS_CACHE.read_text(encoding="utf-8"))
            if cached:
                LOG.info(f"[PRODUCTS] offline: using cached list ({len(cached)})")
                return cached
        except Exception as e:
            LOG.warning(f"[PRODUCTS] cache unreadable: {e}")
    return list(CONFIG.get("layouts", []))


def _rp(n):
    return f"Rp{int(n):,}".replace(",", ".")


# ================= SESSIONS DATABASE (website NEO PHOTO) =================
# URL of server/booth-api/booth_session.php uploaded next to the Laravel site, e.g.
#   "https://neophoto.example/booth_session.php"
# Empty = sessions are not uploaded. SESSIONS_API_KEY must equal BOOTH_API_KEY
# in booth_config.php on the server. Fill both in on the booth PC before building.
SESSIONS_URL = "https://neophotoindonesia.my.id"
SESSIONS_API_KEY = ""
# Preferred: the Laravel site itself, reached through a hidden browser so the
# hosting's anti-bot check (Imunify360) lets the booth through. Set the site's
# base URL, e.g. "https://neophotoindonesia.my.id" (routes /booth/bridge,
# /booth/session, /booth/promo from server/laravel). When set, SESSIONS_URL is
# not used. SESSIONS_API_KEY must equal BOOTH_API_KEY in the site's .env.
BOOTH_SITE_URL = "https://neophotoindonesia.my.id"
# Backup site on another domain (e.g. behind Cloudflare), same Laravel app and the same
# BOOTH_API_KEY: used by itself while the main site can't be reached. Can also be set
# without a new exe: Setting > "URL website cadangan" (config website.backup_url).
BOOTH_SITE_URL_BACKUP = "https://mainserver.neophotoindonesia.my.id"


def _site_urls():
    """Main site first, then the backup site(s), without repeats."""
    cfg = (CONFIG.get("website", {}) or {}) if isinstance(CONFIG, dict) else {}
    out = []
    for u in [BOOTH_SITE_URL, BOOTH_SITE_URL_BACKUP] + str(cfg.get("backup_url", "") or "").split(","):
        u = _site_url(u)
        if u and u not in out:
            out.append(u)
    return out


def _site_url(url):
    """"neophotoindonesia.my.id" -> "https://neophotoindonesia.my.id" (the hidden
    browser, unlike a normal one, does not add the https:// itself)."""
    url = (url or "").strip().rstrip("/")
    if url and "://" not in url:
        url = "https://" + url
    return url


_bridge_flush = None        # set by MainWindow when the hidden browser is used
SESSIONS_QUEUE = BASE_DIR / "pending_sessions.json"   # waits here while offline
_sessions_lock = threading.Lock()


def _read_session_queue():
    try:
        data = json.loads(SESSIONS_QUEUE.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except FileNotFoundError:
        return []
    except Exception as e:
        LOG.warning(f"[DB] queue unreadable: {e}")
        return []


def _write_session_queue(items):
    try:
        if items:
            tmp = SESSIONS_QUEUE.with_suffix(".tmp")
            tmp.write_text(json.dumps(items, ensure_ascii=False), encoding="utf-8")
            _os.replace(tmp, SESSIONS_QUEUE)
        elif SESSIONS_QUEUE.exists():
            SESSIONS_QUEUE.unlink()
    except Exception as e:
        LOG.error(f"[DB] queue write failed: {e}")


SOFTFILE_QUEUE = BASE_DIR / "pending_softfile.json"   # page links not sent yet, folders removed
_softfile_lock = threading.Lock()
_SOFTFILE_ALPHABET = "23456789abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ"


def _softfile_cfg():
    return CONFIG.get("softfile", {}) or {}


def _softfile_page_on():
    """QR -> website soft file page (needs the website connection)."""
    return bool(_softfile_cfg().get("page", True)) and bool(BOOTH_SITE_URL)


def _softfile_code():
    """Short code for <site>/s/<code>: 9 characters, no look-alikes (0/O, 1/l/I)."""
    import secrets
    return "".join(secrets.choice(_SOFTFILE_ALPHABET) for _ in range(9))


def _read_softfile_queue():
    try:
        data = json.loads(SOFTFILE_QUEUE.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {"register": list(data.get("register") or []),
                    "deleted": list(data.get("deleted") or [])}
    except FileNotFoundError:
        pass
    except Exception as e:
        LOG.warning(f"[SOFTFILE] queue unreadable: {e}")
    return {"register": [], "deleted": []}


def _write_softfile_queue(q):
    try:
        if q.get("register") or q.get("deleted"):
            tmp = SOFTFILE_QUEUE.with_suffix(".tmp")
            tmp.write_text(json.dumps(q, ensure_ascii=False), encoding="utf-8")
            _os.replace(tmp, SOFTFILE_QUEUE)
        elif SOFTFILE_QUEUE.exists():
            SOFTFILE_QUEUE.unlink()
    except Exception as e:
        LOG.error(f"[SOFTFILE] queue write failed: {e}")


def _softfile_queue_edit(fn):
    """Change the queue file under the lock: fn(queue) edits it in place."""
    with _softfile_lock:
        q = _read_softfile_queue()
        fn(q)
        _write_softfile_queue(q)
        return q


def queue_session_upload(record):
    """Save the session record, then try to send it (background)."""
    if not (SESSIONS_URL or BOOTH_SITE_URL):
        LOG.info("[DB] SESSIONS_URL / BOOTH_SITE_URL empty, session not uploaded")
        return
    with _sessions_lock:
        items = [r for r in _read_session_queue() if r.get("session_id") != record.get("session_id")]
        items.append(record)
        _write_session_queue(items)
    if _bridge_flush is not None:
        QTimer.singleShot(0, _bridge_flush)
    else:
        threading.Thread(target=flush_session_uploads, daemon=True).start()


def _body_hint(raw):
    """Short, single-line description of an unexpected HTTP body for the log."""
    text = (raw or b"")[:400].decode("utf-8", "replace")
    if not text.strip():
        return "(empty body)"
    low = text.lower()
    if "wsidchk" in low or "one moment, please" in low:
        return ("hosting bot-protection page (Imunify360 'One moment, please'): ask the host to "
                "exclude /booth_*.php from anti-bot protection")
    if "just a moment" in low or "cf-chl" in low or "cloudflare" in low:
        return "Cloudflare challenge page (turn off Bot Fight Mode / add a WAF skip rule)"
    return " ".join(text.split())[:200]


def _promo_url():
    """booth_promo.php sits next to booth_session.php."""
    if not SESSIONS_URL:
        return ""
    return SESSIONS_URL.rsplit("/", 1)[0] + "/booth_promo.php"


def check_promo_code(code, timeout=8):
    """Ask the website whether a promo code is valid.
    Returns ("ok", promo) / ("invalid", message) / ("error", message)."""
    url = _promo_url()
    if not url:
        return "error", "Kode promo belum bisa dipakai di mesin ini"
    import urllib.request
    import urllib.error
    try:
        req = urllib.request.Request(
            url, data=json.dumps({"code": code}).encode("utf-8"), method="POST",
            headers={"Content-Type": "application/json", "X-Api-Key": SESSIONS_API_KEY,
                     "User-Agent": "NeoPhoto"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read()
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except ValueError:
            LOG.warning(f"[PROMO] {url} answered HTTP 200 but not JSON: {_body_hint(raw)}")
            return "error", "Kode promo belum bisa dicek (server balas bukan JSON)"
        if data.get("valid"):
            return "ok", data
        return "invalid", data.get("message") or "Kode promo tidak berlaku"
    except urllib.error.HTTPError as e:
        raw = e.read()[:300]
        try:
            data = json.loads(raw.decode("utf-8"))
        except Exception:
            data = None
        if e.code in (404, 409) and isinstance(data, dict) and "valid" in data:
            LOG.info(f"[PROMO] {code}: {data.get('message')}")
            return "invalid", data.get("message") or "Kode promo tidak berlaku"
        # Not an answer from booth_promo.php: file missing, wrong key, server error.
        LOG.warning(f"[PROMO] check failed: HTTP {e.code} from {url}: {raw!r}")
        why = {401: "API key beda", 404: "booth_promo.php belum ada di server",
               500: "error di server/database"}.get(e.code, f"HTTP {e.code}")
        return "error", f"Kode promo belum bisa dicek ({why})"
    except Exception as e:
        LOG.warning(f"[PROMO] check failed ({url}): {e}")
        return "error", "Kode promo belum bisa dicek (internet?), coba lagi ya"


def promo_result_from(status, data, err):
    """(status, data, error) from the hidden-browser bridge -> like check_promo_code()."""
    if status == 200 and isinstance(data, dict) and data.get("valid"):
        return "ok", data
    if status in (404, 409) and isinstance(data, dict) and "valid" in data:
        return "invalid", data.get("message") or "Kode promo tidak berlaku"
    hint = _body_hint((err or "").encode("utf-8")) if err else json.dumps(data)[:200]
    LOG.warning(f"[PROMO] bridge check failed: HTTP {status}: {hint}")
    why = {0: "tidak tersambung ke website", 401: "API key beda", 404: "route /booth/promo belum ada",
           419: "sesi web kedaluwarsa", 500: "error di server/database"}.get(status, f"HTTP {status}")
    return "error", f"Kode promo belum bisa dicek ({why})"


def promo_discount(promo, price):
    """Rupiah off the package price for a promo from check_promo_code()."""
    if not promo or price <= 0:
        return 0
    amount = int(promo.get("diskon") or 0)
    if promo.get("percent"):
        amount = price * min(100, amount) // 100
    return max(0, min(price, amount))


def flush_session_uploads():
    """Send every queued record; keep the ones that could not be sent."""
    if not SESSIONS_URL or not _sessions_lock.acquire(blocking=False):
        return
    try:
        import urllib.request
        import urllib.error
        items = _read_session_queue()
        if not items:
            return
        left = []
        for rec in items:
            try:
                req = urllib.request.Request(
                    SESSIONS_URL, data=json.dumps(rec).encode("utf-8"), method="POST",
                    headers={"Content-Type": "application/json", "X-Api-Key": SESSIONS_API_KEY,
                             "User-Agent": "NeoPhoto"})
                with urllib.request.urlopen(req, timeout=15) as r:
                    raw = r.read()
                try:
                    ok = bool(json.loads(raw.decode("utf-8-sig")).get("ok"))
                except (ValueError, AttributeError):
                    ok = False
                if not ok:
                    # e.g. a Cloudflare challenge or a Laravel page: not saved, keep it.
                    LOG.warning(f"[DB] {SESSIONS_URL} answered without ok=true, will retry: "
                                f"{_body_hint(raw)}")
                    left.append(rec)
                    continue
                LOG.info(f"[DB] uploaded session {rec.get('session_id')}")
            except urllib.error.HTTPError as e:
                if e.code == 400:      # malformed record: retrying won't help
                    LOG.error(f"[DB] session {rec.get('session_id')} rejected: {e.read()[:200]!r}")
                else:
                    LOG.warning(f"[DB] upload failed (HTTP {e.code}), will retry")
                    left.append(rec)
            except Exception as e:
                LOG.warning(f"[DB] upload failed ({e}), will retry")
                left.append(rec)
        _write_session_queue(left)
    finally:
        _sessions_lock.release()


# ================= SESSION STATS =================
STATS_FILE = BASE_DIR / "session_stats.json"
CODES_FILE = BASE_DIR / "codes.json"


def _load_codes():
    """Load codes file. Format:
       {"codes": {"123456789": {"used": false, "used_at": null}, ...}}
       If file missing → create empty + warn admin to add codes."""
    if not CODES_FILE.exists():
        try:
            with open(CODES_FILE, "w", encoding="utf-8") as f:
                json.dump({"codes": {}}, f, indent=2, ensure_ascii=False)
            LOG.warning(f"[CODES] no codes.json — created empty at {CODES_FILE}")
        except Exception as e:
            LOG.error(f"[CODES] cannot create {CODES_FILE}: {e}")
        return {"codes": {}}
    try:
        with open(CODES_FILE, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
        if "codes" not in data:
            data = {"codes": {}}
        return data
    except Exception as e:
        LOG.error(f"[CODES] read failed: {e}")
        return {"codes": {}}


def _check_and_use_code(code):
    """Returns:
       - 'ok'        : code valid + unused → marked used
       - 'used'      : code valid but already used
       - 'invalid'   : code not in file
       - 'error'     : file read/write failed"""
    code = str(code).strip()
    if not code:
        return "invalid"
    data = _load_codes()
    codes = data.get("codes", {})
    if code not in codes:
        return "invalid"
    entry = codes[code]
    # Normalize: entry can be bool, dict, or null.
    if isinstance(entry, dict):
        if entry.get("used"):
            return "used"
        entry["used"] = True
        entry["used_at"] = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    else:
        if entry is True:
            return "used"
        codes[code] = {"used": True,
                       "used_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    try:
        with open(CODES_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
        LOG.info(f"[CODES] code {code} consumed")
        return "ok"
    except Exception as e:
        LOG.error(f"[CODES] write failed: {e}")
        return "error"



def _record_session(extra=None):
    """Append a full per-session log entry. Append-only: every session adds
    a timestamped row, never overwrites. Returns the updated stats dict.
    Lives next to the .exe; survives restarts."""
    now = datetime.datetime.now()
    stats = {"total": 0, "first_session": None, "last_session": None, "sessions": []}
    if STATS_FILE.exists():
        try:
            with open(STATS_FILE, "r", encoding="utf-8-sig") as f:
                stats = json.load(f)
        except Exception as e:
            LOG.warning(f"[STATS] read failed, resetting: {e}")
    if "sessions" not in stats or not isinstance(stats["sessions"], list):
        stats["sessions"] = []
    entry = {
        "n": int(stats.get("total", 0)) + 1,
        "timestamp": now.strftime("%Y-%m-%d %H:%M:%S"),
        "date": now.strftime("%Y-%m-%d"),
        "time": now.strftime("%H:%M:%S"),
    }
    if extra:
        entry.update(extra)
    stats["sessions"].append(entry)
    stats["total"] = entry["n"]
    if not stats.get("first_session"):
        stats["first_session"] = entry["timestamp"]
    stats["last_session"] = entry["timestamp"]
    try:
        with open(STATS_FILE, "w", encoding="utf-8") as f:
            json.dump(stats, f, indent=2, ensure_ascii=False)
        LOG.info(f"[STATS] session #{entry['n']} logged @ {entry['timestamp']}")
    except Exception as e:
        LOG.error(f"[STATS] write failed: {e}")
    return stats


def _detect_available_cameras(max_index=10):
    available = []
    LOG.info(f"[CAMERA] Scanning for available cameras (indices 0-{max_index-1})...")
    for idx in range(max_index):
        try:
            if platform.system() == "Windows":
                backends = [
                    (cv2.CAP_DSHOW, "DSHOW"),
                    (getattr(cv2, 'CAP_MEDIAFOUNDATION', None), "MediaFoundation"),
                    (getattr(cv2, "CAP_VFW", None), "VFW"),
                    (cv2.CAP_ANY, "ANY"),
                ]
                backends = [(b, n) for b, n in backends if b is not None]
            else:
                backends = [(cv2.CAP_ANY, "ANY")]
            for backend, backend_name in backends:
                cap = cv2.VideoCapture(idx, backend)
                if cap.isOpened():
                    ret, _ = cap.read()
                    if ret:
                        width = cap.get(cv2.CAP_PROP_FRAME_WIDTH)
                        height = cap.get(cv2.CAP_PROP_FRAME_HEIGHT)
                        LOG.info(f"[CAMERA] Index {idx} ({backend_name}): OK [{int(width)}x{int(height)}]")
                        if idx not in available:
                            available.append(idx)
                        cap.release()
                        break
                    cap.release()
        except Exception:
            pass
    if available:
        LOG.info(f"[CAMERA] Found {len(available)} camera(s) at index(es): {available}")
    else:
        LOG.warning("[CAMERA] No cameras detected!")
    return available

CONFIG.update(_load_app_config())

# ---- Seoul Pastel Pop palette ----
# Legacy keys are kept so older call sites still resolve: "yellow" is now
# the primary accent (pink) and "yellow_dk" its pressed shade.
# Warm paper + charcoal ink, one accent (terracotta). Keys keep their old names
# (pink = the accent, pink_soft = hairlines / tonal fills) so every screen follows.
ACCENT = "#C85A32"
COLORS = {
    "bg_dark":   "#F3EFEA", "bg_mid": "#F7F4F0", "bg_light": "#FAF8F5",
    "yellow":    ACCENT, "yellow_dk": "#A8461F", "white": "#FDFCFA",
    "ink":       "#1A1918", "muted": "#6F6A64", "danger": "#9E2B25",
    "success":   "#2A5C43", "border": "#DDD6CC",
    "pink":      ACCENT, "pink_dk": "#A8461F", "pink_soft": "#E4DDD3",
    "lilac":     "#B8AA98", "lilac_dk": "#8E806D", "lilac_soft": "#EEE8DF",
    "mint":      "#9DB3A2", "mint_dk": "#2A5C43", "mint_soft": "#E6ECE5",
    "butter":    "#E9D9B6", "cream": "#FAF8F5", "blush": "#F3EFEA",
    "ink_soft":  "#5E5953", "card": "#FDFCFA",
}

# Old hard-coded pastel colours in style sheets -> the paper palette.
_HEX_MAP = {
    "#FFC2D8": "#D9D1C5", "#FFE1EC": "#EEE8DF", "#FF9CC0": "#B8AA98", "#FFB3CD": "#C9BFB2",
    "#7A6488": "#5E5953", "#3B2A4A": "#1A1918", "#FFF0F5": "#F3EFEA", "#FFFFFF": "#FDFCFA",
    "#FFF7F2": "#FAF8F5", "#FFE4EC": "#F3EFEA", "#FFD6E5": "#E4DDD3", "#FF6FA3": ACCENT,
    "#F0508A": "#A8461F", "#EFE3EA": "#E9E3DA", "#C4B2C0": "#B5ACA1", "#4CC9A8": "#2A5C43",
    "#3BB394": "#234D38", "#241A2C": "#1A1918", "#F4ECF0": "#F1ECE5", "#D9C9D3": "#D3CBC0",
    "#FF5A6E": "#9E2B25", "#F3D6E2": "#DDD6CC",
}

# Resolved by _setup_fonts() once QApplication exists. Drop .ttf/.otf files
# into fonts/ (ships Fredoka for titles + Nunito for text, both OFL).
FONT_UI = "Segoe UI"
FONT_DISPLAY = "Segoe UI"
FONT_MONO = "Consolas"


def _setup_fonts(app):
    global FONT_UI, FONT_DISPLAY, FONT_MONO
    fdir = BASE_DIR / "fonts"
    if fdir.exists():
        for f in sorted(list(fdir.glob("*.ttf")) + list(fdir.glob("*.otf"))):
            if QFontDatabase.addApplicationFont(str(f)) < 0:
                LOG.warning(f"[FONT] failed to load {f.name}")
    fams = set(QFontDatabase().families())

    def _pick(*names):
        for n in names:
            if n in fams:
                return n
        return "Segoe UI"
    # Fun, rounded photobooth type: Fredoka for titles and numbers, Nunito for text.
    FONT_UI = _pick("Nunito", "Poppins", "Quicksand", "Segoe UI")
    FONT_DISPLAY = _pick("Fredoka", "Poppins", "Segoe UI Black", "Segoe UI")
    FONT_MONO = FONT_DISPLAY          # figures (prices, timers, counters) in Fredoka too
    app.setFont(QFont(FONT_UI, 11))
    LOG.info(f"[FONT] ui={FONT_UI!r} display={FONT_DISPLAY!r} mono={FONT_MONO!r}")


def _install_restyle():
    """Every style sheet goes through here: paper palette, flat accent instead of
    gradients, restrained corners (<= 6px), hairline borders, modest tracking on
    uppercase tags, and a 1px press for buttons."""
    import re
    grad = re.compile(r"qlineargradient\(\s*x1:[^,]*,\s*y1:[^,]*,\s*x2:[^,]*,\s*y2:[^,]*,\s*"
                      r"stop:0\s+([^,]+?)\s*,\s*stop:1\s+[^)]+\)")
    hexes = re.compile("|".join(re.escape(h) for h in _HEX_MAP), re.IGNORECASE)
    radius = re.compile(r"border-radius:\s*(\d+)px")
    border = re.compile(r"(border(?:-[a-z]+)?:\s*)(\d+)px(\s+(?:solid|dashed))")
    tracked = re.compile(r"letter-spacing:\s*(\d+)px")

    def restyle(css):
        if not css:
            return css
        css = grad.sub(lambda m: m.group(1), css)
        css = hexes.sub(lambda m: _HEX_MAP[m.group(0).upper()], css)
        css = radius.sub(lambda m: f"border-radius: {min(int(m.group(1)), 6)}px", css)
        css = border.sub(lambda m: f"{m.group(1)}{1 if int(m.group(2)) <= 2 else 2}px{m.group(3)}", css)
        t = tracked.search(css)
        if t and int(t.group(1)) >= 3:               # tags: modest tracking
            css = tracked.sub("letter-spacing: 2px", css)
        if "QPushButton" in css and ":pressed" not in css:
            css += "\nQPushButton:pressed { margin-top: 1px; }"
        return css

    orig = QWidget.setStyleSheet
    QWidget.setStyleSheet = lambda self, css: orig(self, restyle(css))


def enable_touch_scroll(area):
    """Drag-to-scroll with a finger (or the mouse) anywhere in a QScrollArea, not
    only on its thin scrollbar. A short tap still clicks the button under it; once
    the finger moves, it scrolls instead. No rubber-band bounce at the ends."""
    vp = area.viewport()
    QScroller.grabGesture(vp, QScroller.LeftMouseButtonGesture)
    sc = QScroller.scroller(vp)
    props = sc.scrollerProperties()
    off = QScrollerProperties.OvershootAlwaysOff
    props.setScrollMetric(QScrollerProperties.HorizontalOvershootPolicy, off)
    props.setScrollMetric(QScrollerProperties.VerticalOvershootPolicy, off)
    props.setScrollMetric(QScrollerProperties.DragStartDistance, 0.003)   # metres, ~3 mm
    props.setScrollMetric(QScrollerProperties.MousePressEventDelay, 0.15)  # tap vs drag
    props.setScrollMetric(QScrollerProperties.DecelerationFactor, 0.35)
    sc.setScrollerProperties(props)


class OnScreenKeyboard(QWidget):
    """Touch keyboard that types into the last focused QLineEdit. The keys
    never take focus, so the cursor stays in the field being edited."""
    ROWS = ["1234567890", "qwertyuiop", "asdfghjkl", "zxcvbnm"]

    def __init__(self, parent=None):
        super().__init__(parent)
        self.target = None
        self._shift = False
        self._letter_btns = []
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(8)
        for r, row in enumerate(self.ROWS):
            line = QHBoxLayout()
            line.setSpacing(8)
            line.addStretch(1)
            if r == 3:
                self.btn_shift = self._key("\u21e7 Shift", self._toggle_shift, w=130)
                line.addWidget(self.btn_shift)
            for ch in row:
                b = self._key(ch, partial(self._type_char, ch))
                if ch.isalpha():
                    self._letter_btns.append(b)
                line.addWidget(b)
            if r == 3:
                line.addWidget(self._key("\u232b", self._backspace, w=130))
            line.addStretch(1)
            root.addLayout(line)
        last = QHBoxLayout()
        last.setSpacing(8)
        last.addStretch(1)
        for t in ("@", ".", "_", "-"):
            last.addWidget(self._key(t, partial(self._type, t)))
        last.addWidget(self._key("spasi", partial(self._type, " "), w=360))
        last.addWidget(self._key(".com", partial(self._type, ".com"), w=110))
        last.addWidget(self._key("@gmail.com", partial(self._type, "@gmail.com"), w=170))
        last.addStretch(1)
        root.addLayout(last)

    def _key(self, text, fn, w=72):
        b = QPushButton(text)
        b.setFocusPolicy(Qt.NoFocus)
        b.setFixedSize(w, 56)
        b.setCursor(Qt.PointingHandCursor)
        b.setStyleSheet(f"""
            QPushButton {{ background: white; color: {COLORS['ink']}; border: 2px solid {COLORS['pink_soft']};
                           border-radius: 14px; font-size: 24px; font-weight: 800; }}
            QPushButton:pressed {{ background: {COLORS['pink']}; color: white; }}""")
        b.clicked.connect(fn)
        return b

    def _type(self, text):
        if self.target is not None:
            self.target.insert(text)

    def _type_char(self, ch):
        self._type(ch.upper() if self._shift else ch)
        if self._shift:
            self._toggle_shift()

    def _backspace(self):
        if self.target is not None:
            self.target.backspace()

    def _toggle_shift(self):
        self._shift = not self._shift
        for b in self._letter_btns:
            b.setText(b.text().upper() if self._shift else b.text().lower())
        self.btn_shift.setStyleSheet(self.btn_shift.styleSheet().replace(
            "background: white", f"background: {COLORS['pink_soft']}") if self._shift else
            self.btn_shift.styleSheet().replace(f"background: {COLORS['pink_soft']}", "background: white"))

    def set_shift(self, on):
        if bool(on) != self._shift:
            self._toggle_shift()


class AdjustView(QLabel):
    """Frame screen: one photo shown through its frame hole. Drag to move it,
    zoom with the buttons (or the mouse wheel)."""
    changed = pyqtSignal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignCenter)
        self.setCursor(Qt.OpenHandCursor)
        self._src = None
        self._aspect = 3 / 4
        self.adj = (1.0, 0.5, 0.5)
        self._last = None

    def set_photo(self, img_bgr, aspect, adj):
        h, w = img_bgr.shape[:2]
        sc = min(1.0, 1600.0 / max(w, h))          # small copy: dragging stays smooth
        self._src = cv2.resize(img_bgr, (int(w * sc), int(h * sc)),
                               interpolation=cv2.INTER_AREA) if sc < 1 else img_bgr
        self._aspect = aspect
        self.adj = clamp_adjust(self._src.shape, 1000 * aspect, 1000, adj)
        self.render()

    def zoom_by(self, factor):
        z, cx, cy = self.adj
        self.adj = clamp_adjust(self._src.shape, 1000 * self._aspect, 1000, (z * factor, cx, cy))
        self.render()
        self.changed.emit()

    def render(self):
        if self._src is None or self.width() < 10:
            return
        w, h = self.width(), self.height()
        piece = crop_adjusted(self._src, w, h, self.adj)
        rgb = np.ascontiguousarray(cv2.cvtColor(piece, cv2.COLOR_BGR2RGB))
        qimg = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format_RGB888)
        self.setPixmap(QPixmap.fromImage(qimg.copy()))

    def mousePressEvent(self, e):
        self._last = e.pos()
        self.setCursor(Qt.ClosedHandCursor)

    def mouseMoveEvent(self, e):
        if self._last is None or self._src is None:
            return
        d = e.pos() - self._last
        self._last = e.pos()
        z, cx, cy = self.adj
        sh, sw = self._src.shape[:2]
        if sw / float(sh) > self._aspect:
            cw, ch = sh * self._aspect, float(sh)
        else:
            cw, ch = float(sw), sw / self._aspect
        # Moving a finger right shows more of the photo's left side.
        cx -= d.x() * (cw / z) / max(1, self.width()) / sw
        cy -= d.y() * (ch / z) / max(1, self.height()) / sh
        self.adj = clamp_adjust(self._src.shape, 1000 * self._aspect, 1000, (z, cx, cy))
        self.render()

    def mouseReleaseEvent(self, e):
        self._last = None
        self.setCursor(Qt.OpenHandCursor)
        self.changed.emit()

    def wheelEvent(self, e):
        self.zoom_by(1.1 if e.angleDelta().y() > 0 else 1 / 1.1)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.render()


class PastelBackground(QWidget):
    """App backdrop: cream->blush gradient, soft colour blobs, faint polka
    dots and scattered stickers. Rendered once per size into a pixmap so the
    live preview repainting at 25 fps never redraws it."""
    STICKERS = "\u273f\u2606\u2661\u2726"

    def __init__(self, parent=None):
        super().__init__(parent)
        self._cache = None
        rnd = random.Random(20261001)
        palette = [COLORS["pink"], COLORS["lilac"], COLORS["mint"], COLORS["butter"]]
        # Stickers live in the side margins so they never sit behind titles.
        self._stickers = [(rnd.choice((rnd.uniform(0.02, 0.22), rnd.uniform(0.78, 0.97))),
                           rnd.random(), rnd.choice(self.STICKERS),
                           rnd.choice(palette), rnd.randint(16, 34))
                          for _ in range(0)]   # sticker glyphs disabled (clean look)
        self._img = None
        self.set_image(screen_background("home"))

    def set_image(self, path):
        """Use a picture (path relative to the app folder) instead of the paper
        backdrop; empty or missing file = paper. Pictures are kept once loaded,
        so switching screens is instant."""
        if path == getattr(self, "_path", None) and (self._img is not None or not path):
            return
        self._path = path
        self._img = None
        if not hasattr(self, "_pics"):
            self._pics = {}
        if path in self._pics:
            self._img = self._pics[path]
        elif path:
            f = Path(path)
            if not f.is_absolute():
                f = BASE_DIR / f
            pm = QPixmap(str(f)) if f.exists() else QPixmap()
            if pm.isNull():
                LOG.warning(f"[UI] background image not usable: {f}")
            else:
                self._img = pm
                self._pics[path] = pm
        self._cache = None
        self.update()

    def resizeEvent(self, e):
        self._cache = None
        super().resizeEvent(e)

    def _render(self):
        w, h = max(1, self.width()), max(1, self.height())
        if self._img is not None:            # picture, cropped to fill (cover)
            sc = self._img.scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
            return sc.copy((sc.width() - w) // 2, (sc.height() - h) // 2, w, h)
        pm = QPixmap(w, h)
        pm.fill(QColor(COLORS["cream"]))
        # Faint paper grain: fixed noise, a few percent of ink, drawn once per size.
        rnd = np.random.default_rng(7)
        noise = np.zeros((h, w, 4), np.uint8)
        noise[..., :3] = 26
        noise[..., 3] = (rnd.random((h, w)) ** 6 * 26).astype(np.uint8)
        grain = QImage(noise.data, w, h, w * 4, QImage.Format_RGBA8888)
        p = QPainter(pm)
        p.drawImage(0, 0, grain)
        p.end()
        return pm

    def paintEvent(self, e):
        if self._cache is None or self._cache.size() != self.size():
            self._cache = self._render()
        p = QPainter(self)
        p.drawPixmap(e.rect(), self._cache, e.rect())


class PolaroidCluster(QWidget):
    """Three tilted pastel polaroids for the homepage hero."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFixedSize(560, 300)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)
        k = self.height() / 300.0
        cw, ch = 180 * k, 220 * k
        specs = ((-5, 0.26, COLORS["lilac"], "NO. 01"),
                 (4, 0.74, COLORS["mint"], "NO. 03"),
                 (-1, 0.50, COLORS["pink"], "NO. 02"))
        hair = QColor(COLORS["ink"]); hair.setAlpha(60)
        for angle, fx, tone, cap in specs:
            p.save()
            p.translate(self.width() * fx, self.height() * 0.5)
            p.rotate(angle)
            pen = p.pen(); pen.setColor(hair); pen.setWidthF(1.0); p.setPen(pen)
            p.setBrush(QColor(COLORS["card"]))
            p.drawRoundedRect(QRectF(-cw / 2, -ch / 2, cw, ch), 3, 3)
            inner = QRectF(-cw / 2 + 12 * k, -ch / 2 + 12 * k, cw - 24 * k, ch - 62 * k)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(tone))
            p.drawRect(inner)
            f2 = QFont(FONT_MONO); f2.setPixelSize(int(13 * k)); f2.setLetterSpacing(QFont.AbsoluteSpacing, 2)
            p.setFont(f2)
            p.setPen(QColor(COLORS["ink_soft"]))
            p.drawText(QRectF(-cw / 2 + 12 * k, ch / 2 - 46 * k, cw - 24 * k, 40 * k),
                       Qt.AlignLeft | Qt.AlignVCenter, cap)
            p.restore()

TWEMOJI = {
    "camera":   "1f4f7", "sparkle":  "2728", "star":     "2b50",
    "heart":    "2764",  "house":    "1f3e0", "printer":  "1f5a8",
    "check":    "2705",  "flash":    "26a1",  "image":    "1f5bc",
    "smile":    "1f60a", "rec":      "1f534", "party":    "1f389",
}
TWEMOJI_BASE = "https://cdn.jsdelivr.net/gh/twitter/twemoji@14.0.2/assets/72x72"


class IconLoader:
    def __init__(self, parent_qobject):
        self.nam = QNetworkAccessManager(parent_qobject)
        self.nam.finished.connect(self._on_finished)
        self.cache = {}
        self.pending = {}

    def request(self, key, size_px, callback):
        cp = TWEMOJI.get(key)
        if not cp:
            return
        if cp in self.cache:
            pix = self.cache[cp].scaled(size_px, size_px, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            callback(pix)
            return
        first_time = cp not in self.pending
        self.pending.setdefault(cp, []).append((callback, size_px))
        if first_time:
            url = f"{TWEMOJI_BASE}/{cp}.png"
            req = QNetworkRequest(QUrl(url))
            req.setAttribute(QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.NoLessSafeRedirectPolicy)
            req.setAttribute(QNetworkRequest.User, cp)
            self.nam.get(req)

    def _on_finished(self, reply):
        cp = reply.request().attribute(QNetworkRequest.User)
        data = bytes(reply.readAll())
        reply.deleteLater()
        if not data:
            self.pending.pop(cp, None)
            return
        pix = QPixmap()
        if not pix.loadFromData(QByteArray(data)):
            self.pending.pop(cp, None)
            return
        self.cache[cp] = pix
        for cb, size_px in self.pending.pop(cp, []):
            try:
                cb(pix.scaled(size_px, size_px, Qt.KeepAspectRatio, Qt.SmoothTransformation))
            except Exception:
                pass


class CameraThread(QThread):
    frame_ready = pyqtSignal(np.ndarray, np.ndarray, bool)

    def __init__(self, index=0):
        super().__init__()
        self.index = index
        self.running = True
        self.crop = False
        self.target_aspect = 3 / 4
        self.fit_mode = "cover"
        self.pad_color = (0, 0, 0)

    def run(self):
        cam_idx = self.index
        if cam_idx is None or cam_idx == "auto":
            available = _detect_available_cameras(max_index=10)
            if not available:
                LOG.error("[CAMERA] No cameras found during auto-detection")
                return
            cam_idx = available[0]
            LOG.info(f"[CAMERA] Auto-selected camera at index {cam_idx}")
        cap = None
        if platform.system() == "Windows":
            backends = [
                (cv2.CAP_DSHOW, "DSHOW"),
                (getattr(cv2, 'CAP_MEDIAFOUNDATION', None), "MediaFoundation"),
                (getattr(cv2, "CAP_VFW", None), "VFW"),
                (cv2.CAP_ANY, "ANY"),
            ]
            backends = [(b, n) for b, n in backends if b is not None]
        else:
            backends = [(cv2.CAP_ANY, "ANY")]
        for backend, backend_name in backends:
            cap = cv2.VideoCapture(cam_idx, backend)
            if cap.isOpened():
                ret, _ = cap.read()
                if ret:
                    LOG.info(f"[CAMERA] Opened index {cam_idx} with {backend_name} backend")
                    break
                cap.release()
        if cap is None or not cap.isOpened():
            LOG.error(f"[CAMERA] Failed to open camera at index {cam_idx}")
            return
        req_w = getattr(self, "req_width",  1280)
        req_h = getattr(self, "req_height", 720)
        if str(req_w).lower() == "auto" or str(req_h).lower() == "auto" or req_w in (0, None) or req_h in (0, None):
            probe = [(3840, 2160), (2560, 1440), (1920, 1080),
                     (1600, 900), (1280, 720), (640, 480)]
            best = (0, 0)
            for pw, ph in probe:
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, pw)
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, ph)
                aw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                ah = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
                if aw >= pw * 0.95 and ah >= ph * 0.95:
                    best = (aw, ah)
                    break
                if aw * ah > best[0] * best[1]:
                    best = (aw, ah)
            if best[0] > 0:
                cap.set(cv2.CAP_PROP_FRAME_WIDTH, best[0])
                cap.set(cv2.CAP_PROP_FRAME_HEIGHT, best[1])
            req_w, req_h = best
            LOG.info(f"[CAMERA] auto-detect picked {best[0]}x{best[1]}")
        else:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH,  int(req_w))
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, int(req_h))
        actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
        actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
        LOG.info(f"[CAMERA] Active res: {actual_w}x{actual_h} (requested {req_w}x{req_h})")
        while self.running:
            ret, frame = cap.read()
            if ret:
                frame = cv2.flip(frame, 1)
                raw = np.ascontiguousarray(frame)
                if self.crop:
                    h, w = frame.shape[:2]
                    aspect = max(0.1, float(self.target_aspect))
                    src_aspect = w / h
                    fit = getattr(self, "fit_mode", "cover")
                    if fit == "contain":
                        if src_aspect > aspect:
                            new_w = w
                            new_h = int(round(w / aspect))
                            pad_total = new_h - h
                            pad_top = pad_total // 2
                            pad_bot = pad_total - pad_top
                            display = cv2.copyMakeBorder(
                                frame, pad_top, pad_bot, 0, 0,
                                cv2.BORDER_CONSTANT, value=self.pad_color)
                        else:
                            new_h = h
                            new_w = int(round(h * aspect))
                            pad_total = new_w - w
                            pad_left = pad_total // 2
                            pad_right = pad_total - pad_left
                            display = cv2.copyMakeBorder(
                                frame, 0, 0, pad_left, pad_right,
                                cv2.BORDER_CONSTANT, value=self.pad_color)
                        display = np.ascontiguousarray(display)
                    else:
                        if src_aspect > aspect:
                            new_w = int(round(h * aspect))
                            start_x = (w - new_w) // 2
                            display = np.ascontiguousarray(
                                frame[:, start_x:start_x + new_w])
                        else:
                            new_h = int(round(w / aspect))
                            start_y = (h - new_h) // 2
                            display = np.ascontiguousarray(
                                frame[start_y:start_y + new_h, :])
                else:
                    display = raw
                self.frame_ready.emit(display, raw, self.crop)
            time.sleep(0.02)
        cap.release()
        LOG.info("[CAMERA] Camera thread stopped")

    def stop(self):
        self.running = False
        self.wait()


SLOT_ALPHA_MAX = 128   # overlay alpha below this = photo hole


def _hole_masks(alpha, rects):
    """For each slot rect, the mask (rect-sized, uint8 0/255) of the frame's
    own hole in it - so slanted holes whose bounding boxes overlap don't
    show each other's photo. None when a rect matches no hole (plain grid).

    Smaller see-through bits lying wholly inside a slot's box are part of that
    hole too: a corner cut off by text drawn over the photo ("Day" over the
    top-left corner), the insides of letters. They get the same photo instead
    of showing the white canvas."""
    hole = (alpha < SLOT_ALPHA_MAX).astype(np.uint8)
    n, labels, stats, _ = cv2.connectedComponentsWithStats(hole, connectivity=4)
    found = []
    for (x, y, w, h) in rects:
        x, y, w, h = int(x), int(y), int(w), int(h)
        lbl = None
        for i in range(1, n):
            sx, sy, sw, sh, _ = stats[i]
            if (sx, sy, sw, sh) == (x, y, w, h):
                lbl = i
                break
        found.append(((x, y, w, h), lbl))
    slot_lbls = {lbl for _, lbl in found if lbl is not None}
    out = []
    for (x, y, w, h), lbl in found:
        if lbl is None:
            out.append(None)
            continue
        inside = [i for i in range(1, n) if i not in slot_lbls
                  and stats[i][0] >= x and stats[i][1] >= y
                  and stats[i][0] + stats[i][2] <= x + w and stats[i][1] + stats[i][3] <= y + h]
        m = np.isin(labels[y:y + h, x:x + w], [lbl] + inside).astype(np.uint8) * 255
        # Grow 3 px under the frame's anti-aliased edge so no white seam shows.
        out.append(cv2.dilate(m, np.ones((7, 7), np.uint8)))
    return out


def place_photo_in_hole(canvas, img_bgr, rect, mask, fit_mode="cover"):
    """Paste a photo into one frame hole, pasted only inside the hole mask.
    The face (or the photo centre if no face is found) is put where the hole
    is visible at face height (~40% down), and the photo is scaled just
    enough to still cover the whole hole - so slanted / odd-shaped holes
    don't cut faces off."""
    x, y, w, h = [int(v) for v in rect]
    if w < 1 or h < 1:
        return
    if mask is None or not mask.any() or (mask > 0).mean() > 0.97:
        # Plain rectangular hole: classic centre crop.
        img = crop_center_to_aspect(img_bgr, w, h, fit_mode=fit_mode)
        if mask is None:
            canvas.paste(Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)), (x, y))
        else:
            canvas.paste(Image.fromarray(cv2.cvtColor(img, cv2.COLOR_BGR2RGB)), (x, y),
                         Image.fromarray(mask, "L"))
        return
    PH, PW = img_bgr.shape[:2]
    # Target point: horizontal middle of the visible hole around 40% height.
    vis = mask > 0
    ty = 0.4 * h
    band = vis[int(h * 0.3):max(int(h * 0.3) + 1, int(h * 0.5))]
    cols = np.where(band.any(axis=0))[0]
    tx = (cols.min() + cols.max()) / 2.0 if cols.size else w / 2.0
    # Anchor in the photo: centre of the faces, else photo centre (40% down).
    fx, fy = PW / 2.0, PH * 0.4
    try:
        faces = detect_faces(img_bgr)
        if faces:
            xs = [f["box"][0] for f in faces] + [f["box"][0] + f["box"][2] for f in faces]
            ys = [f["box"][1] + f["box"][3] / 2 for f in faces]
            fx, fy = (min(xs) + max(xs)) / 2.0, sum(ys) / len(ys)
    except Exception:
        pass
    fx = min(max(fx, 1.0), PW - 1.0)
    fy = min(max(fy, 1.0), PH - 1.0)
    cover = max(w / float(PW), h / float(PH))
    sc = max(cover, tx / fx, (w - tx) / (PW - fx), ty / fy, (h - ty) / (PH - fy))
    sc = min(sc, cover * 1.3)          # zoom a little at most; shift the rest
    ox = tx - fx * sc                  # photo origin in rect coords
    oy = ty - fy * sc
    sw, sh = PW * sc, PH * sc
    ox = min(0.0, max(ox, w - sw))     # keep the hole fully covered
    oy = min(0.0, max(oy, h - sh))
    M = np.float32([[sc, 0, ox], [0, sc, oy]])
    piece = cv2.warpAffine(img_bgr, M, (w, h), flags=cv2.INTER_AREA if sc < 1 else cv2.INTER_LINEAR,
                           borderMode=cv2.BORDER_REPLICATE)
    canvas.paste(Image.fromarray(cv2.cvtColor(piece, cv2.COLOR_BGR2RGB)), (x, y),
                 Image.fromarray(mask, "L"))


def fallback_slot_rects(ow, oh, n):
    n = max(1, n)
    if n == 1: cols = 1
    elif n == 2: cols = 2
    elif n == 3: cols = 3 if ow > oh else 1
    elif n == 4: cols = 2
    elif n in (5, 6): cols = 3 if ow > oh else 2
    else: cols = 2
    rows = (n + cols - 1) // cols
    mx = int(ow * 0.05); my = int(oh * 0.05)
    gap_x = int(ow * 0.02); gap_y = int(oh * 0.02)
    cell_w = (ow - 2 * mx - (cols - 1) * gap_x) // cols
    cell_h = (oh - 2 * my - (rows - 1) * gap_y) // rows
    rects = []
    for i in range(n):
        r, c = divmod(i, cols)
        x = mx + c * (cell_w + gap_x)
        y = my + r * (cell_h + gap_y)
        rects.append((x, y, cell_w, cell_h))
    return rects


def crop_center_to_aspect(img_bgr, target_w, target_h, fit_mode="cover", pad_color=(0, 0, 0)):
    h, w = img_bgr.shape[:2]
    if w <= 0 or h <= 0 or target_w <= 0 or target_h <= 0:
        return img_bgr
    src_ratio = w / h
    tgt_ratio = target_w / target_h
    if fit_mode == "contain":
        if src_ratio > tgt_ratio:
            new_w = target_w
            new_h = max(1, int(round(target_w / src_ratio)))
        else:
            new_h = target_h
            new_w = max(1, int(round(target_h * src_ratio)))
        resized = cv2.resize(img_bgr, (new_w, new_h), interpolation=cv2.INTER_AREA)
        pad_top = (target_h - new_h) // 2
        pad_bot = target_h - new_h - pad_top
        pad_left = (target_w - new_w) // 2
        pad_right = target_w - new_w - pad_left
        return cv2.copyMakeBorder(resized, pad_top, pad_bot, pad_left, pad_right,
                                  cv2.BORDER_CONSTANT, value=pad_color)
    if src_ratio > tgt_ratio:
        new_w = int(round(h * tgt_ratio))
        x0 = (w - new_w) // 2
        cropped = img_bgr[:, x0:x0 + new_w]
    else:
        new_h = int(round(w / tgt_ratio))
        y0 = (h - new_h) // 2
        cropped = img_bgr[y0:y0 + new_h, :]
    return cv2.resize(cropped, (target_w, target_h), interpolation=cv2.INTER_AREA)


def _full_frame():
    return bool((CONFIG.get("capture", {}) or {}).get("full_frame", True))


def _crop_preview():
    """Live view cut to the frame hole of the pose instead of dimming the rest."""
    return _full_frame() and bool((CONFIG.get("capture", {}) or {}).get("crop_preview", True))


def center_crop_to_aspect(img, aspect):
    """The middle part of img with width / height = aspect (no resize): the same part
    _draw_frame_guide marks."""
    h, w = img.shape[:2]
    if w / float(h) > aspect:
        nw = max(1, int(round(h * aspect)))
        x0 = (w - nw) // 2
        return img[:, x0:x0 + nw]
    nh = max(1, int(round(w / aspect)))
    y0 = (h - nh) // 2
    return img[y0:y0 + nh]


ADJUST_ZOOM_MAX = 4.0
RETOUCH_MAX_SIDE = 3400      # beauty / sticker copies of a photo: enough for any print hole


def crop_adjusted(img_bgr, target_w, target_h, adj):
    """Cut a target_w x target_h piece out of a photo the way the guest placed it:
    adj = (zoom, cx, cy), zoom 1 = largest piece that fits (like a centre crop),
    cx / cy = centre of the piece as a fraction of the photo's width / height."""
    h, w = img_bgr.shape[:2]
    if w <= 0 or h <= 0 or target_w <= 0 or target_h <= 0:
        return img_bgr
    zoom, cx, cy = adj
    zoom = min(ADJUST_ZOOM_MAX, max(1.0, float(zoom)))
    ar = target_w / float(target_h)
    if w / float(h) > ar:
        cw, ch = h * ar, float(h)
    else:
        cw, ch = float(w), w / ar
    cw, ch = cw / zoom, ch / zoom
    x0 = min(max(cx * w - cw / 2.0, 0.0), w - cw)
    y0 = min(max(cy * h - ch / 2.0, 0.0), h - ch)
    x0, y0 = int(round(x0)), int(round(y0))
    piece = img_bgr[y0:y0 + max(1, int(round(ch))), x0:x0 + max(1, int(round(cw)))]
    interp = cv2.INTER_AREA if piece.shape[1] > target_w else cv2.INTER_LINEAR
    return cv2.resize(piece, (int(target_w), int(target_h)), interpolation=interp)


def clamp_adjust(img_shape, target_w, target_h, adj):
    """Keep the piece inside the photo (so the centre stops at the edges)."""
    h, w = img_shape[:2]
    zoom, cx, cy = adj
    zoom = min(ADJUST_ZOOM_MAX, max(1.0, float(zoom)))
    ar = target_w / float(max(1, target_h))
    if w / float(h) > ar:
        cw, ch = h * ar, float(h)
    else:
        cw, ch = float(w), w / ar
    hw, hh = cw / zoom / 2.0 / w, ch / zoom / 2.0 / h
    return (zoom, min(max(cx, hw), 1.0 - hw), min(max(cy, hh), 1.0 - hh))


def _cap_int(key, default, lo=1, hi=999):
    try:
        v = int((CONFIG.get("capture", {}) or {}).get(key, default))
    except (TypeError, ValueError):
        v = default
    return max(lo, min(hi, v))


def _remote_wanted():
    """capture.remote: guests shoot from their phone (needs the website bridge)."""
    return bool((CONFIG.get("capture", {}) or {}).get("remote", False)) and bool(BOOTH_SITE_URL)


def _continuous():
    """capture.mode = continuous: all poses back to back, pick at the end."""
    return str((CONFIG.get("capture", {}) or {}).get("mode", "normal")).strip().lower() \
        in ("continuous", "beruntun", "burst")


def _fb_on():
    """Foto bareng available: switched on and at least one set in foto_bareng/."""
    return bool((CONFIG.get("foto_bareng", {}) or {}).get("enabled", True)) and bool(fotobareng.sets())


def _side_panel_on():
    """Live view has the side panel (stickers and / or foto bareng)."""
    return _stickers_on("live") or _fb_on()


def _sticker_soft_file():
    """Saved / uploaded photos keep the stickers (stickers.soft_file)."""
    return bool((CONFIG.get("stickers", {}) or {}).get("soft_file", True))


def _stickers_on(what="enabled"):
    cfg = CONFIG.get("stickers", {}) or {}
    return bool(cfg.get("enabled", True)) and bool(cfg.get(what, True)) and bool(stickers.catalog())


def _beauty_on(what="enabled"):
    cfg = CONFIG.get("beauty", {}) or {}
    return beauty.AVAILABLE and bool(cfg.get("enabled", True)) and bool(cfg.get(what, True))


def _beauty_level():
    try:
        return float((CONFIG.get("beauty", {}) or {}).get("intensity", 0.6))
    except (TypeError, ValueError):
        return 0.6


def _true_color():
    return bool(CONFIG.get("true_color", True))


def _match_color_to(img_bgr, ref_bgr):
    """Give a DSLR still the live view's colour: mean/spread transfer of the
    LAB a/b channels (brightness is left as the camera exposed it),
    stats taken from
    downscaled copies, applied to the full-res image as a LUT.
    If the still has no colour (camera Picture Style = Monochrome) but the
    live view does, nothing can be done - colour can't be recovered."""
    if img_bgr is None or ref_bgr is None or img_bgr.size == 0 or ref_bgr.size == 0:
        return img_bgr

    def _small(x, n=640):
        h, w = x.shape[:2]
        s = min(1.0, n / float(max(h, w)))
        return cv2.resize(x, (max(1, int(w * s)), max(1, int(h * s))),
                          interpolation=cv2.INTER_AREA) if s < 1 else x

    src_lab = cv2.cvtColor(_small(img_bgr), cv2.COLOR_BGR2LAB)
    ref_lab = cv2.cvtColor(_small(ref_bgr), cv2.COLOR_BGR2LAB)

    def _chroma(lab):
        return float(np.abs(lab[..., 1:].astype(np.float32) - 128).mean())

    still_mono = _chroma(src_lab) < 1.5 and _chroma(ref_lab) > 4.0
    if still_mono:
        LOG.warning("[COLOR] DSLR photo is black & white but live view is colour - "
                    "set the camera's Picture Style to Standard (not Monochrome)")
    full_lab = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2LAB)
    chans = cv2.split(full_lab)
    out = []
    for c in range(3):
        if c == 0:
            # Brightness: keep the camera's exposure untouched; only the
            # colour is matched to the live view.
            out.append(chans[c])
            continue
        if still_mono and c > 0:
            out.append(chans[c])
            continue
        if c > 0:
            # Colour (a/b): shift + scale to the live view's mean/spread.
            # Linear, so no hue artifacts in dark or clipped areas.
            sm, ss = float(src_lab[..., c].mean()), float(src_lab[..., c].std())
            rm, rs = float(ref_lab[..., c].mean()), float(ref_lab[..., c].std())
            k = float(np.clip(rs / max(1e-3, ss), 0.5, 2.0))
            lut = np.clip((np.arange(256, dtype=np.float32) - sm) * k + rm, 0, 255)
            out.append(cv2.LUT(chans[c], lut.astype(np.uint8)))
            continue
        sh = np.bincount(src_lab[..., c].ravel(), minlength=256).astype(np.float64)
        rh = np.bincount(ref_lab[..., c].ravel(), minlength=256).astype(np.float64)
        scdf = np.cumsum(sh) / max(1.0, sh.sum())
        rcdf = np.cumsum(rh) / max(1.0, rh.sum())
        lut = np.clip(np.searchsorted(rcdf, scdf), 0, 255).astype(np.uint8)
        # Smooth the curve a little so banding can't appear.
        lut = cv2.GaussianBlur(lut.reshape(1, -1).astype(np.float32), (0, 0), 2.0)
        out.append(cv2.LUT(chans[c], np.clip(lut, 0, 255).astype(np.uint8).reshape(-1)))
    return cv2.cvtColor(cv2.merge(out), cv2.COLOR_LAB2BGR)


def skin_tone_correct(img_bgr, target_hue=45.0, ok_range=(34.0, 56.0), strength=0.85):
    """Fix skin that looks green/yellow (or too pink) because a coloured
    backdrop fooled the camera's auto white balance: measure the skin colour
    on the detected faces and shift the photo's white balance so the skin
    hue (LAB a/b angle) moves back toward natural (~45 deg). Photos whose
    skin is already in the natural range are left untouched."""
    if img_bgr is None or img_bgr.size == 0:
        return img_bgr
    faces = detect_faces(img_bgr)
    if not faces:
        return img_bgr
    lab = cv2.cvtColor(img_bgr, cv2.COLOR_BGR2LAB)
    samples, weights = [], []
    for fc in faces:
        x, y, w, h = [int(v) for v in fc["box"]]
        # Cheeks / nose band: mostly skin, little hair or background.
        x0, x1 = max(0, x + int(w * 0.25)), min(lab.shape[1], x + int(w * 0.75))
        y0, y1 = max(0, y + int(h * 0.45)), min(lab.shape[0], y + int(h * 0.7))
        if x1 - x0 < 4 or y1 - y0 < 4:
            continue
        patch = lab[y0:y1, x0:x1].reshape(-1, 3).astype(np.float32)
        samples.append(np.median(patch[:, 1:], axis=0) - 128.0)
        weights.append(float(w * h))
    if not samples:
        return img_bgr
    a, b = np.average(np.array(samples), axis=0, weights=np.array(weights))
    chroma = float(np.hypot(a, b))
    hue = float(np.degrees(np.arctan2(b, a)))
    if chroma < 4.0 or ok_range[0] <= hue <= ok_range[1]:
        return img_bgr
    t = np.radians(target_hue)
    da = (chroma * np.cos(t) - a) * strength
    db = (chroma * np.sin(t) - b) * strength
    n = float(np.hypot(da, db))
    if n > 12.0:                       # never swing the colours wildly
        da, db = da * 12.0 / n, db * 12.0 / n
    LOG.info(f"[COLOR] skin hue {hue:.0f} deg (a={a:.1f} b={b:.1f}) -> "
             f"shift a{da:+.1f} b{db:+.1f}")
    lab = lab.astype(np.float32)
    lab[..., 1] += da
    lab[..., 2] += db
    return cv2.cvtColor(np.clip(lab, 0, 255).astype(np.uint8), cv2.COLOR_LAB2BGR)


def _crop_to_aspect(img_bgr, aspect, max_long_side=0):
    """Center-crop a full-res DSLR frame to `aspect` (w/h) WITHOUT resampling,
    then optionally cap its long side. Keeps native resolution for print."""
    if img_bgr is None or img_bgr.size == 0:
        return img_bgr
    h, w = img_bgr.shape[:2]
    aspect = max(0.1, float(aspect))
    if w / h > aspect:
        new_w = int(round(h * aspect))
        x0 = max(0, (w - new_w) // 2)
        out = img_bgr[:, x0:x0 + new_w]
    else:
        new_h = int(round(w / aspect))
        y0 = max(0, (h - new_h) // 2)
        out = img_bgr[y0:y0 + new_h, :]
    out = np.ascontiguousarray(out)
    try:
        cap = int(max_long_side or 0)
    except Exception:
        cap = 0
    if cap > 0:
        oh, ow = out.shape[:2]
        long_side = max(oh, ow)
        if long_side > cap:
            sc = cap / float(long_side)
            out = cv2.resize(out, (max(1, int(ow * sc)), max(1, int(oh * sc))),
                             interpolation=cv2.INTER_AREA)
    return out


FILTER_IDS = [
    "none", "bw", "noir", "sepia", "warm",
    "cool", "vivid", "soft", "fade",
]
FILTER_LABELS = {
    "none":  "Original", "bw": "B&W", "noir": "Noir", "sepia": "Sepia",
    "warm": "Warm", "cool": "Cool", "vivid": "Vivid", "soft": "Soft", "fade": "Fade",
}
# Photobooth film looks (looks.py); the basic list above stays usable from config.
FILTER_IDS = ["none"] + list(LOOK_IDS)
FILTER_LABELS.update(LOOK_LABELS)
# Lens / lighting / face-aware / artistic effects (effects.py), when switched on.
if (CONFIG.get("filters", {}) or {}).get("extra_effects", False):
    FILTER_IDS += EFFECT_IDS
    FILTER_LABELS.update(EFFECT_LABELS)

def apply_filter(img_bgr, name):
    if name in (None, "", "none"):
        return img_bgr
    if name in LOOK_IDS:
        return apply_look(img_bgr, name)
    img = img_bgr
    if img is None or img.size == 0:
        return img
    if name == "bw":
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        return cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
    if name == "noir":
        g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        x = np.arange(256, dtype=np.float32) / 255.0
        y = np.clip(0.5 + 1.4 * (x - 0.5) + 0.05 * np.sin((x - 0.5) * 6.0), 0, 1)
        lut = (y * 255).astype(np.uint8)
        g = cv2.LUT(g, lut)
        return cv2.cvtColor(g, cv2.COLOR_GRAY2BGR)
    if name == "sepia":
        b, g, r = cv2.split(img.astype(np.float32))
        tr = 0.393 * r + 0.769 * g + 0.189 * b
        tg = 0.349 * r + 0.686 * g + 0.168 * b
        tb = 0.272 * r + 0.534 * g + 0.131 * b
        out = cv2.merge([tb, tg, tr])
        return np.clip(out, 0, 255).astype(np.uint8)
    if name == "warm":
        b, g, r = cv2.split(img.astype(np.float32))
        r = np.clip(r * 1.12 + 8,  0, 255)
        g = np.clip(g * 1.04,       0, 255)
        b = np.clip(b * 0.88 - 4,   0, 255)
        return cv2.merge([b, g, r]).astype(np.uint8)
    if name == "cool":
        b, g, r = cv2.split(img.astype(np.float32))
        r = np.clip(r * 0.88 - 4,   0, 255)
        g = np.clip(g * 0.98,       0, 255)
        b = np.clip(b * 1.18 + 10,  0, 255)
        return cv2.merge([b, g, r]).astype(np.uint8)
    if name == "vivid":
        hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV).astype(np.float32)
        hsv[..., 1] = np.clip(hsv[..., 1] * 1.45, 0, 255)
        hsv[..., 2] = np.clip(hsv[..., 2] * 1.05, 0, 255)
        out = cv2.cvtColor(hsv.astype(np.uint8), cv2.COLOR_HSV2BGR)
        blur = cv2.GaussianBlur(out, (0, 0), 1.5)
        return cv2.addWeighted(out, 1.25, blur, -0.25, 0)
    if name == "soft":
        return cv2.bilateralFilter(img, d=9, sigmaColor=55, sigmaSpace=55)
    if name == "fade":
        out = img.astype(np.float32)
        out = out * 0.88 + 24
        hsv = cv2.cvtColor(np.clip(out, 0, 255).astype(np.uint8), cv2.COLOR_BGR2HSV).astype(np.float32)
        hsv[..., 1] *= 0.78
        out = cv2.cvtColor(np.clip(hsv, 0, 255).astype(np.uint8), cv2.COLOR_HSV2BGR).astype(np.float32)
        b, g, r = cv2.split(out)
        r = np.clip(r + 6, 0, 255); b = np.clip(b - 4, 0, 255)
        return cv2.merge([b, g, r]).astype(np.uint8)
    if name in EFFECT_IDS:
        return apply_effect(img, name)
    return img


def stamp_password_on_image(pil_img, password, qr_url=None):
    """Stamp password + QR onto an in-memory PIL image. Returns a NEW image,
    leaves the original untouched."""
    try:
        from PIL import Image as PILImage, ImageDraw, ImageFont
        stamp_cfg = CONFIG.get("stamp", {})
        qr_pos       = stamp_cfg.get("qr_position", "bottom-left")
        pwd_pos      = stamp_cfg.get("password_position", "bottom-right")
        qr_size_pct  = float(stamp_cfg.get("qr_size_pct", 0.06))
        pwd_font_pct = float(stamp_cfg.get("password_font_pct", 0.020))
        im = pil_img.convert("RGBA").copy()
        w, h = im.size
        draw = ImageDraw.Draw(im)
        font_size = max(28, int(h * pwd_font_pct))

        # Insets as fraction of the relevant dimension. Each corner element
        # (QR + password) can be pushed "in" from the edges independently on
        # X and Y axes. Back-compat: bottom_inset_pct still works as a
        # vertical inset for bottom-* positions if the new keys are absent.
        legacy_bottom = float(stamp_cfg.get("bottom_inset_pct", 0.0))
        qr_inset_x  = float(stamp_cfg.get("qr_inset_x_pct",  stamp_cfg.get("qr_inset_pct", 0.02)))
        qr_inset_y  = float(stamp_cfg.get("qr_inset_y_pct",  stamp_cfg.get("qr_inset_pct", legacy_bottom or 0.02)))
        pwd_inset_x = float(stamp_cfg.get("password_inset_x_pct", 0.02))
        pwd_inset_y = float(stamp_cfg.get("password_inset_y_pct", legacy_bottom or 0.02))

        font = None
        for candidate in ("DejaVuSans-Bold.ttf", "Arial.ttf", "arial.ttf",
                          "Helvetica.ttf", "LiberationSans-Bold.ttf"):
            try:
                font = ImageFont.truetype(candidate, font_size)
                break
            except Exception:
                continue
        if font is None:
            font = ImageFont.load_default()
        text = str(password)
        try:
            bbox = draw.textbbox((0, 0), text, font=font)
            tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
        except Exception:
            tw, th = (font.getsize(text) if hasattr(font, "getsize")
                      else (len(text) * font_size // 2, font_size))

        def _xy_for(pos, w_obj, h_obj, inset_x_pct, inset_y_pct):
            """Position w_obj×h_obj inside the image at `pos`, pushed in from
            the edges by inset_x_pct (of width) and inset_y_pct (of height)."""
            ix = int(w * inset_x_pct)
            iy = int(h * inset_y_pct)
            pos = (pos or "bottom-left").lower()
            top = "top" in pos
            left = "left" in pos
            x = ix if left else (w - w_obj - ix)
            y = iy if top  else (h - h_obj - iy)
            return x, y

        # Password
        x, y = _xy_for(pwd_pos, tw, th, pwd_inset_x, pwd_inset_y)
        draw.text((x + 1, y + 1), text, fill=(0, 0, 0, 160), font=font)
        draw.text((x,     y    ), text, fill=(255, 255, 255, 230), font=font)
        # QR
        if qr_url:
            try:
                import qrcode
                qr = qrcode.QRCode(
                    version=None,
                    error_correction=qrcode.constants.ERROR_CORRECT_M,
                    box_size=10, border=2,
                )
                qr.add_data(qr_url)
                qr.make(fit=True)
                qr_img = qr.make_image(fill_color="black", back_color="white").convert("RGBA")
                qr_size = max(70, int(h * qr_size_pct))
                qr_img = qr_img.resize((qr_size, qr_size), PILImage.NEAREST)
                qx, qy = _xy_for(qr_pos, qr_size, qr_size, qr_inset_x, qr_inset_y)
                bg = PILImage.new("RGBA", (qr_size + 8, qr_size + 8), (255, 255, 255, 255))
                im.paste(bg, (qx - 4, qy - 4))
                im.paste(qr_img, (qx, qy))
            except Exception as e:
                LOG.warning(f"[STAMP] QR failed: {e}")
        return im
    except Exception as e:
        LOG.warning(f"[STAMP] failed: {e}")
        return pil_img


def cleanup_local_storage(local_days, logs_days):
    """Delete local session files older than N days:
    captures/SESSION_<ts>/, FINAL_<ts>.png, BTS_<ts>.mp4, LIVE_<ts>.mp4 and
    logs/photobooth_<date>.log. Age comes from the timestamp in the name.
    Returns the number of items removed."""
    import re as _re
    import shutil
    now = datetime.datetime.now()
    removed = 0
    if local_days and local_days > 0:
        cutoff = now - datetime.timedelta(days=local_days)
        pat = _re.compile(r"^(SESSION|FINAL|BTS|LIVE)_(\d{8}_\d{6})")
        for p in SAVE_DIR.iterdir():
            m = pat.match(p.name)
            if not m:
                continue
            try:
                ts = datetime.datetime.strptime(m.group(2), "%Y%m%d_%H%M%S")
            except ValueError:
                continue
            if ts >= cutoff:
                continue
            try:
                shutil.rmtree(p) if p.is_dir() else p.unlink()
                removed += 1
            except Exception as e:
                LOG.warning(f"[CLEANUP] could not delete {p}: {e}")
    if logs_days and logs_days > 0:
        cutoff = now - datetime.timedelta(days=logs_days)
        today_log = f"photobooth_{now.strftime('%Y%m%d')}.log"
        for p in LOG_DIR.glob("photobooth_*.log"):
            if p.name == today_log:
                continue
            try:
                ts = datetime.datetime.strptime(p.stem.split("_")[-1], "%Y%m%d")
            except ValueError:
                continue
            if ts < cutoff:
                try:
                    p.unlink()
                    removed += 1
                except Exception as e:
                    LOG.warning(f"[CLEANUP] could not delete {p}: {e}")
    return removed


def _drive_serial(fn):
    """One Drive call at a time per uploader: the Google client's HTTP connection
    is not thread-safe, and two threads sharing it (e.g. the session upload and
    the stats upload) get each other's answers (a folder id that is a file ->
    parentNotAFolder)."""
    from functools import wraps

    @wraps(fn)
    def run(self, *a, **k):
        with self._call_lock:
            return fn(self, *a, **k)
    return run


class GDriveUploader:
    """Google Drive uploads with the saved login (oauth_token.json). The browser
    sign-in only opens when asked (interactive=True: Menu Admin > Login Google
    Drive), never in the middle of a session: without a working login an upload
    just fails (the photos are still printed and saved)."""
    SCOPES = ["https://www.googleapis.com/auth/drive.file"]
    APP_FOLDER = "NEO PHOTO Booth"
    _parents = {}                       # configured folder id -> folder actually used
    _parents_lock = threading.Lock()

    def __init__(self, client_secrets_path, folder_id, token_path="oauth_token.json", interactive=False):
        cs = Path(client_secrets_path)
        if not cs.is_absolute():
            cs = BASE_DIR / cs
        self.client_secrets_path = str(cs)
        self.folder_id           = folder_id
        tp = Path(token_path)
        if not tp.is_absolute():
            tp = BASE_DIR / tp
        self.token_path          = tp
        self._service            = None
        self._error              = None
        self.interactive         = interactive
        self.last_error          = None
        self._call_lock          = threading.RLock()

    def _ensure_service(self):
        if self._service is not None or self._error is not None:
            return
        try:
            from google.oauth2.credentials import Credentials
            from google_auth_oauthlib.flow import InstalledAppFlow
            from google.auth.transport.requests import Request
            from googleapiclient.discovery import build
            creds = None
            if self.token_path.exists():
                try:
                    creds = Credentials.from_authorized_user_file(
                        str(self.token_path), self.SCOPES)
                except Exception:
                    creds = None
            if not creds or not creds.valid:
                if creds and creds.expired and creds.refresh_token:
                    try:
                        creds.refresh(Request())
                    except Exception as e:
                        LOG.warning(f"[GDRIVE] saved login no longer works ({e}); "
                                    f"sign in again: Menu Admin > Login Google Drive")
                        creds = None
                if not creds and not self.interactive:
                    raise RuntimeError("Google Drive belum login (Menu Admin > Login Google Drive)")
                if not creds:
                    if not Path(self.client_secrets_path).exists():
                        raise FileNotFoundError(
                            f"OAuth client secrets not found: {self.client_secrets_path}")
                    flow = InstalledAppFlow.from_client_secrets_file(
                        self.client_secrets_path, self.SCOPES)
                    creds = flow.run_local_server(port=0)
                try:
                    with open(self.token_path, "w", encoding="utf-8") as f:
                        f.write(creds.to_json())
                except Exception:
                    pass
            self._service = build("drive", "v3", credentials=creds, cache_discovery=False)
        except Exception as e:
            self._error = f"GDrive OAuth failed: {e}"
            LOG.error(f"[GDRIVE] {self._error}")

    def _parent(self):
        """The folder sessions go into. The drive.file scope only lets the app
        write into folders it created itself: a folder made by hand in Drive (or
        by another OAuth client) is refused with insufficientParentPermissions.
        So the configured folder_id is checked once per run; when it is empty or
        not usable, the app uses its own folder APP_FOLDER in My Drive (found by
        name, created the first time). Raises when Drive can't be reached."""
        want = (self.folder_id or "").strip()
        if want == "PASTE_YOUR_FOLDER_ID_HERE":
            want = ""
        with self._parents_lock:
            if want in self._parents:
                return self._parents[want]
            got = None
            if want:
                try:
                    f = self._service.files().get(
                        fileId=want, fields="id, trashed, capabilities(canAddChildren)",
                        supportsAllDrives=True).execute()
                    if not f.get("trashed") and (f.get("capabilities") or {}).get("canAddChildren"):
                        got = want
                except Exception as e:
                    if self._net_error(e):
                        raise                   # offline: decide nothing (not cached)
                    LOG.info(f"[GDRIVE] folder_id {want}: {e}")
                if not got:
                    LOG.warning(f"[GDRIVE] folder_id {want} can't be used by this app (a folder made "
                                f"by hand in Drive is off limits to the drive.file scope); "
                                f"using the app's own folder instead")
            if not got:
                name = self.APP_FOLDER.replace("'", "\\'")
                res = self._service.files().list(
                    q=(f"name = '{name}' and mimeType = 'application/vnd.google-apps.folder' "
                       f"and trashed = false"),
                    orderBy="createdTime", pageSize=10, fields="files(id)").execute()
                found = res.get("files") or []
                if found:
                    got = found[0]["id"]
                else:
                    got = self._service.files().create(
                        body={"name": self.APP_FOLDER,
                              "mimeType": "application/vnd.google-apps.folder"},
                        fields="id").execute()["id"]
                    LOG.info(f"[GDRIVE] created folder '{self.APP_FOLDER}' in My Drive")
                LOG.warning(f"[GDRIVE] sessions go to '{self.APP_FOLDER}': "
                            f"https://drive.google.com/drive/folders/{got} "
                            f"(config.json gdrive.folder_id = {got} to pin it)")
            self._parents[want] = got
            return got

    @_drive_serial
    def account(self):
        """Email of the signed-in Google account (or "")."""
        self._ensure_service()
        if self._service is None:
            return ""
        try:
            about = self._service.about().get(fields="user(emailAddress)").execute()
            return str((about.get("user") or {}).get("emailAddress") or "")
        except Exception:
            return ""

    @_drive_serial
    def upload_file(self, local_path, remote_name=None, make_public=True, parent_id=None):
        self._ensure_service()
        if self._service is None:
            return None
        try:
            from googleapiclient.http import MediaFileUpload
            metadata = {
                "name":    remote_name or Path(local_path).name,
                "parents": [parent_id or self._parent()],
            }
            media = MediaFileUpload(str(local_path), resumable=False)
            f = self._service.files().create(
                body=metadata, media_body=media,
                fields="id, webViewLink, webContentLink",
                supportsAllDrives=True,
            ).execute()
            file_id = f.get("id")
            if not file_id:
                return None
            if make_public:
                self._make_public(file_id)
            url = f.get("webViewLink") or f"https://drive.google.com/file/d/{file_id}/view"
            return {"id": file_id, "url": url}
        except Exception as e:
            LOG.error(f"[GDRIVE] upload failed for {local_path}: {e}")
            return None

    @staticmethod
    def _net_error(e):
        """True for errors worth trying again: no connection / DNS, timeouts,
        Google busy (429, 5xx)."""
        if isinstance(e, OSError) or type(e).__name__ in (
                "ServerNotFoundError", "RemoteDisconnected", "TransportError", "SSLError"):
            return True
        status = getattr(getattr(e, "resp", None), "status", None)
        return str(status) in ("429", "500", "502", "503", "504")

    @_drive_serial
    def create_folder(self, name, parent_id=None, make_public=True):
        self._ensure_service()
        if self._service is None:
            return None
        for attempt in range(3):                       # short internet hiccups: try again
            try:
                metadata = {
                    "name":     name,
                    "mimeType": "application/vnd.google-apps.folder",
                    "parents":  [parent_id or self._parent()],
                }
                f = self._service.files().create(
                    body=metadata, fields="id, webViewLink, mimeType",
                    supportsAllDrives=True,
                ).execute()
                fid = f.get("id")
                if not fid:
                    return None
                if f.get("mimeType", metadata["mimeType"]) != metadata["mimeType"]:
                    LOG.error(f"[GDRIVE] create_folder {name}: Drive answered with a "
                              f"{f.get('mimeType')} ({fid}), not a folder")
                    return None
                if make_public:
                    self._make_public(fid)
                url = f.get("webViewLink") or f"https://drive.google.com/drive/folders/{fid}"
                return {"id": fid, "url": url}
            except Exception as e:
                net = self._net_error(e)
                if net and attempt < 2:
                    LOG.warning(f"[GDRIVE] create_folder: {e}; trying again")
                    time.sleep(2 * (attempt + 1))
                    continue
                LOG.error(f"[GDRIVE] create_folder failed: {e}")
                self.last_error = ("internet / Google Drive tidak terjangkau" if net
                                   else f"gagal membuat folder Drive: {e}")
                return None

    @_drive_serial
    def delete_folder(self, folder_id, permanent=True):
        """Remove one session folder (and what is in it). True when it is gone,
        also when it was already gone; False on an error (try again later)."""
        self._ensure_service()
        if self._service is None:
            return False
        try:
            if permanent:
                self._service.files().delete(fileId=folder_id, supportsAllDrives=True).execute()
            else:
                self._service.files().update(fileId=folder_id, body={"trashed": True},
                                             supportsAllDrives=True).execute()
            return True
        except Exception as e:
            status = str(getattr(getattr(e, "resp", None), "status", ""))
            if status == "404":
                return True                     # already removed (another booth, or by hand)
            if status == "403":
                # Made by another booth's Google login: the drive.file scope can't touch it.
                LOG.info(f"[SOFTFILE] Drive: {folder_id} belongs to another login, skipped")
                return None
            LOG.warning(f"[SOFTFILE] Drive: could not remove {folder_id}: {e}")
            return False

    @_drive_serial
    def delete_old_session_folders(self, older_than_days, permanent=True, skip_ids=()):
        """Remove session folders this app created in the event folder that are
        older than N days. Only folders named like a session
        (<event>-YYYYmmdd_HHMMSS-xxxx) are touched; the drive.file scope also
        limits the app to files it created itself. Folders in skip_ids (kept by a
        member on the website) stay. Returns (removed, failed)."""
        skip_ids = set(skip_ids or ())
        import re as _re
        self._ensure_service()
        if self._service is None:
            return 0, 0
        try:
            parent = self._parent()
        except Exception as e:
            LOG.error(f"[CLEANUP] Drive folder unavailable: {e}")
            return 0, 0
        cutoff = (datetime.datetime.now(datetime.timezone.utc)
                  - datetime.timedelta(days=older_than_days)).strftime("%Y-%m-%dT%H:%M:%S")
        q = (f"'{parent}' in parents and trashed = false and "
             f"mimeType = 'application/vnd.google-apps.folder' and createdTime < '{cutoff}'")
        pat = _re.compile(r"^.+-\d{8}_\d{6}-[0-9a-f]{4}$")
        removed = failed = 0
        token = None
        while True:
            try:
                res = self._service.files().list(
                    q=q, fields="nextPageToken, files(id, name, createdTime)",
                    pageSize=200, pageToken=token,
                    supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
            except Exception as e:
                LOG.error(f"[CLEANUP] Drive list failed: {e}")
                break
            for f in res.get("files", []):
                if not pat.match(f.get("name", "")) or f.get("id") in skip_ids:
                    continue
                try:
                    if permanent:
                        self._service.files().delete(fileId=f["id"], supportsAllDrives=True).execute()
                    else:
                        self._service.files().update(fileId=f["id"], body={"trashed": True},
                                                     supportsAllDrives=True).execute()
                    removed += 1
                    LOG.info(f"[CLEANUP] Drive: removed {f['name']} (created {f.get('createdTime')})")
                except Exception as e:
                    status = getattr(getattr(e, "resp", None), "status", None)
                    if str(status) == "404":
                        # Another booth sharing this folder already removed it.
                        LOG.info(f"[CLEANUP] Drive: {f.get('name')} already removed")
                        continue
                    failed += 1
                    LOG.warning(f"[CLEANUP] Drive: could not remove {f.get('name')}: {e}")
            token = res.get("nextPageToken")
            if not token:
                break
        return removed, failed

    def _find(self, name):
        """The newest file with this name in the sessions folder, or None."""
        parent = self._parent()
        safe = name.replace("'", "\\'")
        res = self._service.files().list(
            q=f"name = '{safe}' and '{parent}' in parents and trashed = false",
            orderBy="modifiedTime desc", pageSize=5,
            fields="files(id, name, size, modifiedTime)").execute()
        files = res.get("files") or []
        return files[0] if files else None

    @_drive_serial
    def read_json(self, name):
        """A JSON file the app saved in its Drive folder, or None (raises on Drive errors)."""
        self._ensure_service()
        if self._service is None:
            raise RuntimeError(self._error or "Google Drive belum login")
        f = self._find(name)
        if not f:
            return None
        data = self._service.files().get_media(fileId=f["id"]).execute()
        return json.loads(data.decode("utf-8-sig"))

    @_drive_serial
    def write_json(self, name, obj):
        """Create or replace a JSON file in the app's Drive folder (not public)."""
        self._ensure_service()
        if self._service is None:
            raise RuntimeError(self._error or "Google Drive belum login")
        from googleapiclient.http import MediaInMemoryUpload
        media = MediaInMemoryUpload(json.dumps(obj, indent=1, ensure_ascii=False).encode("utf-8"),
                                    mimetype="application/json", resumable=False)
        f = self._find(name)
        if f:
            self._service.files().update(fileId=f["id"], media_body=media).execute()
        else:
            self._service.files().create(body={"name": name, "parents": [self._parent()]},
                                         media_body=media, fields="id").execute()

    @_drive_serial
    def download(self, file_id, dest, progress=None):
        """Download a file of the app's Drive folder to dest; progress(fraction)."""
        self._ensure_service()
        if self._service is None:
            raise RuntimeError(self._error or "Google Drive belum login")
        from googleapiclient.http import MediaIoBaseDownload
        dest = Path(dest)
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + ".part")
        with open(part, "wb") as fh:
            dl = MediaIoBaseDownload(fh, self._service.files().get_media(fileId=file_id),
                                     chunksize=8 * 1024 * 1024)
            done = False
            while not done:
                status, done = dl.next_chunk(num_retries=3)
                if progress and status:
                    progress(status.progress())
        part.replace(dest)

    def _make_public(self, file_id):
        try:
            self._service.permissions().create(
                fileId=file_id, body={"type": "anyone", "role": "reader"},
                supportsAllDrives=True,
            ).execute()
        except Exception:
            pass


def _list_printers_win():
    if platform.system() != "Windows":
        return []
    try:
        import win32print
        return [p[2] for p in win32print.EnumPrinters(
            win32print.PRINTER_ENUM_LOCAL | win32print.PRINTER_ENUM_CONNECTIONS)]
    except Exception as e:
        LOG.error(f"[PRINT] can't list printers ({type(e).__name__}: {e}) - "
                  f"pywin32 missing from the build?")
        return []


def _find_preferred_printer(preferred):
    if not preferred:
        return None
    pref_lower = preferred.strip().lower()
    for name in _list_printers_win():
        if pref_lower in name.lower():
            return name
    return None


def _send_pil_image_to_printer_win(pil_img, printer_name=None, paper_size="4x6",
                                    dpi=300, paper_name="", cut="none",
                                    quality="default", media_type="default",
                                    paper_w_mm=None, paper_h_mm=None):
    """Send an in-memory PIL image directly to a Windows printer. No file
    is written — the stamped copy lives only inside this function."""
    if platform.system() != "Windows":
        LOG.info("[PRINT] not Windows — skipping physical print")
        return False
    try:
        import win32print, win32ui, win32con
        from PIL import Image as PILImage, ImageWin
    except Exception as e:
        LOG.warning(f"[PRINT] pywin32 not available: {e}")
        return False
    if printer_name:
        target = printer_name
    else:
        try:
            target = win32print.GetDefaultPrinter()
        except Exception as e:
            LOG.error(f"[PRINT] no default printer: {e}")
            return False
    LOG.info(f"[PRINT] target={target}")
    custom_devmode = None
    try:
        hPrinter = win32print.OpenPrinter(target)
        try:
            info = win32print.GetPrinter(hPrinter, 2)
            devmode = info["pDevMode"]
            if devmode is not None:
                try:
                    devmode.Scale = 100
                except Exception:
                    pass
                devmode = win32print.DocumentProperties(
                    0, hPrinter, target, devmode, devmode,
                    win32con.DM_IN_BUFFER | win32con.DM_OUT_BUFFER)
                custom_devmode = devmode
        finally:
            win32print.ClosePrinter(hPrinter)
    except Exception as e:
        LOG.warning(f"[PRINT] DEVMODE setup failed: {e}")
    hDC = None
    try:
        hDC = win32ui.CreateDC()
        if custom_devmode is not None:
            try:
                hDC.CreatePrinterDC(target, custom_devmode)
            except TypeError:
                hDC.CreatePrinterDC(target)
        else:
            hDC.CreatePrinterDC(target)
        printable_w = hDC.GetDeviceCaps(win32con.HORZRES)
        printable_h = hDC.GetDeviceCaps(win32con.VERTRES)
        physical_w  = hDC.GetDeviceCaps(110)
        physical_h  = hDC.GetDeviceCaps(111)
        offset_x    = hDC.GetDeviceCaps(112)
        offset_y    = hDC.GetDeviceCaps(113)
        LOG.info(f"[PRINT] printable: {printable_w}x{printable_h}px  "
                 f"physical: {physical_w}x{physical_h}px  "
                 f"offset: ({offset_x},{offset_y})px")
        img = pil_img.convert("RGB")
        img_is_portrait      = img.height > img.width
        printer_is_portrait  = printable_h > printable_w
        if img_is_portrait != printer_is_portrait:
            img = img.rotate(90, expand=True)
        fit_mode_print = getattr(_send_pil_image_to_printer_win, "_fit_mode", "cover")
        if fit_mode_print == "driver":
            src_ratio = img.width / img.height
            dst_ratio = printable_w / printable_h
            if src_ratio > dst_ratio:
                new_w = printable_w
                new_h = int(round(printable_w / src_ratio))
            else:
                new_h = printable_h
                new_w = int(round(printable_h * src_ratio))
            img_resized = img.resize((new_w, new_h), PILImage.LANCZOS)
            canvas = PILImage.new("RGB", (printable_w, printable_h), (255, 255, 255))
            paste_x = (printable_w - new_w) // 2
            paste_y = (printable_h - new_h) // 2
            canvas.paste(img_resized, (paste_x, paste_y))
            img = canvas
        elif fit_mode_print == "contain":
            src_ratio = img.width / img.height
            phys_ratio = physical_w / physical_h
            if src_ratio > phys_ratio:
                new_w = physical_w
                new_h = int(round(physical_w / src_ratio))
            else:
                new_h = physical_h
                new_w = int(round(physical_h * src_ratio))
            img_resized = img.resize((new_w, new_h), PILImage.LANCZOS)
            canvas = PILImage.new("RGB", (printable_w, printable_h), (255, 255, 255))
            phys_paste_x = (physical_w - new_w) // 2
            phys_paste_y = (physical_h - new_h) // 2
            paste_x = phys_paste_x - offset_x
            paste_y = phys_paste_y - offset_y
            canvas.paste(img_resized, (paste_x, paste_y))
            img = canvas
        else:
            src_ratio = img.width / img.height
            dst_ratio = printable_w / printable_h
            if src_ratio > dst_ratio:
                new_w = int(img.height * dst_ratio)
                x0 = (img.width - new_w) // 2
                img = img.crop((x0, 0, x0 + new_w, img.height))
            else:
                new_h = int(img.width / dst_ratio)
                y0 = (img.height - new_h) // 2
                img = img.crop((0, y0, img.width, y0 + new_h))
            img = img.resize((printable_w, printable_h), PILImage.LANCZOS)
        hDC.StartDoc("photobooth_print")
        hDC.StartPage()
        dib = ImageWin.Dib(img)
        dib.draw(hDC.GetHandleOutput(), (0, 0, printable_w, printable_h))
        hDC.EndPage()
        hDC.EndDoc()
        hDC.DeleteDC()
        LOG.info(f"[PRINT] sent to {target}")
        return True
    except Exception as e:
        LOG.error(f"[PRINT] failed: {e}")
        try:
            if hDC is not None:
                hDC.DeleteDC()
        except Exception:
            pass
        return False


def print_session_image(pil_img, layout=None, password=None, qr_url=None):
    """Stamp the image in-memory + send to printer. Stamped copy is NEVER
    saved to disk — it exists only for the duration of this call."""
    pcfg = CONFIG.get("printing", {})
    if not pcfg.get("enabled", True):
        LOG.info("[PRINT] disabled in config — skipping")
        return False
    # Stamp now (in memory only). Original pil_img untouched.
    stamped = stamp_password_on_image(pil_img, password, qr_url=qr_url) if password else pil_img
    mode = str(pcfg.get("mode", "DSRX")).upper()
    if mode == "OTHER":
        other = pcfg.get("other", {}) or {}
        preferred = (other.get("printer") or pcfg.get("preferred_printer") or "").strip()
        printer = _find_preferred_printer(preferred) if preferred else None
        _send_pil_image_to_printer_win._fit_mode = str(other.get("fit_mode", "driver"))
        return _send_pil_image_to_printer_win(
            stamped, printer_name=printer,
            paper_size=pcfg.get("paper_size", "4x6"),
            dpi=int(pcfg.get("dpi", 300)),
            paper_name=other.get("paper_name", "") or "",
            cut="none",
            quality=str(other.get("quality", "best")),
            media_type=str(other.get("media_type", "matte")),
            paper_w_mm=other.get("paper_w_mm", 100),
            paper_h_mm=other.get("paper_h_mm", 150),
        )
    _send_pil_image_to_printer_win._fit_mode = "cover"
    cut_mode = (layout.get("cut") if layout else None) or "none"
    name_cut     = (pcfg.get("printer_cut")     or "").strip()
    name_non_cut = (pcfg.get("printer_non_cut") or "").strip()
    legacy       = (pcfg.get("preferred_printer") or "").strip()
    if cut_mode == "none":
        preferred = name_non_cut or legacy
    else:
        preferred = name_cut or legacy
    printer = _find_preferred_printer(preferred) if preferred else None
    paper_name = ""
    cut = "none"
    if printer and layout:
        paper_name = layout.get("paper_name", "") or ""
        cut        = layout.get("cut", "none")
        if cut == "2inch" and not paper_name:
            paper_name = "PR (2x6)*2"
    return _send_pil_image_to_printer_win(
        stamped, printer_name=printer,
        paper_size=pcfg.get("paper_size", "4x6"),
        dpi=int(pcfg.get("dpi", 300)),
        paper_name=paper_name, cut=cut,
    )


# ================= BACKGROUND SAVER =================
VIDEO_FRAME_JPEG_QUALITY = 85    # frames kept for the session videos (re-encoded to mp4 anyway)
SAVER_PHOTO_MAX_SIDE = 1280      # photos the saver keeps (moving-picture stand-ins, 720 px wide)


def pack_video_frame(img):
    """A camera frame kept in memory for the behind-the-scenes / moving-picture videos,
    as JPEG bytes: ~78 KB instead of ~1.2 MB raw at 480p (a 60 s session buffer: ~115 MB
    instead of ~1.8 GB). About 1 ms per frame."""
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, VIDEO_FRAME_JPEG_QUALITY])
    return buf.tobytes() if ok else img


def unpack_video_frame(frame):
    """The BGR array of a frame from pack_video_frame (an array passes through)."""
    if isinstance(frame, (bytes, bytearray, memoryview)):
        return cv2.imdecode(np.frombuffer(frame, np.uint8), cv2.IMREAD_COLOR)
    return frame


def _shrunk(img, max_side):
    h, w = img.shape[:2]
    s = max_side / float(max(h, w))
    return cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA) \
        if s < 1.0 else img.copy()


class BackgroundSaverThread(QThread):
    """Encodes BTS + Moving-picture videos off the UI thread, then triggers
    upload. GIF generation removed (too heavy at high cam res)."""
    finished_save = pyqtSignal(list, list)

    def __init__(self, parent, bts_mp4_path, mov_mp4_path,
                 bts_buffer, moving_clips, captured_frames,
                 video_fps, bts_speed, bts_max_duration_s, moving_speed,
                 overlay_path, slot_rects, slot_to_pose=None, fit_mode="cover",
                 moving_clip_s=3.0, sticker_id=""):
        super().__init__(parent)
        self._sticker_id  = sticker_id
        self._bts_path    = bts_mp4_path
        self._mov_path    = mov_mp4_path
        self._bts_buffer  = list(bts_buffer)
        self._moving_clips = [list(c) if c else None for c in moving_clips]
        # Only stand-ins for poses without a clip, drawn into a 720 px wide video: no need
        # for full-size copies (~70 MB each from a DSLR).
        self._captured_frames = [_shrunk(f, SAVER_PHOTO_MAX_SIDE) for f in captured_frames]
        self._video_fps   = video_fps
        self._bts_speed   = bts_speed
        self._bts_max_d   = bts_max_duration_s
        self._moving_speed = moving_speed
        self._moving_clip_s = moving_clip_s
        self._overlay_path = overlay_path
        self._slot_rects  = slot_rects
        self._slot_to_pose = list(slot_to_pose) if slot_to_pose else None
        self._fit_mode    = fit_mode

    def run(self):
        paths, errors = [], []
        if self._bts_buffer:
            try:
                self._write_bts(self._bts_path)
                if Path(self._bts_path).exists():
                    paths.append(str(self._bts_path))
            except Exception as e:
                errors.append(f"BTS: {e}")
        if any(c for c in self._moving_clips):
            try:
                self._write_moving(self._mov_path)
                if Path(self._mov_path).exists():
                    paths.append(str(self._mov_path))
            except Exception as e:
                errors.append(f"Moving-pic: {e}")
        # Let go of the session's frames now: the thread object lives on (its parent is the
        # main window), and kept them all -> RAM full after about 12 sessions (MemoryError).
        self._bts_buffer = []
        self._moving_clips = []
        self._captured_frames = []
        self.finished_save.emit(paths, errors)

    def _write_bts(self, mp4_path):
        src = self._bts_buffer
        n_src = len(src)
        if n_src == 0:
            return
        fps = self._video_fps
        real_duration = n_src / float(fps)
        target_duration = min(real_duration / self._bts_speed, self._bts_max_d)
        target_duration = max(target_duration, 1.0)
        n_out = max(int(round(target_duration * fps)), 1)
        if n_out == 1:
            picked_idx = [0]
        else:
            picked_idx = [int(round(i * (n_src - 1) / (n_out - 1))) for i in range(n_out)]
        h, w = unpack_video_frame(src[0]).shape[:2]
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(mp4_path), fourcc, fps, (w, h))
        if not writer.isOpened():
            raise RuntimeError("Cannot open VideoWriter")
        tracker = stickers.LiveTracker(every=1) if self._sticker_id else None
        for i in picked_idx:
            frame = unpack_video_frame(src[i])
            writer.write(tracker.draw(frame, self._sticker_id) if tracker else frame)
        writer.release()

    def _write_moving(self, mp4_path):
        if not self._overlay_path:
            raise RuntimeError("No overlay path")
        overlay = Image.open(self._overlay_path).convert("RGBA")
        ow, oh = overlay.size
        rects = self._slot_rects
        if rects is None:
            rects = fallback_slot_rects(ow, oh, len(self._moving_clips))
        n_slots = len(rects)
        clips_src = []
        for slot_idx in range(n_slots):
            if self._slot_to_pose and slot_idx < len(self._slot_to_pose):
                pose_idx = self._slot_to_pose[slot_idx]
            else:
                pose_idx = slot_idx
            if 0 <= pose_idx < len(self._moving_clips) and self._moving_clips[pose_idx]:
                frames_src = self._moving_clips[pose_idx]
            elif 0 <= pose_idx < len(self._captured_frames):
                frames_src = [self._captured_frames[pose_idx]]
            else:
                frames_src = [np.zeros((rects[slot_idx][3], rects[slot_idx][2], 3), dtype=np.uint8)]
            clips_src.append(frames_src)
        # Frames are unpacked one at a time while writing (not all clips at once); the
        # sticker trackers still see each clip's frames in order.
        trackers = [stickers.LiveTracker(every=1) for _ in clips_src] if self._sticker_id else None

        def cell(slot_idx, t):
            f = unpack_video_frame(clips_src[slot_idx][t])
            return trackers[slot_idx].draw(f, self._sticker_id) if trackers else f

        clip_len = min(len(c) for c in clips_src)
        if clip_len < 1:
            clip_len = 1
        # The rolling buffer was filled over ~moving_clip_s seconds of real
        # time. To play back at REAL-TIME speed, the output fps must equal
        # (frames actually captured) / (seconds they span), NOT video_fps —
        # because the capture loop usually lands fewer frames than video_fps.
        clip_seconds = max(0.1, float(self._moving_clip_s))
        real_fps = clip_len / clip_seconds
        fps = max(1, int(round(real_fps * self._moving_speed)))
        out_w = 720
        out_h = int(round(oh * (out_w / ow)))
        if out_w % 2: out_w -= 1
        if out_h % 2: out_h -= 1
        ov = np.array(overlay)
        alpha_arr = ov[:, :, 3]
        has_transparent_slots = bool((alpha_arr < SLOT_ALPHA_MAX).any())
        if has_transparent_slots:   # clear half-opaque holes (see _build_final_canvas)
            ov[:, :, 3] = np.where(alpha_arr < SLOT_ALPHA_MAX, 0, alpha_arr)
            overlay = Image.fromarray(ov, "RGBA")
        overlay_small = overlay.resize((out_w, out_h), Image.BILINEAR)
        sx = out_w / ow
        sy = out_h / oh
        scaled_rects = []
        for (rx, ry, rw, rh) in rects:
            scaled_rects.append((
                int(round(rx * sx)),
                int(round(ry * sy)),
                max(1, int(round(rw * sx))),
                max(1, int(round(rh * sy))),
            ))
        fourcc = cv2.VideoWriter_fourcc(*"mp4v")
        writer = cv2.VideoWriter(str(mp4_path), fourcc, fps, (out_w, out_h))
        if not writer.isOpened():
            raise RuntimeError("Cannot open VideoWriter")
        for t in range(clip_len):
            canvas = Image.new("RGBA", (out_w, out_h), (255, 255, 255, 255))
            if has_transparent_slots:
                for slot_idx in range(min(len(clips_src), len(scaled_rects))):
                    cell_frame_bgr = cell(slot_idx, t)
                    sxp, syp, swp, shp = scaled_rects[slot_idx]
                    cell_resized = crop_center_to_aspect(cell_frame_bgr, swp, shp, fit_mode=self._fit_mode)
                    cell_rgb = cv2.cvtColor(cell_resized, cv2.COLOR_BGR2RGB)
                    cell_pil = Image.fromarray(cell_rgb)
                    canvas.paste(cell_pil, (sxp, syp))
                canvas.paste(overlay_small, (0, 0), overlay_small)
            else:
                canvas.paste(overlay_small, (0, 0), overlay_small)
                for slot_idx in range(min(len(clips_src), len(scaled_rects))):
                    cell_frame_bgr = cell(slot_idx, t)
                    sxp, syp, swp, shp = scaled_rects[slot_idx]
                    cell_resized = crop_center_to_aspect(cell_frame_bgr, swp, shp, fit_mode=self._fit_mode)
                    cell_rgb = cv2.cvtColor(cell_resized, cv2.COLOR_BGR2RGB)
                    cell_pil = Image.fromarray(cell_rgb)
                    canvas.paste(cell_pil, (sxp, syp))
            rgb_arr = np.array(canvas.convert("RGB"))
            bgr_arr = cv2.cvtColor(rgb_arr, cv2.COLOR_RGB2BGR)
            writer.write(bgr_arr)
        writer.release()


# ================= MAIN WINDOW =================
class MainWindow(QMainWindow):
    # Worker threads post UI updates through this (queued to the UI thread).
    # QTimer.singleShot(0, lambda) from a plain Python thread never fires.
    _ui_sig = pyqtSignal(object)

    SCREEN_HOME    = 0
    SCREEN_LAYOUTS = 1
    SCREEN_CODE    = 6   # 9-digit code input (between layout pick and capture)
    SCREEN_CAPTURE = 2
    SCREEN_FRAMES  = 3
    SCREEN_PRINT   = 4
    SCREEN_DONE    = 5

    def __init__(self):
        super().__init__()
        self._ui_sig.connect(self._run_ui_fn)
        self.setWindowFlags(Qt.FramelessWindowHint)
        self.showFullScreen()
        self.setStyleSheet(f"""
            QMainWindow {{
                background: qlineargradient(
                    x1:0, y1:0, x2:0, y2:1,
                    stop:0 {COLORS['cream']}, stop:1 {COLORS['blush']});
            }}
        """)
        self.icons = IconLoader(self)
        self.overlay_path        = None
        self.frame_paths         = []
        self.frame_buttons       = []
        self.captured_frames     = []
        self.last_raw_frame      = None
        self.is_reviewing        = False
        self.is_reviewing_final  = False
        self.temp_canvas         = None
        self.current_step        = 1
        self.session_started     = False
        self.thumbnail_cache     = {}
        self.slot_widgets        = []
        self.layouts             = load_products()
        self.current_layout      = self._resolve_default_layout()
        self.shots_per_session   = self.current_layout.get("poses", 4)
        self.pose_aspects        = [3 / 4] * self.shots_per_session
        self.video_fps           = CONFIG["video_fps"]
        self.bts_speed           = CONFIG["bts_speed"]
        self.bts_max_duration_s  = CONFIG["bts_max_duration_s"]
        self.moving_clip_s       = CONFIG["moving_clip_s"]
        self.moving_speed        = CONFIG["moving_speed"]
        self.video_short_side    = CONFIG["video_short_side_px"]
        self.video_record_size   = (640, 480)
        self.bts_buffer          = []
        self.rolling_buffer      = []
        self.moving_clips        = [None] * self.shots_per_session
        self._last_record_ts     = 0.0
        self._pending_moving_clip = None
        self.max_retakes_per_shot = CONFIG["max_retakes_per_shot"]
        self.retakes_used         = 0
        self.extra_shots          = max(0, int(CONFIG.get("extra_shots", 0) or 0))
        self.all_shots            = []   # every shot this session (kept + bonus)
        self.all_clips            = []
        self.picked_indices       = []   # all_shots index per layout pose
        self.pick_pool            = []   # all_shots indices on the frame screen: frame, favorites, rest
        self.pick_keep            = 0    # first pick_keep of pick_pool are the customer's picks
        self.retake_shots         = []   # (frame, clip, step) of takes replaced by a retake
        self.shot_labels          = []
        self.kept_shot_idx        = []
        self._fp_sel              = None # frame-picker slot tapped for a swap
        self._fp_thumb_cache      = {}
        self.extra_prints         = 0
        self._slot_rect_cache     = {}
        self.current_filter   = "none"
        self._filter_cache    = {}
        self._save_done   = False
        self._save_paths  = []
        self._save_errors = []
        self._final_png_path = None
        # Painted pastel backdrop; every screen is transparent on top of it.
        self._bg = PastelBackground()
        self.stack = QStackedWidget(self._bg)
        self.stack.setStyleSheet("QStackedWidget { background: transparent; }")
        _bg_l = QVBoxLayout(self._bg)
        _bg_l.setContentsMargins(0, 0, 0, 0)
        _bg_l.addWidget(self.stack)
        self.setCentralWidget(self._bg)
        self.stack.currentChanged.connect(self._apply_screen_background)   # picture per step
        self.stack.currentChanged.connect(lambda *_: QTimer.singleShot(0, self._update_help_btn))
        self._top_bar_widget = None
        self._build_homepage()
        self._build_layout_picker()
        self._build_capture_screen()
        self._build_frame_picker()
        self._build_print_screen()
        self._build_done_screen()
        self._build_code_screen()
        self._build_payment_screen()
        self._build_pick_screen()
        self.stack.setCurrentIndex(self.SCREEN_HOME)
        self._load_frames()
        self.canon_mode = False
        self._canon_waiting = False
        self._cam_warming = False
        self._cam_frame_seen = False
        self._warm_token = 0
        self.fit_mode = str((CONFIG.get("camera", {}) or {}).get("fit_mode", "cover")).lower()
        if self.fit_mode not in ("cover", "contain"):
            self.fit_mode = "cover"
        # The camera is opened per session (_start_session) and released when
        # the session goes to print, so every session gets a fresh EDSDK/OpenCV
        # connection instead of one long-lived handle that goes stale.
        self.camera = None
        QTimer.singleShot(0, self._fit_capture_layout)
        # Session time limits (photo part, pick + frame part).
        self._phase = None
        self._phase_left = 0
        self._phase_paused = False
        self._photo_time_up = False
        self._phase_labels = {}
        self._phase_timer = QTimer(self)
        self._phase_timer.setInterval(1000)
        self._phase_timer.timeout.connect(self._phase_tick)
        # Storage cleanup: shortly after start-up, then once a day.
        self._cleanup_timer = QTimer(self)
        self._cleanup_timer.setInterval(24 * 3600 * 1000)
        self._cleanup_timer.timeout.connect(self._run_cleanup)
        self._cleanup_timer.start()
        QTimer.singleShot(20000, self._run_cleanup)
        # Soft file page: send page links still waiting, remove Drive folders past their
        # time (the website says which), every hour.
        self._softfile_held = None          # folder ids a member keeps (website)
        self._softfile_held_at = 0.0
        self._softfile_busy = False
        self._softfile_sending = False
        self._cleanup_after_held = False
        self._softfile_timer = QTimer(self)
        self._softfile_timer.setInterval(60 * 60 * 1000)
        self._softfile_timer.timeout.connect(self._run_softfile_cleanup)
        self._softfile_timer.start()
        QTimer.singleShot(90 * 1000, self._run_softfile_cleanup)
        QTimer.singleShot(1500, self._report_update_result)
        # Face model for stickers / beauty: load it in the background now.
        QTimer.singleShot(3000, lambda: threading.Thread(target=beauty.warm_up, daemon=True).start())
        # Website connection: hidden browser (BOOTH_SITE_URL) or plain HTTPS (SESSIONS_URL).
        self.web_bridge = None
        self._db_flushing = False
        if BOOTH_SITE_URL:
            try:
                import web_bridge
                sites = _site_urls()
                self.web_bridge = web_bridge.WebBridge(
                    [u + "/booth/bridge" for u in sites], SESSIONS_API_KEY,
                    BASE_DIR / "webdata", self, on_site_change=self._site_changed)
                global _bridge_flush
                _bridge_flush = self._flush_sessions_bridge
                LOG.info(f"[WEB] using hidden browser for {sites[0]}"
                         + (f" (cadangan: {', '.join(sites[1:])})" if len(sites) > 1 else ""))
            except Exception as e:
                LOG.error(f"[WEB] hidden browser unavailable ({e}); website calls disabled. "
                          f"Install PyQtWebEngine and rebuild.")
        # Sessions saved while offline go up as soon as the internet is back.
        self._db_timer = QTimer(self)
        self._db_timer.setInterval(5 * 60 * 1000)
        self._db_timer.timeout.connect(self._flush_sessions_now)
        self._db_timer.start()
        QTimer.singleShot(30000, self._db_timer.timeout.emit)
        self.dnp = None
        self._start_dnp_monitor()
        # Machine status for the website dashboard (running, screen, paper left): sent
        # when the app opens, after every print, and every 5 minutes.
        self._started_at = time.time()
        self._last_session_done = None
        self._hb_pending = False
        self._hb_timer = QTimer(self)                 # every minute: back to the main site?
        self._hb_timer.setInterval(60 * 1000)
        self._hb_timer.timeout.connect(self._check_main_site)
        self._hb_timer.start()
        self._hb_5min = QTimer(self)
        self._hb_5min.setInterval(5 * 60 * 1000)
        self._hb_5min.timeout.connect(self._send_heartbeat)
        self._hb_5min.start()
        QTimer.singleShot(15000, self._send_heartbeat)
        if PRODUCTS_URL:
            self._products_timer = QTimer(self)
            self._products_timer.setInterval(max(1, int(PRODUCTS_REFRESH_MIN)) * 60 * 1000)
            self._products_timer.timeout.connect(self._refresh_products)
            self._products_timer.start()
        self._start_drive_sync()

    def _refresh_products(self):
        def _work():
            live = fetch_products()
            if live:
                self._ui(lambda: self._apply_products(load_products()))
        threading.Thread(target=_work, daemon=True).start()

    def _apply_products(self, layouts):
        """Swap in a new product list (only while nobody is mid-session)."""
        if self.stack.currentIndex() not in (self.SCREEN_HOME,):
            return
        if json.dumps(layouts, sort_keys=True) == json.dumps(self.layouts, sort_keys=True):
            return
        self.layouts = layouts
        while self.layout_strip.count():
            item = self.layout_strip.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self.layout_buttons = []
        self._lp_selected_layout = None
        self._fill_layout_strip(self._sale_layouts())
        LOG.info(f"[PRODUCTS] layout list updated ({len(self.layouts)})")

    # ================= MACHINE STATUS FOR THE WEBSITE =================
    def _machine_state(self):
        """(state, what the screen shows) for the website: idle / session / admin."""
        idx = self.stack.currentIndex()
        g = lambda name: getattr(self, name, -99)
        if idx == self.SCREEN_HOME:
            return "idle", "Siap, layar awal"
        if idx in (g("SCREEN_SETTINGS"), g("SCREEN_PRODUCTS")):
            return "admin", "Menu admin / setting"
        if idx in (self.SCREEN_LAYOUTS, self.SCREEN_CODE, g("SCREEN_PAYMENT"), g("SCREEN_CONTACT"),
                   g("SCREEN_COUPON")):
            return "session", "Customer: pilih paket / bayar"
        if idx == self.SCREEN_CAPTURE:
            return "session", "Customer: sesi foto"
        if idx in (g("SCREEN_PICK"), self.SCREEN_FRAMES):
            return "session", "Customer: pilih foto & frame"
        if idx in (self.SCREEN_PRINT, self.SCREEN_DONE):
            return "session", "Mencetak / selesai"
        return "session", "Sesi berjalan"

    def _heartbeat_payload(self):
        import shutil
        state, screen = self._machine_state()
        snap = self.dnp.snapshot() if self.dnp else None
        printer, printer_ok = "tidak terbaca", None
        left = total = None
        if snap and snap["available"]:
            left, total = snap["remaining"], snap["initial"]
            printer = snap["status_text"]
            printer_ok = not (snap["status"] in self._DNP_BLOCKING or (left is not None and left <= 0))
        elif snap and snap.get("error"):
            printer, printer_ok = str(snap["error"])[:120], False
        elif not ((CONFIG.get("printing", {}) or {}).get("enabled", True)):
            printer = "cetak dimatikan"
        try:
            disk = round(shutil.disk_usage(str(BASE_DIR)).free / 1e9, 1)
        except OSError:
            disk = None
        return {
            "machine": str(CONFIG.get("booth_name", "") or ""),
            "outlet": str(CONFIG.get("outlet", "") or ""),
            "version": APP_VERSION,
            "state": state, "screen": screen,
            # Paper shown everywhere = printer's count + err.count (sheets of backup-site
            # sessions, which the central database does not have).
            "paper_left": self._paper_shown(left), "paper_total": total,
            "printer": printer, "printer_ok": printer_ok,
            "disk_free_gb": disk,
            "uptime_min": int((time.time() - self._started_at) / 60),
            "last_session_min": (int((time.time() - self._last_session_done) / 60)
                                 if self._last_session_done else None),
        }

    def _active_site(self):
        """The website in use now: the main one, or the backup while the main is down."""
        bridge = getattr(self, "web_bridge", None)
        return bridge.default_site if bridge is not None else _site_url(BOOTH_SITE_URL)

    def _site_changed(self, site):
        LOG.warning(f"[WEB] website aktif sekarang: {site}")

    def _check_main_site(self):
        """Every minute: on the backup site for 10 minutes and nobody at the booth: try
        the main site again."""
        bridge = getattr(self, "web_bridge", None)
        if (bridge is not None and bridge.on_backup() and time.time() - bridge.switched_at > 600
                and self._machine_state()[0] == "idle"):
            bridge.try_primary()

    def _send_heartbeat(self, attempt=1):
        """When the app opens, after every print and every 5 minutes: tell the website how
        this booth is (dashboard "Kondisi mesin": screen, paper left = printer + err.count,
        printer). A failed send is tried again 1 and 2 minutes later."""
        if getattr(self, "web_bridge", None) is None or self._hb_pending or getattr(self, "_shut_down", False):
            return
        if not str(CONFIG.get("booth_name", "") or "").strip():
            return
        try:
            payload = self._heartbeat_payload()
        except Exception as e:
            LOG.warning(f"[STATUS] heartbeat payload failed: {e}")
            return
        self._hb_pending = True

        def _done(st, data, err):
            self._hb_pending = False
            if err or not (200 <= int(st or 0) < 300):
                if not getattr(self, "_hb_warned", False):
                    self._hb_warned = True
                    LOG.warning(f"[STATUS] heartbeat failed ({st}): {err or data}")
                if attempt < 3:
                    QTimer.singleShot(60000 * attempt, lambda: self._send_heartbeat(attempt + 1))
            elif getattr(self, "_hb_warned", False):
                self._hb_warned = False
                LOG.info("[STATUS] heartbeat ok again")
        try:
            self.web_bridge.call("/booth/heartbeat", payload, _done)
        except Exception as e:
            self._hb_pending = False
            LOG.warning(f"[STATUS] heartbeat failed: {e}")

    # ================= PRINTER PAPER / STATUS (DNP) =================
    def _start_dnp_monitor(self):
        pcfg = CONFIG.get("printing", {}) or {}
        mcfg = pcfg.get("media", {}) or {}
        if not pcfg.get("enabled", True) or not mcfg.get("enabled", True):
            return
        if platform.system() != "Windows":
            return
        # Status is read from the base DNP printer (default "DS-RX1"), not the
        # "(cut)/(non_cut)" print queues. Exact name match (case-insensitive).
        want = (mcfg.get("printer_name") or "DS-RX1").strip().lower()
        printers = _list_printers_win()
        name = next((p for p in printers if p.strip().lower() == want), None)
        if not name:
            LOG.warning(f"[DNP] printer named {want!r} not found - paper counter disabled. "
                        f"Installed printers: {printers}")
            return
        self.dnp = dnp_status.DnpMonitor(name, dll_dir=(mcfg.get("dnp_dll_dir") or None),
                                         poll_s=float(mcfg.get("poll_s", 15)))
        self.dnp.on_update(lambda _snap: self._ui(self._refresh_media_ui))
        self.dnp.start()

    # Operator-fixable printer states that make printing impossible.
    _DNP_BLOCKING = {0x00010008, 0x00010010, 0x00020001, 0x00020002,
                     0x00020004, 0x00020008, 0x00020020}

    def _refresh_media_ui(self):
        """Home-screen paper / printer notice; block new sessions when needed."""
        if not hasattr(self, "media_label"):
            return
        mcfg = ((CONFIG.get("printing", {}) or {}).get("media", {}) or {})
        snap = self.dnp.snapshot() if self.dnp else None
        txt, level, blocked = None, "ok", False
        if snap and snap["available"]:
            left, code = snap["remaining"], snap["status"]
            total = snap["initial"]
            self._check_new_roll(left)
            shown = self._paper_shown(left)       # display only; checks use the printer's count
            count = (f"{shown}/{total}" if (shown is not None and total) else
                     (str(shown) if shown is not None else "?"))
            if code in self._DNP_BLOCKING or (left is not None and left <= 0):
                txt = ("Kertas habis" if (left is not None and left <= 0)
                       else snap["status_text"]) + " \u2014 panggil petugas"
                level = "bad"
                blocked = bool(mcfg.get("block_when_empty", True))
            else:
                txt = f"Kertas {count}"
                if left is not None and left <= int(mcfg.get("warn_below", 50)):
                    level = "low"
        if txt:
            bg = {"ok": "rgba(255,255,255,0.85)", "low": COLORS["pink_dk"],
                  "bad": COLORS["danger"]}[level]
            fg = COLORS["ink_soft"] if level == "ok" else "white"
            self.media_label.setText(txt)
            self.media_label.setStyleSheet(
                f"color: {fg}; background: {bg}; border-radius: 14px; "
                f"font-size: 15px; font-weight: 800; padding: 6px 14px;")
            self.media_label.adjustSize()
            self.media_label.show()
            self.media_label.raise_()
        else:
            self.media_label.hide()
        self.btn_start.setEnabled(not blocked)

    PAPER_ROLL_FILE = BASE_DIR / "paper_roll.json"     # last sheet count seen (survives restarts)

    def _check_new_roll(self, left):
        """A new roll (the printer's count went UP by 10 or more since last seen, also
        across restarts): err.count back to 0, its old value written in the log."""
        if left is None or left == getattr(self, "_roll_last_left", None):
            return
        last = getattr(self, "_roll_last_left", None)
        if last is None:
            try:
                last = json.loads(self.PAPER_ROLL_FILE.read_text(encoding="utf-8")).get("last_left")
            except Exception:
                last = None
        self._roll_last_left = left
        try:
            self.PAPER_ROLL_FILE.write_text(json.dumps({"last_left": left}), encoding="utf-8")
        except Exception as e:
            LOG.warning(f"[ERR] {self.PAPER_ROLL_FILE.name} not saved: {e}")
        try:
            last = int(last) if last is not None else None
        except (TypeError, ValueError):
            last = None
        if last is not None and left >= last + 10:
            n = self._err_count()
            LOG.warning(f"[ERR] new paper roll ({last} -> {left} sheets in the printer): "
                        f"err.count {n} -> 0")
            if n:
                try:
                    save_config_values({"err.count": 0})
                except Exception as e:
                    LOG.error(f"[ERR] err.count not reset: {e}")

    def _err_count(self):
        try:
            return max(0, int(cfg_get("err.count", 0) or 0))
        except (TypeError, ValueError):
            return 0

    def _paper_shown(self, left):
        """Paper count shown on the machine and the dashboard: the printer's count +
        err.count (None stays None). Decisions (enough paper? empty?) use the printer's
        own count (_paper_left), never this."""
        return None if left is None else left + self._err_count()

    def _paper_left(self):
        """Sheets really left in the printer (for checks: enough paper, empty)."""
        snap = self.dnp.snapshot() if self.dnp else None
        if snap and snap["available"] and snap["remaining"] is not None:
            return snap["remaining"]
        return None

    def _run_cleanup(self):
        """Remove old sessions locally and in Google Drive (background thread)."""
        cfg = CONFIG.get("cleanup", {}) or {}
        if not cfg.get("enabled", False):
            return
        if getattr(self, "_cleanup_running", False):
            return
        self._cleanup_running = True
        # Folders a member keeps (from the website, see _run_softfile_cleanup). Not known
        # lately while the page is in use: leave Drive alone rather than remove one.
        held = self._softfile_held if time.time() - self._softfile_held_at < 3 * 3600 else None

        def _work():
            try:
                n = cleanup_local_storage(int(cfg.get("local_days", 0) or 0),
                                          int(cfg.get("logs_days", 0) or 0))
                LOG.info(f"[CLEANUP] local: removed {n} old item(s)")
                days = int(cfg.get("drive_days", 0) or 0)
                gd = _load_gdrive_config()
                tok = Path(gd.get("token_path", "oauth_token.json"))
                tok = tok if tok.is_absolute() else BASE_DIR / tok
                if days > 0 and _softfile_page_on() and held is None:
                    LOG.info("[CLEANUP] Drive skipped: member-kept folders not known yet "
                             "(website not reached); runs again once they are")
                    self._cleanup_after_held = True
                    days = 0
                # Only with a saved login: never pop a browser sign-in from here.
                if days > 0 and gd.get("enabled", False) and tok.exists():
                    up = GDriveUploader(gd.get("client_secrets_path", "client_secret.json"),
                                        gd.get("folder_id"), gd.get("token_path", "oauth_token.json"))
                    ok, bad = up.delete_old_session_folders(
                        days, permanent=bool(cfg.get("drive_permanent_delete", True)),
                        skip_ids=held or ())
                    LOG.info(f"[CLEANUP] Drive: removed {ok} session folder(s) older than "
                             f"{days} days" + (f", {bad} failed" if bad else ""))
            except Exception as e:
                LOG.error(f"[CLEANUP] failed: {e}")
            finally:
                self._cleanup_running = False

        threading.Thread(target=_work, daemon=True).start()

    # ================= CAMERA LIFECYCLE (one connection per session) =================
    def _create_camera(self):
        """Open a fresh camera thread (Canon via EDSDK, or OpenCV webcam)."""
        cam_cfg = CONFIG.get("camera", {}) or {}
        cam_index = cam_cfg.get("index", "auto")
        cam_source = str(cam_cfg.get("source", "opencv")).lower()
        LOG.info(f"[CAMERA] config camera.source={cam_source!r} index={cam_index!r}")
        self.canon_mode = False
        self._canon_max_long = cam_cfg.get("canon_max_long_side", 3000)
        if cam_source == "canon":
            try:
                from canon_edsdk import CanonCameraThread
                self.camera = CanonCameraThread(
                    dll_dir=(cam_cfg.get("edsdk_dll_dir") or None),
                    use_af=bool(cam_cfg.get("canon_use_af", True)),
                    fail_timeout_s=float(cam_cfg.get("canon_fail_timeout_s", 30)))
                self.canon_mode = True
                LOG.info("[CAMERA] source=canon (Canon DSLR via EDSDK)")
            except Exception as e:
                LOG.error(f"[CAMERA] Canon EDSDK init FAILED: {e!r}")
                LOG.error("[CAMERA] canon traceback:" + chr(10) + traceback.format_exc())
                LOG.error("[CAMERA] falling back to OpenCV webcam")
                self.camera = CameraThread(cam_index)
        else:
            self.camera = CameraThread(cam_index)
        try:
            self.camera.backend_pref = cam_cfg.get("backend", "any")
            w_cfg = cam_cfg.get("width", "auto")
            h_cfg = cam_cfg.get("height", "auto")
            self.camera.req_width  = w_cfg if isinstance(w_cfg, str) else int(w_cfg)
            self.camera.req_height = h_cfg if isinstance(h_cfg, str) else int(h_cfg)
            fit_mode = str(cam_cfg.get("fit_mode", "cover")).lower()
            if fit_mode not in ("cover", "contain"):
                fit_mode = "cover"
            self.camera.fit_mode = fit_mode
            self.fit_mode = fit_mode
        except Exception:
            self.fit_mode = "cover"
        self.camera.frame_ready.connect(self._on_cam_frame)
        if self.canon_mode:
            self.camera.still_ready.connect(self._on_canon_still)
            self.camera.capture_failed.connect(self._on_canon_capture_failed)
            self.camera.camera_lost.connect(self._on_canon_lost)
        self._cam_frame_seen = False
        self.camera.start()
        LOG.info("[CAMERA] opened for new session")

    def _release_camera(self):
        """Stop the camera thread so it closes its session (EDSDK
        CloseSession + TerminateSDK / cv2 release). Non-blocking: the thread
        finishes in the background; _create_camera waits for it if needed."""
        cam = self.camera
        if cam is None:
            return
        self.camera = None
        self._warm_token += 1
        self._cam_warming = False
        for sig in ("frame_ready", "still_ready", "capture_failed", "camera_lost"):
            try:
                getattr(cam, sig).disconnect()
            except Exception:
                pass
        cam.running = False
        self._old_cameras = [c for c in getattr(self, "_old_cameras", []) if c.isRunning()]
        self._old_cameras.append(cam)
        LOG.info("[CAMERA] released (session ended)")

    def _wait_old_cameras(self, timeout_ms=15000):
        for c in getattr(self, "_old_cameras", []):
            if c.isRunning() and not c.wait(timeout_ms):
                LOG.warning("[CAMERA] previous camera thread still running")
        # Keep refs to any still-running thread: destroying a running QThread crashes.
        self._old_cameras = [c for c in getattr(self, "_old_cameras", []) if c.isRunning()]

    def _ui(self, fn):
        """Run fn on the UI thread; safe to call from worker threads."""
        self._ui_sig.emit(fn)

    def _run_ui_fn(self, fn):
        try:
            fn()
        except Exception as e:
            LOG.warning(f"[UI] deferred call failed: {e}")

    def _build_homepage(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        root = QVBoxLayout(screen)
        root.setContentsMargins(72, 36, 72, 32)
        root.setSpacing(0)
        ink, soft, acc = COLORS["ink"], COLORS["ink_soft"], COLORS["pink"]
        mono = f"font-family: '{FONT_MONO}'; font-size: 15px; letter-spacing: 2px; background: transparent;"

        def hairline():
            line = QFrame()
            line.setFixedHeight(1)
            line.setStyleSheet(f"background: {COLORS['border']}; border: none;")
            return line

        # Masthead: studio tag left, machine metadata + admin right.
        top = QHBoxLayout()
        top.setSpacing(24)
        eyebrow = QLabel("")
        eyebrow.setStyleSheet(f"color: {ink}; {mono} font-weight: 700;")
        self.home_eyebrow = eyebrow
        top.addWidget(eyebrow)
        top.addStretch(1)
        self.home_meta = QLabel("")
        self.home_meta.setStyleSheet(f"color: {soft}; {mono}")
        top.addWidget(self.home_meta)
        btn_admin = QPushButton("ADMIN")
        btn_admin.setFixedHeight(40)
        btn_admin.setCursor(Qt.PointingHandCursor)
        btn_admin.setFocusPolicy(Qt.NoFocus)
        btn_admin.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {soft}; border: 1px solid {COLORS['border']};
                           border-radius: 4px; padding: 0 14px; font-family: '{FONT_MONO}';
                           font-size: 13px; letter-spacing: 2px; }}""")
        btn_admin.clicked.connect(self._ask_exit)
        top.addWidget(btn_admin)
        root.addLayout(top)
        root.addSpacing(18)
        root.addWidget(hairline())
        root.addStretch(1)

        # Body: editorial left column, prints on the right.
        body = QHBoxLayout()
        body.setSpacing(48)
        col = QVBoxLayout()
        col.setSpacing(0)
        kicker = QLabel("NO. 01 \u2014 PHOTOBOOTH")
        kicker.setStyleSheet(f"color: {acc}; {mono}")
        col.addWidget(kicker)
        col.addSpacing(18)
        title = QLabel("")
        title.setWordWrap(True)
        title.setStyleSheet(f"color: {ink}; font-size: 120px; font-weight: 700; "
                            f"font-family: '{FONT_DISPLAY}'; background: transparent;")
        self.home_title = title
        col.addWidget(title)
        col.addSpacing(14)
        tagline = QLabel("")
        tagline.setWordWrap(True)
        tagline.setMaximumWidth(760)
        tagline.setStyleSheet(f"color: {soft}; font-size: 26px; background: transparent;")
        self.home_tagline = tagline
        col.addWidget(tagline)
        col.addSpacing(44)
        self.btn_start = QPushButton("")
        self.btn_start.setFixedHeight(96)
        self.btn_start.setMinimumWidth(440)
        self.btn_start.setCursor(Qt.PointingHandCursor)
        self.btn_start.setStyleSheet(f"""
            QPushButton {{ background: {acc}; color: {COLORS['cream']}; border: 1px solid {COLORS['pink_dk']};
                           border-radius: 6px; font-size: 30px; font-weight: 700; padding: 0 48px;
                           text-align: left; }}
            QPushButton:pressed {{ background: {COLORS['pink_dk']}; margin-top: 1px; }}
            QPushButton:disabled {{ background: {COLORS['border']}; color: {soft}; border-color: {COLORS['border']}; }}""")
        self.btn_start.clicked.connect(self._goto_layout_picker)
        start_row = QHBoxLayout()
        start_row.setSpacing(16)
        start_row.addWidget(self.btn_start)
        self.btn_home_guide = QPushButton("Cara foto")
        self.btn_home_guide.setFixedHeight(96)
        self.btn_home_guide.setCursor(Qt.PointingHandCursor)
        self.btn_home_guide.setFocusPolicy(Qt.NoFocus)
        self.btn_home_guide.setStyleSheet(f"""
            QPushButton {{ background: transparent; color: {ink}; border: 1px solid {COLORS['lilac']};
                           border-radius: 6px; font-size: 26px; font-weight: 700; padding: 0 36px; }}
            QPushButton:pressed {{ background: {COLORS['pink_soft']}; }}""")
        self.btn_home_guide.clicked.connect(lambda: self._show_guide(None))
        start_row.addWidget(self.btn_home_guide)
        start_row.addStretch(1)
        col.addLayout(start_row)
        col.addSpacing(16)
        hint = QLabel("")
        hint.setStyleSheet(f"color: {soft}; {mono} font-size: 13px;")
        self.home_hint = hint
        col.addWidget(hint)
        body.addLayout(col, 3)
        body.addWidget(PolaroidCluster(), 2, Qt.AlignVCenter | Qt.AlignRight)
        root.addLayout(body)
        root.addStretch(1)

        # Footer: the three steps, and the paper counter.
        root.addWidget(hairline())
        root.addSpacing(14)
        foot = QHBoxLayout()
        foot.setSpacing(56)
        for num, text in (("01", "Pilih"), ("02", "Foto"), ("03", "Cetak")):
            lab = QLabel(f"{num}  {text.upper()}")
            lab.setStyleSheet(f"color: {soft}; {mono}")
            foot.addWidget(lab)
        foot.addStretch(1)
        self.media_label = QLabel("")
        self.media_label.hide()
        foot.addWidget(self.media_label)
        root.addLayout(foot)
        self._refresh_home_texts()
        self.stack.addWidget(screen)

    def _refresh_home_texts(self):
        ui = CONFIG.get("ui", {}) or {}
        self.home_eyebrow.setText(str(ui.get("studio_name", "")).upper())
        meta = [str(CONFIG.get(k, "") or "").strip().upper() for k in ("booth_name", "outlet")]
        meta.append(f"V{APP_VERSION}")
        self.home_meta.setText("  \u00b7  ".join(m for m in meta if m))
        self.home_title.setText(str(ui.get("app_title", "")))
        self.home_tagline.setText(str(ui.get("tagline", "")))
        self.btn_start.setText(str(ui.get("start_button", "")))
        extra = max(0, int(CONFIG.get("extra_shots", 0) or 0))
        hint_txt = "TAP UNTUK MULAI"
        if extra > 0:
            hint_txt += f"   \u00b7   +{extra} FOTO BONUS"
        self.home_hint.setText(hint_txt)

    @staticmethod
    def _set_label_pixmap(label, pix):
        label.setPixmap(pix)

    @staticmethod
    def _add_shadow(widget, blur=24, x_offset=0, y_offset=6, alpha=120):
        """No drop shadows: the paper look takes hierarchy from hairlines."""
        return

    def _resolve_default_layout(self):
        layouts = list(CONFIG.get("layouts", []))
        default_id = CONFIG.get("default_layout_id")
        if default_id:
            for L in layouts:
                if L.get("id") == default_id:
                    return L
        if layouts:
            return layouts[0]
        return {"id": "grid4", "name": "4 Foto", "poses": 4, "frame_dir": "frames"}

    def _build_layout_picker(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        self.layout_screen = screen
        eyebrow = QLabel("LANGKAH 1 DARI 2", screen)
        eyebrow.setAlignment(Qt.AlignCenter)
        eyebrow.setStyleSheet(f"""
            color: {COLORS['yellow']}; font-size: 16px; font-weight: 700;
            letter-spacing: 10px; background: transparent;
        """)
        self._lp_eyebrow = eyebrow
        title = QLabel("Pilih Layout", screen)
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(f"""
            color: {COLORS['ink']}; font-size: 56px; font-weight: 800;
            font-family: '{FONT_DISPLAY}'; background: transparent;
        """)
        self._lp_title = title
        sub = QLabel("Pilih ukuran kertas & jumlah foto sesuai sesi kamu", screen)
        sub.setAlignment(Qt.AlignCenter)
        sub.setStyleSheet(f"""
            color: {COLORS['ink_soft']}; font-size: 18px; font-weight: 500;
            background: transparent;
        """)
        self._lp_sub = sub
        self.lp_preview_container = QWidget(screen)
        self.lp_preview_container.setStyleSheet("background: transparent;")
        self.lp_preview = QLabel("", self.lp_preview_container)
        self.lp_preview.setAlignment(Qt.AlignCenter)
        self.lp_preview.setStyleSheet(f"background: transparent; border: none; color: {COLORS['ink_soft']}; font-size: 18px;")
        self._add_shadow(self.lp_preview, blur=40, y_offset=12, alpha=140)
        self.lp_caption = QLabel("", screen)
        self.lp_caption.setAlignment(Qt.AlignCenter)
        self.lp_caption.setStyleSheet(f"""
            color: {COLORS['ink']}; font-size: 22px; font-weight: 800;
            background: transparent;
        """)
        self.lp_caption_meta = QLabel("", screen)
        self.lp_caption_meta.setAlignment(Qt.AlignCenter)
        self.lp_caption_meta.setStyleSheet(f"""
            color: {COLORS['yellow']}; font-size: 14px; font-weight: 600;
            letter-spacing: 2px; background: transparent;
        """)
        self.layout_strip_scroll = QScrollArea(screen)
        self.layout_strip_scroll.setWidgetResizable(True)
        self.layout_strip_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.layout_strip_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.layout_strip_scroll.setStyleSheet(
            "QScrollArea { border: none; background: transparent; }"
            "QScrollBar:horizontal { height: 16px; background: #FFE1EC; border-radius: 8px; }"
            "QScrollBar::handle:horizontal { background: #FF9CC0; border-radius: 8px; min-width: 60px; }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }"
        )
        strip_host = QWidget()
        strip_host.setStyleSheet("background: transparent;")
        self.layout_strip = QHBoxLayout(strip_host)
        self.layout_strip.setContentsMargins(20, 8, 20, 8)
        self.layout_strip.setSpacing(16)
        self.layout_buttons = []
        self._lp_selected_layout = None
        self._coupon_choose = False      # a code without a layout: the customer picks one
        self._fill_layout_strip(self._sale_layouts())
        self.layout_strip_scroll.setWidget(strip_host)
        enable_touch_scroll(self.layout_strip_scroll)
        self.btn_layout_back = QPushButton("← KEMBALI", screen)
        self.btn_layout_back.setFixedHeight(64)
        self.btn_layout_back.setMinimumWidth(180)
        self.btn_layout_back.setCursor(Qt.PointingHandCursor)
        self.btn_layout_back.setStyleSheet(f"""
            QPushButton {{
                background: white; color: {COLORS['ink']};
                border: 2px solid {COLORS['pink_soft']};
                border-radius: 32px; font-size: 18px; font-weight: 800;
                padding: 0 24px;
            }}
            QPushButton:hover {{ background: {COLORS['pink_soft']}; }}
        """)
        self.btn_layout_back.clicked.connect(self._layout_back)
        self._add_shadow(self.btn_layout_back, blur=18, y_offset=4, alpha=110)
        self.btn_layout_next = QPushButton("LANJUT →", screen)
        self.btn_layout_next.setFixedHeight(64)
        self.btn_layout_next.setMinimumWidth(180)
        self.btn_layout_next.setCursor(Qt.PointingHandCursor)
        self.btn_layout_next.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {COLORS['pink']}, stop:1 {COLORS['lilac']}); color: white;
                border-radius: 32px; font-size: 18px; font-weight: 900;
                padding: 0 24px;
            }}
            QPushButton:hover {{ background: {COLORS['pink_dk']}; }}
        """)
        self.btn_layout_next.clicked.connect(self._confirm_layout_selection)
        self._add_shadow(self.btn_layout_next, blur=18, y_offset=4, alpha=110)
        self.stack.addWidget(screen)

    def _make_layout_card(self, layout_def):
        card = QPushButton()
        card.setCursor(Qt.PointingHandCursor)
        card.setFixedSize(QSize(170, 220))
        card.setStyleSheet(self._layout_card_style(selected=False))
        card.clicked.connect(partial(self._on_layout_card_clicked, layout_def, card))
        wrap = QVBoxLayout(card)
        wrap.setContentsMargins(10, 10, 10, 10)
        wrap.setSpacing(8)
        thumb = QLabel()
        thumb.setAlignment(Qt.AlignCenter)
        thumb.setFixedHeight(140)
        thumb.setStyleSheet("background: transparent; border: none;")
        frame_dir = BASE_DIR / layout_def.get("frame_dir", "frames")
        thumbnails = sorted(frame_dir.glob("*.png")) if frame_dir.exists() else []
        if thumbnails:
            pix = QPixmap(str(thumbnails[0])).scaled(150, 140, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            thumb.setPixmap(pix)
        else:
            thumb.setText("(no frame)")
            thumb.setStyleSheet("""
                color: #7A6488; background: #FFF0F5;
                border: 2px dashed #FFC2D8; border-radius: 10px; font-size: 12px;
            """)
        wrap.addWidget(thumb)
        name = QLabel(layout_def.get("name", layout_def.get("id", "Layout")))
        name.setAlignment(Qt.AlignCenter)
        name.setStyleSheet(f"color: {COLORS['ink']}; font-size: 12px; font-weight: 800; background: transparent;")
        name.setWordWrap(True)
        wrap.addWidget(name)
        price = _qris_price(layout_def) if PAYMENT_ENABLED else 0
        if price > 0:
            pl = QLabel(_rp(price))
            pl.setAlignment(Qt.AlignCenter)
            pl.setStyleSheet(f"color: {COLORS['pink_dk']}; font-size: 13px; font-weight: 900; "
                             f"background: transparent;")
            wrap.addWidget(pl)
        check = QLabel("✓", card)
        check.setAlignment(Qt.AlignCenter)
        check.setFixedSize(34, 34)
        check.setStyleSheet(f"""
            background: {COLORS['success']}; color: white; font-size: 20px;
            font-weight: 900; border-radius: 17px; border: 2px solid white;
        """)
        check.move(card.width() - 40, 6)
        check.hide()
        card.check_label = check
        return card

    @staticmethod
    def _layout_card_style(selected):
        if selected:
            return f"""
                QPushButton {{
                    background: white; border: 3px solid {COLORS['yellow']};
                    border-radius: 14px; padding: 0;
                }}
            """
        return """
            QPushButton {
                background: rgba(255,255,255,0.85); border: 3px solid transparent;
                border-radius: 18px; padding: 0;
            }
            QPushButton:hover { border-color: #FFC2D8; }
        """

    def _on_layout_card_clicked(self, layout_def, button):
        self._lp_selected_layout = layout_def
        for card, ldef in self.layout_buttons:
            sel = (ldef is layout_def)
            card.setStyleSheet(self._layout_card_style(selected=sel))
            check = getattr(card, "check_label", None)
            if check is not None:
                if sel:
                    check.move(card.width() - check.width() - 6, 6)
                    check.show()
                    check.raise_()
                else:
                    check.hide()
        self._render_lp_preview(layout_def)

    def _render_lp_preview(self, layout_def):
        frame_dir = BASE_DIR / layout_def.get("frame_dir", "frames")
        thumbs = sorted(frame_dir.glob("*.png")) if frame_dir.exists() else []
        cw = self.lp_preview_container.width()
        ch = self.lp_preview_container.height()
        if cw < 10 or ch < 10:
            return
        if thumbs:
            pix = QPixmap(str(thumbs[0]))
            if not pix.isNull():
                scaled = pix.scaled(cw, ch, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                self.lp_preview.setGeometry(
                    (cw - scaled.width()) // 2, (ch - scaled.height()) // 2,
                    scaled.width(), scaled.height())
                self.lp_preview.setPixmap(scaled)
            else:
                self.lp_preview.setGeometry(0, 0, cw, ch)
                self.lp_preview.setPixmap(QPixmap())
        else:
            self.lp_preview.setGeometry(0, 0, cw, ch)
            self.lp_preview.setText("(tidak ada contoh frame)")
        self.lp_caption.setText(layout_def.get("name", layout_def.get("id", "Layout")))
        meta_parts = []
        poses = layout_def.get("poses")
        if poses is not None:
            meta_parts.append(f"{poses} FOTO")
        if layout_def.get("paper"):
            meta_parts.append(layout_def["paper"].upper())
        self.lp_caption_meta.setText("  ·  ".join(meta_parts))

    def _fill_layout_strip(self, layouts):
        """Put these layouts in the picker's strip (if it doesn't show them already)."""
        layouts = list(layouts or [])
        if [l for _, l in self.layout_buttons] == layouts and self.layout_buttons:
            return
        while self.layout_strip.count():
            item = self.layout_strip.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self.layout_buttons = []
        self._lp_selected_layout = None
        self.layout_strip.addStretch()
        for layout_def in layouts:
            card = self._make_layout_card(layout_def)
            self.layout_strip.addWidget(card)
            self.layout_buttons.append((card, layout_def))
        self.layout_strip.addStretch()

    def _layout_back(self):
        if getattr(self, "_coupon_choose", False):    # back to typing the code
            self._coupon_choose = False
            self._coupon = None
            self._goto_coupon_input()
            return
        self.stack.setCurrentIndex(self.SCREEN_HOME)

    def _confirm_layout_selection(self):
        chosen = self._lp_selected_layout
        if chosen is None:
            shown = [l for _, l in self.layout_buttons]
            chosen = shown[0] if shown else self.current_layout
        if getattr(self, "_coupon_choose", False):
            self._coupon_layout_chosen(chosen)
            return
        self._pick_layout(chosen)

    def _fit_lp_layout(self):
        if not hasattr(self, "layout_screen") or self.layout_screen is None:
            return
        sw = self.layout_screen.width()
        sh = self.layout_screen.height()
        if sw < 10 or sh < 10:
            return
        if sh < 900:
            self._lp_eyebrow.setGeometry(0, 16, sw, 18)
            self._lp_title.setGeometry(0, 36, sw, 52)
            self._lp_title.setStyleSheet(f"color: {COLORS['ink']}; font-size: 38px; font-weight: 800; font-family: '{FONT_DISPLAY}'; background: transparent;")
            self._lp_sub.setGeometry(0, 96, sw, 22)
            self._lp_sub.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 14px; font-weight: 500; background: transparent;")
        else:
            self._lp_eyebrow.setGeometry(0, 36, sw, 24)
            self._lp_title.setGeometry(0, 70, sw, 72)
            self._lp_sub.setGeometry(0, 152, sw, 28)
        short_screen = sh < 900
        nav_h = 56 if short_screen else 64
        bottom_pad = 16 if short_screen else 24
        strip_h = 180 if short_screen else 220
        nav_strip_gap = 8 if short_screen else 12
        cap_h_main = 26 if short_screen else 30
        cap_h_meta = 18 if short_screen else 20
        cap_gap = 2 if short_screen else 4
        cap_strip_gap = 8 if short_screen else 14
        nav_y = sh - nav_h - bottom_pad
        strip_y = nav_y - strip_h - nav_strip_gap
        cap_meta_y = strip_y - cap_h_meta - cap_strip_gap
        cap_main_y = cap_meta_y - cap_h_main - cap_gap
        self.btn_layout_back.setFixedHeight(nav_h)
        self.btn_layout_next.setFixedHeight(nav_h)
        self.btn_layout_back.move(sw // 2 - self.btn_layout_back.width() - 16,
            nav_y + (nav_h - self.btn_layout_back.height()) // 2)
        self.btn_layout_next.move(sw // 2 + 16,
            nav_y + (nav_h - self.btn_layout_next.height()) // 2)
        self.btn_layout_back.raise_()
        self.btn_layout_next.raise_()
        self.layout_strip_scroll.setGeometry(40, strip_y, sw - 80, strip_h)
        target_card_h = strip_h - 22
        for card, _ldef in self.layout_buttons:
            if card.height() != target_card_h:
                card.setFixedSize(QSize(140 if short_screen else 170, target_card_h))
                if hasattr(card, "check_label"):
                    card.check_label.move(card.width() - 40, 6)
        self.lp_caption.setGeometry(0, cap_main_y, sw, cap_h_main)
        self.lp_caption_meta.setGeometry(0, cap_meta_y, sw, cap_h_meta)
        top_y = 170 if short_screen else 200
        avail_h = cap_main_y - top_y - 16
        avail_w = int(sw * 0.6)
        pc_x = (sw - avail_w) // 2
        pc_y = top_y
        pc_w = avail_w
        pc_h = max(60, avail_h)
        self.lp_preview_container.setGeometry(pc_x, pc_y, pc_w, pc_h)
        chosen = self._lp_selected_layout
        sale = [l for _, l in self.layout_buttons]
        if chosen is None and sale:
            chosen = self.current_layout if self.current_layout in sale else sale[0]
            self._on_layout_card_clicked(chosen, self.layout_buttons[
                next((i for i, (_, l) in enumerate(self.layout_buttons) if l is chosen), 0)
            ][0])
        elif chosen is not None:
            self._render_lp_preview(chosen)

    def _sale_layouts(self):
        """Packages the customer can buy on this machine (BigRoom etc. only via the cashier)."""
        return [lay for lay in self.layouts or [] if sold_at_booth(lay)]

    def _goto_layout_picker(self):
        if coupon_mode():
            self._goto_coupon_input()
            return
        sale = self._sale_layouts()
        if not sale:
            if self.layouts:                      # only cashier packages on this machine
                LOG.warning("[PRODUCTS] no package is sold at the machine (all cashier-only)")
                self._show_popup(self.stack.widget(self.SCREEN_HOME), "Beli di kasir ya, Kak",
                                 "Paket ini dibeli di kasir. Setelah bayar, masukkan kodenya di mesin.")
                return
            self._pick_layout(self.current_layout)
            return
        if len(sale) == 1:
            self._pick_layout(sale[0])
            return
        self._coupon_choose = False
        self._fill_layout_strip(sale)
        self.stack.setCurrentIndex(self.SCREEN_LAYOUTS)
        QTimer.singleShot(0, self._fit_lp_layout)

    def _apply_layout(self, layout_def):
        self.current_layout    = layout_def
        self.shots_per_session = max(1, int(layout_def.get("poses", 4)))
        global FRAME_DIR
        new_frame_dir = BASE_DIR / layout_def.get("frame_dir", "frames")
        if new_frame_dir.exists():
            FRAME_DIR = new_frame_dir
        self._load_frames()
        self._detect_layout_slot_aspects()

    def _pick_layout(self, layout_def):
        self._coupon = None
        self._apply_layout(layout_def)
        # Layout -> contact form -> payment / code -> saved online -> photos.
        self._customer = {}
        self._promo = None
        if (CONFIG.get("customer_form", {}) or {}).get("enabled", True):
            self._goto_contact_form()
        else:
            self._access_gate()

    def _access_gate(self):
        """Payment (QRIS), 9-digit code or free start for the chosen layout."""
        layout_def = self.current_layout or {}
        ac = CONFIG.get("access_code", {}) or {}
        mode = str(ac.get("mode", "free")).lower()
        promo = getattr(self, "_promo", None)
        if PAYMENT_ENABLED and _qris_price(layout_def) > 0:
            self._session_access_code = None
            if _qris_price(layout_def) - promo_discount(promo, _qris_price(layout_def)) > 0:
                self._goto_payment(layout_def)
            else:
                self._payment_info = None        # promo covers the whole package
                self._access_done()
        elif promo:
            self._session_access_code = None
            self._access_done()
        elif mode == "paid":
            self._goto_code_input()
        else:
            self._session_access_code = None
            self._access_done()

    def _access_done(self):
        """Paid (or code / free): save the session online now, then the photos."""
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        event_name = ((_load_gdrive_config().get("event_name") or "Session")
                      .strip().replace(" ", "-"))
        self._session_id = f"{event_name}-{ts}-{random.randint(0, 0xFFFF):04x}"
        if not getattr(self, "_coupon", None):      # a coupon's order is already online
            try:
                queue_session_upload(self._session_db_record("paid"))
            except Exception as e:
                LOG.error(f"[DB] session record failed: {e}")
        self._start_session()

    def _charges_on(self):
        """Bonus photos / extra prints are paid with QRIS (not with a coupon:
        the customer gets exactly what the website order says)."""
        return PAYMENT_ENABLED and not getattr(self, "_coupon", None)

    def _detect_layout_slot_aspects(self):
        N = self.shots_per_session
        default_aspect = 3 / 4
        self.pose_aspects = [default_aspect] * N
        if not self.frame_paths:
            return
        first_frame = self.frame_paths[0]
        try:
            overlay = Image.open(first_frame).convert("RGBA")
        except Exception:
            return
        slot_to_pose = self._slot_to_pose_mapping()
        slot_count = len(slot_to_pose) if slot_to_pose else N
        rects = self._detect_slot_rects(overlay, target_count=slot_count, path=first_frame)
        if rects is None:
            return
        for pose_idx in range(N):
            slot_idx_for_pose = pose_idx
            if slot_to_pose:
                matches = [si for si, pi in enumerate(slot_to_pose) if pi == pose_idx]
                if matches:
                    slot_idx_for_pose = matches[0]
            if 0 <= slot_idx_for_pose < len(rects):
                _, _, sw, sh = rects[slot_idx_for_pose]
                if sw > 0 and sh > 0:
                    self.pose_aspects[pose_idx] = sw / sh

    def _build_capture_screen(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        self.capture_screen = screen
        top_bar = QWidget(screen)
        top_bar.setStyleSheet("background: transparent;")
        self._top_bar_widget = top_bar
        tb_l = QHBoxLayout(top_bar)
        tb_l.setContentsMargins(40, 20, 40, 0)
        tb_l.setSpacing(0)
        rec_pill = QWidget()
        rec_pill.setStyleSheet("background: transparent;")
        rec_l = QHBoxLayout(rec_pill)
        rec_l.setContentsMargins(0, 0, 0, 0)
        rec_l.setSpacing(8)
        self.rec_dot = QLabel()
        self.rec_dot.setFixedSize(20, 20)
        self.rec_dot.setStyleSheet(f"background: {COLORS['danger']}; border-radius: 10px;")
        rec_lbl = QLabel("REC")
        rec_lbl.setStyleSheet(f"color: {COLORS['ink']}; font-size: 22px; font-weight: 800; background: transparent;")
        rec_l.addWidget(self.rec_dot)
        rec_l.addWidget(rec_lbl)
        tb_l.addWidget(rec_pill, 0, Qt.AlignLeft)
        tb_l.addStretch()
        self.flash_icon = QLabel()
        self.flash_icon.setFixedSize(48, 48)
        self.flash_icon.setStyleSheet("background: white; border-radius: 24px;")
        self.flash_icon.hide()
        tb_l.addWidget(self.flash_icon, 0, Qt.AlignRight)
        self._rec_blink_timer = QTimer(self)
        self._rec_blink_timer.setInterval(600)
        self._rec_blink_timer.timeout.connect(self._toggle_rec_blink)
        self._rec_visible = True
        # Before the first shot: live view, pick a sticker, then MULAI FOTO.
        self.ready_panel = QWidget(screen)
        self.ready_panel.setAttribute(Qt.WA_StyledBackground, True)
        self.ready_panel.setObjectName("readyPanel")
        self.ready_panel.setStyleSheet(f"#readyPanel {{ background: {COLORS['card']}; "
                                       f"border: 1px solid {COLORS['border']}; border-radius: 6px; }}")
        outer = QHBoxLayout(self.ready_panel)
        outer.setContentsMargins(24, 14, 24, 14)
        outer.setSpacing(20)
        # Remote HP: QR to open the phone remote (hidden otherwise).
        self.ready_qr = QLabel()
        self.ready_qr.setFixedSize(156, 156)
        self.ready_qr.setAlignment(Qt.AlignCenter)
        self.ready_qr.setStyleSheet("background: white; border: none;")
        self.ready_qr.hide()
        outer.addWidget(self.ready_qr, 0, Qt.AlignVCenter)
        rp = QVBoxLayout()
        rp.setContentsMargins(0, 0, 0, 0)
        rp.setSpacing(10)
        outer.addLayout(rp, 1)
        self.ready_hint = QLabel("Pilih sticker di samping, lalu tekan MULAI FOTO kalau sudah siap")
        self.ready_hint.setAlignment(Qt.AlignCenter)
        self.ready_hint.setWordWrap(True)
        self.ready_hint.setStyleSheet(f"color: {COLORS['ink']}; font-size: 20px; font-weight: 700; "
                                      f"background: transparent; border: none;")
        rp.addWidget(self.ready_hint)
        rrow = QHBoxLayout()
        rrow.setSpacing(16)
        rrow.addStretch(1)
        self.btn_ready_cancel = QPushButton("Batal")
        self.btn_ready_cancel.setFixedSize(180, 72)
        self.btn_ready_cancel.setCursor(Qt.PointingHandCursor)
        self.btn_ready_cancel.setFocusPolicy(Qt.NoFocus)
        self.btn_ready_cancel.setStyleSheet(f"""
            QPushButton {{ background: {COLORS['card']}; color: {COLORS['ink']};
                           border: 1px solid {COLORS['border']}; border-radius: 6px;
                           font-size: 22px; font-weight: 800; }}""")
        self.btn_ready_cancel.clicked.connect(self._ready_cancel)
        rrow.addWidget(self.btn_ready_cancel)
        self.btn_ready_start = QPushButton("MULAI FOTO")
        self.btn_ready_start.setFixedSize(360, 72)
        self.btn_ready_start.setCursor(Qt.PointingHandCursor)
        self.btn_ready_start.setFocusPolicy(Qt.NoFocus)
        self.btn_ready_start.setStyleSheet(f"""
            QPushButton {{ background: {COLORS['pink']}; color: white; border: 1px solid {COLORS['pink_dk']};
                           border-radius: 6px; font-size: 30px; font-weight: 800; }}
            QPushButton:disabled {{ background: {COLORS['pink_soft']}; color: {COLORS['ink_soft']}; }}""")
        self.btn_ready_start.clicked.connect(self._ready_start)
        rrow.addWidget(self.btn_ready_start)
        rrow.addStretch(1)
        rp.addLayout(rrow)
        self.ready_timer_lbl = QLabel("")
        self.ready_timer_lbl.setAlignment(Qt.AlignCenter)
        self.ready_timer_lbl.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 18px; font-weight: 700; "
                                           f"background: transparent; border: none;")
        rp.addWidget(self.ready_timer_lbl)
        self.ready_panel.hide()
        self._ready_mode = False
        self._ready_job = None
        self._ready_left = 0
        self._ready_tick = QTimer(self)
        self._ready_tick.setInterval(1000)
        self._ready_tick.timeout.connect(self._ready_tick_fn)
        # Face stickers, tap to try them on live (right of the camera view).
        self.cap_sticker_bar = QWidget(screen)
        self.cap_sticker_bar.setAttribute(Qt.WA_StyledBackground, True)
        self.cap_sticker_bar.setStyleSheet("background: transparent;")
        cap_col = QVBoxLayout(self.cap_sticker_bar)
        cap_col.setContentsMargins(0, 0, 0, 0)
        cap_col.setSpacing(8)
        cap_title = QLabel("STICKER")
        cap_title.setAlignment(Qt.AlignCenter)
        cap_title.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 14px; font-weight: 800; "
                                f"letter-spacing: 3px; background: transparent;")
        cap_col.addWidget(cap_title)
        # Two pages: face stickers and foto bareng (co-star PNG), switched by two tabs.
        tab_row = QHBoxLayout()
        tab_row.setSpacing(6)
        self._side_tabs = {}
        for key, text in (("sticker", "Sticker"), ("bareng", "Foto Bareng")):
            t = QPushButton(text)
            t.setCheckable(True)
            t.setFocusPolicy(Qt.NoFocus)
            t.setCursor(Qt.PointingHandCursor)
            t.setFixedHeight(38)
            t.setMinimumWidth(10)
            t.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            t.setStyleSheet(f"""
                QPushButton {{ background: {COLORS['card']}; color: {COLORS['ink']};
                               border: 1px solid {COLORS['border']}; border-radius: 19px;
                               font-size: 14px; font-weight: 800; }}
                QPushButton:checked {{ background: {COLORS['ink']}; color: white;
                                       border: 1px solid {COLORS['ink']}; }}""")
            t.clicked.connect(partial(self._show_side_tab, key))
            tab_row.addWidget(t, 1)
            self._side_tabs[key] = t
        self._side_tab_row = QWidget(self.cap_sticker_bar)
        self._side_tab_row.setStyleSheet("background: transparent;")
        self._side_tab_row.setLayout(tab_row)
        tab_row.setContentsMargins(0, 0, 0, 0)
        cap_col.addWidget(self._side_tab_row)
        self._side_pages = QStackedWidget(self.cap_sticker_bar)
        self._side_pages.setStyleSheet("background: transparent;")
        pages = {}
        for key in ("sticker", "bareng"):
            pg = QWidget()
            pg.setStyleSheet("background: transparent;")
            pl = QVBoxLayout(pg)
            pl.setContentsMargins(0, 0, 0, 0)
            pl.setSpacing(8)
            self._side_pages.addWidget(pg)
            pages[key] = (pg, pl)
        cap_col.addWidget(self._side_pages, 1)
        self._cap_picker = self._sticker_picker(pages["sticker"][0], pages["sticker"][1], icon=56, btn_w=96,
                                                btn_h=96, cols=2, scroll=True)
        self._cap_sticker_btns = self._cap_picker["btns"]
        self._fb_picker = self._sticker_picker(pages["bareng"][0], pages["bareng"][1], icon=62, btn_w=96,
                                               btn_h=96, cols=2, scroll=True, items=self._fb_items(),
                                               on_pick=self._pick_costar)
        self._fb_btns = self._fb_picker["btns"]
        self._cap_title = cap_title
        self._sync_side_tabs()
        self.cap_sticker_bar.setVisible(_side_panel_on())
        self.preview_container = QWidget(screen)
        self.preview_container.setStyleSheet("background: transparent;")
        self.preview_label = QLabel("", self.preview_container)
        self.preview_label.setAlignment(Qt.AlignCenter)
        self._preview_style_live  = "background: #241A2C; border: 10px solid white; border-radius: 32px;"
        self._preview_style_final = "background: transparent; border: none; border-radius: 0px;"
        self.preview_label.setStyleSheet(self._preview_style_live)
        self._add_shadow(self.preview_label, blur=40, y_offset=12, alpha=140)
        self.countdown_label = QLabel(self.preview_container)
        self.countdown_label.setAlignment(Qt.AlignCenter)
        self.countdown_label.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.countdown_label.setStyleSheet(f"color: white; background: transparent; font-weight: 700; "
                                           f"font-family: '{FONT_MONO}';")
        self.countdown_label.hide()
        # No card behind the number: a soft dark shadow keeps it readable on a light backdrop.
        cd_shadow = QGraphicsDropShadowEffect(self.countdown_label)
        cd_shadow.setBlurRadius(42)
        cd_shadow.setOffset(0, 4)
        cd_shadow.setColor(QColor(26, 25, 24, 215))
        self.countdown_label.setGraphicsEffect(cd_shadow)
        self.ready_banner = QLabel("Siap-siap ya!", self.preview_container)
        self.ready_banner.setAlignment(Qt.AlignCenter)
        self.ready_banner.setStyleSheet(f"""
            background: white; color: {COLORS['ink']}; border: 3px solid {COLORS['pink_soft']};
            font-size: 22px; font-weight: 800; border-radius: 22px; padding: 8px 24px;
        """)
        self.ready_banner.hide()
        self._add_shadow(self.ready_banner, blur=20, y_offset=4, alpha=120)
        self.cap_thumbs_title = QLabel("FOTO KAMU", screen)
        self.cap_thumbs_title.setStyleSheet(f"color: {COLORS['ink']}; background: transparent; "
                                            f"font-size: 15px; font-weight: 800; letter-spacing: 1px;")
        self.slot_widgets = []
        for i in range(MAX_SLOTS):
            slot = QLabel(screen)
            slot.setStyleSheet("""
                background: rgba(255, 255, 255, 0.85);
                border: 3px dashed #FFB3CD;
                border-radius: 14px;
            """)
            slot.setAlignment(Qt.AlignCenter)
            ph = QLabel(f"{i+1}", slot)
            ph.setAlignment(Qt.AlignCenter)
            ph.setStyleSheet(f"""
                color: {COLORS['pink']};
                font-size: 30px; font-weight: 800;
                font-family: '{FONT_DISPLAY}'; background: transparent;
            """)
            slot.placeholder_text = ph
            slot.image_label = None
            self._add_shadow(slot, blur=18, y_offset=4, alpha=80)
            self.slot_widgets.append(slot)
        self.progress_pill = QWidget(screen)
        self.progress_pill.setStyleSheet("background: white; border-radius: 30px;")
        self._add_shadow(self.progress_pill, blur=24, y_offset=6, alpha=130)
        pp_l = QHBoxLayout(self.progress_pill)
        pp_l.setContentsMargins(28, 14, 28, 14)
        pp_l.setSpacing(14)
        self.progress_text = QLabel("Foto 1 / 4")
        self.progress_text.setStyleSheet(f"color: {COLORS['ink']}; font-size: 20px; font-weight: 800; background: transparent;")
        pp_l.addWidget(self.progress_text)
        self.progress_dots = []
        for _ in range(MAX_SLOTS):
            dot = QLabel()
            dot.setFixedSize(20, 20)
            dot.setStyleSheet(f"background: {COLORS['border']}; border-radius: 10px;")
            self.progress_dots.append(dot)
            pp_l.addWidget(dot)
        self.review_widget = QWidget(screen)
        self.review_widget.setStyleSheet("background: transparent;")
        rv_outer = QVBoxLayout(self.review_widget)
        rv_outer.setContentsMargins(0, 0, 0, 0)
        rv_outer.setSpacing(10)
        rv_btn_row = QWidget(self.review_widget)
        rv_btn_row.setStyleSheet("background: transparent;")
        rv_l = QHBoxLayout(rv_btn_row)
        rv_l.setContentsMargins(0, 0, 0, 0)
        rv_l.setSpacing(24)
        rv_l.addStretch()
        self.btn_retake = QPushButton("Retry (2)")
        self.btn_next   = QPushButton("Next")
        for btn in (self.btn_retake, self.btn_next):
            btn.setFixedSize(220, 80)
            btn.setCursor(Qt.PointingHandCursor)
        self._style_retake_button(enabled=True, remaining=2)
        self.btn_next.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {COLORS['pink']}, stop:1 {COLORS['lilac']});
                color: white; border: 3px solid white;
                border-radius: 28px; font-size: 24px; font-weight: 800;
            }}
            QPushButton:hover {{ background: {COLORS['pink_dk']}; }}
        """)
        self.btn_retake.clicked.connect(self._retake_photo)
        self.btn_next.clicked.connect(self._next_photo)
        self._add_shadow(self.btn_retake, blur=20, y_offset=4, alpha=110)
        self._add_shadow(self.btn_next, blur=20, y_offset=4, alpha=110)
        rv_l.addWidget(self.btn_retake)
        rv_l.addWidget(self.btn_next)
        rv_l.addStretch()
        rv_outer.addWidget(rv_btn_row)
        self.review_widget.hide()
        self.stack.addWidget(screen)

    def _toggle_rec_blink(self):
        self._rec_visible = not self._rec_visible
        bg = COLORS['danger'] if self._rec_visible else "transparent"
        self.rec_dot.setStyleSheet(f"background: {bg}; border-radius: 10px;")

    def _style_retake_button(self, enabled, remaining):
        if enabled:
            self.btn_retake.setEnabled(True)
            self.btn_retake.setText(f"Retry ({remaining})")
            self.btn_retake.setStyleSheet(f"""
                QPushButton {{
                    background: {COLORS['lilac']}; color: white; border: 3px solid white;
                    border-radius: 28px; font-size: 24px; font-weight: 800;
                }}
                QPushButton:hover {{ background: {COLORS['lilac_dk']}; }}
            """)
        else:
            self.btn_retake.setEnabled(False)
            self.btn_retake.setText("Retry (0)")
            self.btn_retake.setStyleSheet("""
                QPushButton {
                    background: #EFE3EA; color: #C4B2C0;
                    border-radius: 24px; font-size: 24px; font-weight: 800;
                }
            """)

    def _build_frame_picker(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        self.frames_screen = screen
        title = QLabel("Pilih Frame", screen)
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(f"color: {COLORS['ink']}; font-size: 48px; font-weight: 800; font-family: '{FONT_DISPLAY}'; background: transparent;")
        self._fp_title = title
        sub = QLabel("Pilih desain yang paling cocok untuk momen kamu", screen)
        sub.setAlignment(Qt.AlignCenter)
        sub.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 20px; font-weight: 500; background: transparent;")
        self._fp_sub = sub
        # Left column: every picked photo, frame slots first then spares.
        # Tap one then another to swap them (re-orders the frame).
        self.fp_slot_hint = QLabel("Ketuk 2 foto untuk tukar posisi", screen)
        self.fp_slot_hint.setAlignment(Qt.AlignCenter)
        self.fp_slot_hint.setStyleSheet(
            f"color: {COLORS['ink_soft']}; font-size: 15px; font-weight: 700; background: transparent;")
        self.fp_slot_scroll = QScrollArea(screen)
        self.fp_slot_scroll.setWidgetResizable(False)
        self.fp_slot_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.fp_slot_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.fp_slot_scroll.setStyleSheet(
            "QScrollArea { border: none; background: transparent; }"
            "QScrollArea > QWidget > QWidget { background: transparent; }"
            "QScrollBar:vertical { width: 8px; background: #FFE1EC; border-radius: 4px; }"
            "QScrollBar::handle:vertical { background: #FF9CC0; border-radius: 4px; min-height: 30px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
        )
        self.fp_slot_host = QWidget()
        self.fp_slot_host.setStyleSheet("background: transparent;")
        self.fp_slot_scroll.setWidget(self.fp_slot_host)
        enable_touch_scroll(self.fp_slot_scroll)
        self.fp_slot_widgets = []
        self._ensure_fp_slots(MAX_SLOTS)
        self.fp_preview_container = QWidget(screen)
        self.fp_preview_container.setStyleSheet("background: transparent;")
        self.fp_preview = QLabel("", self.fp_preview_container)
        self.fp_preview.setAlignment(Qt.AlignCenter)
        self.fp_preview.setStyleSheet("background: transparent; border: none;")
        self._add_shadow(self.fp_preview, blur=40, y_offset=12, alpha=140)
        self.frame_strip_scroll = QScrollArea(screen)
        self.frame_strip_scroll.setWidgetResizable(True)
        self.frame_strip_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.frame_strip_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.frame_strip_scroll.setStyleSheet(
            "QScrollArea { border: none; background: transparent; }"
            "QScrollBar:horizontal { height: 16px; background: #FFE1EC; border-radius: 8px; }"
            "QScrollBar::handle:horizontal { background: #FF9CC0; border-radius: 8px; min-width: 60px; }"
            "QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }"
        )
        self.frame_strip_host = QWidget()
        self.frame_strip_host.setStyleSheet("background: transparent;")
        self.frame_strip = QHBoxLayout(self.frame_strip_host)
        self.frame_strip.setContentsMargins(8, 8, 8, 8)
        self.frame_strip.setSpacing(14)
        self.frame_strip.addStretch()
        self.frame_strip_scroll.setWidget(self.frame_strip_host)
        enable_touch_scroll(self.frame_strip_scroll)
        self.btn_back_picker = QPushButton("← KEMBALI", screen)
        self.btn_back_picker.setFixedHeight(64)
        self.btn_back_picker.setMinimumWidth(180)
        self.btn_back_picker.setCursor(Qt.PointingHandCursor)
        self.btn_back_picker.setStyleSheet(f"""
            QPushButton {{
                background: white; color: {COLORS['ink']};
                border: 2px solid {COLORS['pink_soft']};
                border-radius: 32px; font-size: 18px; font-weight: 800;
                padding: 0 24px;
            }}
            QPushButton:hover {{ background: {COLORS['pink_soft']}; }}
        """)
        self.btn_back_picker.clicked.connect(self._reset_to_home)
        self._add_shadow(self.btn_back_picker, blur=18, y_offset=4, alpha=110)
        self.btn_continue = QPushButton("LANJUT →", screen)
        self.btn_continue.setFixedHeight(64)
        self.btn_continue.setMinimumWidth(180)
        self.btn_continue.setCursor(Qt.PointingHandCursor)
        self.btn_continue.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {COLORS['pink']}, stop:1 {COLORS['lilac']}); color: white;
                border-radius: 32px; font-size: 18px; font-weight: 900;
                padding: 0 24px;
            }}
            QPushButton:hover {{ background: {COLORS['pink_dk']}; }}
        """)
        self.btn_continue.clicked.connect(self._goto_print)
        self._add_shadow(self.btn_continue, blur=18, y_offset=4, alpha=110)
        self.filter_panel_scroll = QScrollArea(screen)
        self.filter_panel_scroll.setWidgetResizable(True)
        self.filter_panel_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.filter_panel_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.filter_panel_scroll.setStyleSheet(
            "QScrollArea { border: none; background: transparent; }"
            "QScrollBar:vertical { width: 14px; background: #FFE1EC; border-radius: 7px; }"
            "QScrollBar::handle:vertical { background: #FF9CC0; border-radius: 7px; min-height: 40px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
        )
        self.filter_panel_host = QWidget()
        self.filter_panel_host.setStyleSheet("background: transparent;")
        self.filter_panel_layout = QVBoxLayout(self.filter_panel_host)
        self.filter_panel_layout.setContentsMargins(8, 8, 8, 8)
        self.filter_panel_layout.setSpacing(10)
        self.filter_panel_title = QLabel("FILTER")
        self.filter_panel_title.setStyleSheet("color: #7A6488; font-size: 13px; font-weight: 800; letter-spacing: 3px; background: transparent; padding: 4px 4px 0 4px;")
        self.filter_panel_layout.addWidget(self.filter_panel_title)
        self.filter_cards = {}
        for fid in FILTER_IDS:
            label = FILTER_LABELS.get(fid, fid)
            btn = QPushButton(label.replace("&", "&&"))  # '&' = mnemonic in Qt
            btn.setFixedHeight(54)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setCheckable(True)
            self._style_filter_card(btn, selected=(fid == "none"))
            btn.clicked.connect(lambda _=False, f=fid: self._set_filter(f))
            self.filter_panel_layout.addWidget(btn)
            self.filter_cards[fid] = btn
        self.fp_sticker_box = QWidget()
        self.fp_sticker_box.setStyleSheet("background: transparent;")
        sb = QGridLayout(self.fp_sticker_box)
        sb.setContentsMargins(0, 14, 0, 0)
        sb.setSpacing(8)
        st_title = QLabel("TAMBAH STICKER")
        st_title.setStyleSheet("color: #7A6488; font-size: 18px; font-weight: 800; letter-spacing: 3px; "
                               "background: transparent; padding: 4px 4px 0px 4px;")
        sb.addWidget(st_title, 0, 0, 1, 3)
        st_hint = QLabel("Ketuk untuk menambah, geser di frame")
        st_hint.setWordWrap(True)
        st_hint.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 13px; font-weight: 600; "
                              f"background: transparent; padding: 0px 4px 6px 4px;")
        sb.addWidget(st_hint, 1, 0, 1, 3)
        fp_col = QVBoxLayout()
        fp_col.setContentsMargins(0, 0, 0, 0)
        fp_col.setSpacing(8)
        sb.addLayout(fp_col, 2, 0, 1, 3)
        # Tools for the sticker selected on the preview.
        tools = QWidget()
        tools.setStyleSheet("background: transparent;")
        tl = QHBoxLayout(tools)
        tl.setContentsMargins(0, 0, 0, 0)
        tl.setSpacing(6)
        self._deco_tool_btns = []
        for text, fn in (("\u2212", partial(self._deco_scale, 1 / 1.2)), ("+", partial(self._deco_scale, 1.2)),
                         ("Putar", self._deco_rotate), ("Hapus", self._deco_delete)):
            b = QPushButton(text)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setFixedHeight(44)
            b.setMinimumWidth(10)
            b.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
            b.setStyleSheet(f"""
                QPushButton {{ background: {COLORS['card']}; color: {COLORS['ink']};
                               border: 1px solid {COLORS['border']}; border-radius: 6px;
                               font-size: {22 if len(text) == 1 else 14}px; font-weight: 800; }}
                QPushButton:disabled {{ color: {COLORS['border']}; }}""")
            b.clicked.connect(fn)
            tl.addWidget(b, 1)
            self._deco_tool_btns.append(b)
        fp_col.addWidget(tools)
        self._deco_picker = self._sticker_picker(self.fp_sticker_box, fp_col, icon=50, btn_w=80,
                                                 btn_h=72, cols=3, scroll=False, items=self._deco_items(),
                                                 on_pick=self._add_deco, none_label=None, checkable=False)
        sb.setContentsMargins(0, 0, 0, 14)
        self.filter_panel_layout.insertWidget(0, self.fp_sticker_box)   # stickers first, then filters
        self.fp_sticker_box.setVisible(_stickers_on())
        self.filter_panel_layout.addStretch(1)
        self.filter_panel_scroll.setWidget(self.filter_panel_host)
        enable_touch_scroll(self.filter_panel_scroll)
        # ---- Extra print stepper (free, 0..printing.max_extra_prints) ----
        self.extra_card = QWidget(screen)
        self.extra_card.setObjectName("extraCard")
        self.extra_card.setAttribute(Qt.WA_StyledBackground, True)
        self.extra_card.setStyleSheet(f"""
            #extraCard {{ background: white; border: 2px solid {COLORS['pink_soft']};
                          border-radius: 22px; }}
        """)
        self._add_shadow(self.extra_card, blur=22, y_offset=6, alpha=90)
        ec = QVBoxLayout(self.extra_card)
        ec.setContentsMargins(16, 12, 16, 12)
        ec.setSpacing(6)
        ec_title = QLabel("CETAK TAMBAHAN")
        ec_title.setAlignment(Qt.AlignCenter)
        ec_title.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 13px; font-weight: 800; "
                               f"letter-spacing: 3px; background: transparent; border: none;")
        ec.addWidget(ec_title)
        ec_row = QHBoxLayout()
        ec_row.setSpacing(12)
        self.btn_extra_minus = QPushButton("\u2212")
        self.btn_extra_plus = QPushButton("+")
        for b in (self.btn_extra_minus, self.btn_extra_plus):
            b.setFixedSize(56, 56)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(f"""
                QPushButton {{ background: {COLORS['pink_soft']}; color: {COLORS['pink_dk']};
                               border-radius: 28px; font-size: 30px; font-weight: 900; border: none; }}
                QPushButton:hover {{ background: {COLORS['pink']}; color: white; }}
                QPushButton:disabled {{ background: #F4ECF0; color: #D9C9D3; }}
            """)
        self.extra_value = QLabel("0")
        self.extra_value.setAlignment(Qt.AlignCenter)
        self.extra_value.setStyleSheet(f"color: {COLORS['ink']}; font-size: 40px; font-weight: 700; "
                                       f"font-family: '{FONT_MONO}'; background: transparent; border: none;")
        ec_row.addWidget(self.btn_extra_minus)
        ec_row.addWidget(self.extra_value, 1)
        ec_row.addWidget(self.btn_extra_plus)
        ec.addLayout(ec_row)
        self.extra_hint = QLabel("")
        self.extra_hint.setAlignment(Qt.AlignCenter)
        self.extra_hint.setWordWrap(True)
        self.extra_hint.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 14px; font-weight: 600; "
                                      f"background: transparent; border: none;")
        ec.addWidget(self.extra_hint)
        self.btn_extra_minus.clicked.connect(partial(self._change_extra_prints, -1))
        self.btn_extra_plus.clicked.connect(partial(self._change_extra_prints, 1))
        self.extra_card.hide()
        # Customer choice: individual photos (soft files) get the filter too?
        self.chk_indiv_fx = QCheckBox("Efek di foto satuan", screen)
        self.chk_indiv_fx.setCursor(Qt.PointingHandCursor)
        self.chk_indiv_fx.setAttribute(Qt.WA_StyledBackground, True)
        self.chk_indiv_fx.setStyleSheet(f"""
            QCheckBox {{ background: white; border: 2px solid {COLORS['pink_soft']};
                         border-radius: 18px; padding: 0 14px; color: {COLORS['ink']};
                         font-size: 16px; font-weight: 800; spacing: 12px; }}
            QCheckBox::indicator {{ width: 28px; height: 28px; border-radius: 8px;
                                    border: 2px solid {COLORS['pink']}; background: white; }}
            QCheckBox::indicator:checked {{ background: {COLORS['pink']}; }}
        """)
        self._add_shadow(self.chk_indiv_fx, blur=18, y_offset=4, alpha=80)
        self.stack.addWidget(screen)

    def _max_extra_prints(self):
        pcfg = CONFIG.get("printing", {}) or {}
        if not pcfg.get("enabled", True) or getattr(self, "_coupon", None):
            return 0
        try:
            n = max(0, int(pcfg.get("max_extra_prints", 0)))
        except (TypeError, ValueError):
            return 0
        left = self._paper_left() if hasattr(self, "dnp") else None
        if left is not None:
            n = min(n, max(0, left - 1))   # keep 1 sheet for the main print
        return n

    def _change_extra_prints(self, delta):
        self.extra_prints = max(0, min(self._max_extra_prints(), self.extra_prints + delta))
        self._refresh_extra_card()

    def _refresh_extra_card(self):
        if not hasattr(self, "extra_card"):
            return
        mx = self._max_extra_prints()
        self.extra_prints = max(0, min(mx, int(getattr(self, "extra_prints", 0) or 0)))
        self.extra_value.setText(str(self.extra_prints))
        self.btn_extra_minus.setEnabled(self.extra_prints > 0)
        self.btn_extra_plus.setEnabled(self.extra_prints < mx)
        ep = _price(self.current_layout, "extra_print_price") if self._charges_on() else 0
        paid = bool(ep and self.extra_prints > 0)
        if paid:
            txt = (f"{self.extra_prints} x {_rp(ep)} = {_rp(self.extra_prints * ep)}\n"
                   f"bayar QRIS setelah Lanjut")
        else:
            txt = (f"total {1 + self.extra_prints} lembar  \u00b7  maks +{mx}"
                   + (f"\n{_rp(ep)}/lembar" if ep else ""))
        self.extra_hint.setText(txt)
        self.extra_hint.setStyleSheet(
            f"color: {COLORS['pink_dk'] if paid else COLORS['ink_soft']}; font-size: "
            f"{16 if paid else 14}px; font-weight: {800 if paid else 600}; "
            f"background: transparent; border: none;")

    def _style_filter_card(self, btn, selected):
        if selected:
            btn.setStyleSheet(f"""
                QPushButton {{
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {COLORS['pink']}, stop:1 {COLORS['lilac']}); color: white;
                    border-radius: 18px; font-size: 22px; font-weight: 800;
                    text-align: center; padding: 0 14px;
                    border: 2px solid {COLORS['yellow_dk']};
                }}
            """)
        else:
            btn.setStyleSheet("""
                QPushButton {
                    background: white; color: #3B2A4A;
                    border-radius: 18px; font-size: 20px; font-weight: 700;
                    text-align: center; padding: 0 14px;
                    border: 2px solid #FFD6E5;
                }
                QPushButton:hover { background: #FFF0F5; }
            """)

    def _set_filter(self, fid):
        if fid not in FILTER_IDS:
            return
        self.current_filter = fid
        for k, btn in (self.filter_cards or {}).items():
            self._style_filter_card(btn, selected=(k == fid))
            btn.setChecked(k == fid)
        if self.stack.currentIndex() == self.SCREEN_FRAMES:
            self._populate_fp_slots()
            self._render_fp_preview()

    def _build_print_screen(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        root = QVBoxLayout(screen)
        root.setContentsMargins(80, 80, 80, 80)
        root.setSpacing(0)
        root.addStretch(1)
        eyebrow = QLabel("MEMPROSES")
        eyebrow.setAlignment(Qt.AlignCenter)
        eyebrow.setStyleSheet(f"color: {COLORS['yellow']}; font-size: 18px; font-weight: 700; letter-spacing: 12px; background: transparent;")
        root.addWidget(eyebrow)
        self.print_title = QLabel("Mencetak foto…")
        self.print_title.setAlignment(Qt.AlignCenter)
        self.print_title.setStyleSheet(f"color: {COLORS['ink']}; font-size: 64px; font-weight: 800; font-family: '{FONT_DISPLAY}'; background: transparent;")
        root.addWidget(self.print_title)
        self.print_status = QLabel("Foto sedang dicetak — siap diambil sebentar lagi")
        self.print_status.setAlignment(Qt.AlignCenter)
        self.print_status.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 24px; font-weight: 500; background: transparent;")
        root.addWidget(self.print_status)
        root.addSpacing(56)
        self.print_progress = QProgressBar()
        self.print_progress.setMinimum(0)
        self.print_progress.setMaximum(100)
        self.print_progress.setValue(0)
        self.print_progress.setTextVisible(False)
        self.print_progress.setFixedHeight(18)
        self.print_progress.setMaximumWidth(900)
        self.print_progress.setStyleSheet(f"""
            QProgressBar {{
                background: {COLORS['pink_soft']};
                border-radius: 9px;
            }}
            QProgressBar::chunk {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                    stop:0 {COLORS['pink']}, stop:1 {COLORS['lilac']});
                border-radius: 9px;
            }}
        """)
        wrap_p = QHBoxLayout()
        wrap_p.addStretch()
        wrap_p.addWidget(self.print_progress)
        wrap_p.addStretch()
        root.addLayout(wrap_p)
        root.addSpacing(12)
        self.print_pct = QLabel("0%")
        self.print_pct.setAlignment(Qt.AlignCenter)
        self.print_pct.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 18px; font-weight: 700; letter-spacing: 2px; "
                                     f"font-family: '{FONT_MONO}'; background: transparent;")
        root.addWidget(self.print_pct)
        root.addStretch(1)
        self.print_timer = QTimer(self)
        self.print_timer.setInterval(CONFIG["print_tick_ms"])
        self.print_timer.timeout.connect(self._tick_print)
        self.stack.addWidget(screen)

    def _build_done_screen(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        root = QVBoxLayout(screen)
        root.setContentsMargins(80, 80, 80, 80)
        root.setSpacing(0)
        root.addStretch(1)
        eyebrow = QLabel("SELESAI")
        eyebrow.setAlignment(Qt.AlignCenter)
        eyebrow.setStyleSheet(f"color: {COLORS['yellow']}; font-size: 18px; font-weight: 700; letter-spacing: 12px; background: transparent;")
        root.addWidget(eyebrow)
        root.addSpacing(24)
        title = QLabel("Yay! Fotomu sudah jadi")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(f"color: {COLORS['ink']}; font-size: 56px; font-weight: 800; font-family: '{FONT_DISPLAY}'; background: transparent;")
        root.addWidget(title)
        root.addSpacing(12)
        sub = QLabel("Hasil cetak menanti — scan QR di pojok foto untuk soft file")
        sub.setAlignment(Qt.AlignCenter)
        sub.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 22px; font-weight: 500; background: transparent;")
        sub.setWordWrap(True)
        root.addWidget(sub)
        root.addSpacing(20)
        # Status text — shows BTS/upload progress.
        self.done_status = QLabel("Video & upload sedang diproses…")
        self.done_status.setAlignment(Qt.AlignCenter)
        self.done_status.setStyleSheet(f"color: {COLORS['yellow']}; font-size: 16px; font-weight: 600; letter-spacing: 3px; background: transparent;")
        root.addWidget(self.done_status)
        root.addSpacing(40)
        body = QHBoxLayout()
        body.setSpacing(48)
        body.addStretch()
        self.done_thumb = QLabel()
        self.done_thumb.setFixedSize(440, 600)
        self.done_thumb.setAlignment(Qt.AlignCenter)
        self.done_thumb.setStyleSheet("background: white; border-top: 16px solid white; border-left: 16px solid white; border-right: 16px solid white; border-bottom: 64px solid white; border-radius: 8px;")
        self._add_shadow(self.done_thumb, blur=40, y_offset=14, alpha=130)
        body.addWidget(self.done_thumb)

        # Right side: QR code + password card.
        qr_card = QWidget()
        qr_card.setFixedWidth(400)
        qr_card.setStyleSheet("background: transparent;")
        qr_l = QVBoxLayout(qr_card)
        qr_l.setContentsMargins(0, 0, 0, 0)
        qr_l.setSpacing(20)
        qr_l.addStretch()

        qr_eyebrow = QLabel("SCAN UNTUK SOFT FILE")
        qr_eyebrow.setAlignment(Qt.AlignCenter)
        qr_eyebrow.setStyleSheet(f"color: {COLORS['yellow']}; font-size: 14px; font-weight: 700; letter-spacing: 6px; background: transparent;")
        qr_l.addWidget(qr_eyebrow)

        self.done_qr_label = QLabel()
        self.done_qr_label.setFixedSize(340, 340)
        self.done_qr_label.setAlignment(Qt.AlignCenter)
        self.done_qr_label.setStyleSheet(f"background: white; border: 4px solid {COLORS['pink_soft']}; border-radius: 22px; padding: 16px;")
        self._add_shadow(self.done_qr_label, blur=24, y_offset=8, alpha=120)
        qr_wrap = QHBoxLayout()
        qr_wrap.addStretch()
        qr_wrap.addWidget(self.done_qr_label)
        qr_wrap.addStretch()
        qr_l.addLayout(qr_wrap)

        # Status under QR (folder URL not ready / uploading / done).
        self.done_qr_status = QLabel("Menyiapkan QR…")
        self.done_qr_status.setAlignment(Qt.AlignCenter)
        self.done_qr_status.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 14px; font-weight: 600; background: transparent;")
        self.done_qr_status.setWordWrap(True)
        qr_l.addWidget(self.done_qr_status)

        # Password block.
        qr_l.addSpacing(8)
        pwd_eyebrow = QLabel("KODE SESI")
        pwd_eyebrow.setAlignment(Qt.AlignCenter)
        pwd_eyebrow.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 12px; font-weight: 800; letter-spacing: 4px; background: transparent;")
        qr_l.addWidget(pwd_eyebrow)
        self.done_password_label = QLabel("------")
        self.done_password_label.setAlignment(Qt.AlignCenter)
        self.done_password_label.setStyleSheet(f"color: {COLORS['lilac_dk']}; font-size: 40px; font-weight: 900; letter-spacing: 8px; background: {COLORS['lilac_soft']}; border-radius: 20px; padding: 6px 18px; font-family: '{FONT_DISPLAY}';")
        qr_l.addWidget(self.done_password_label)
        qr_l.addStretch()

        body.addWidget(qr_card)
        body.addStretch()
        root.addLayout(body)
        root.addSpacing(56)
        self.btn_home = QPushButton("Sesi Berikutnya")
        self.btn_home.setFixedHeight(80)
        self.btn_home.setMinimumWidth(320)
        self.btn_home.setCursor(Qt.PointingHandCursor)
        self.btn_home.setStyleSheet(f"""
            QPushButton {{
                background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 {COLORS['pink']}, stop:1 {COLORS['lilac']}); color: white;
                border-radius: 40px;
                font-size: 24px; font-weight: 700;
                padding: 0 44px;
            }}
            QPushButton:hover {{ background: {COLORS['pink_dk']}; }}
        """)
        self.btn_home.clicked.connect(self._reset_to_home)
        self._add_shadow(self.btn_home, blur=30, y_offset=10, alpha=110)
        wrap = QHBoxLayout()
        wrap.addStretch()
        wrap.addWidget(self.btn_home)
        wrap.addStretch()
        root.addLayout(wrap)
        root.addStretch(1)
        self.stack.addWidget(screen)

    # =============== CODE INPUT SCREEN (9-digit numeric) ===============
    def _build_code_screen(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        root = QVBoxLayout(screen)
        root.setContentsMargins(80, 60, 80, 60)
        root.setSpacing(0)
        root.addStretch(1)

        eyebrow = QLabel("LANGKAH 2 DARI 2")
        eyebrow.setAlignment(Qt.AlignCenter)
        eyebrow.setStyleSheet(f"color: {COLORS['yellow']}; font-size: 16px; font-weight: 700; letter-spacing: 10px; background: transparent;")
        root.addWidget(eyebrow)
        root.addSpacing(20)

        title = QLabel("Masukkan Kode Akses")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(f"color: {COLORS['ink']}; font-size: 56px; font-weight: 800; font-family: '{FONT_DISPLAY}'; background: transparent;")
        root.addWidget(title)
        root.addSpacing(10)

        sub = QLabel("Masukkan 9 digit kode yang kamu terima")
        sub.setAlignment(Qt.AlignCenter)
        sub.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 18px; background: transparent;")
        root.addWidget(sub)
        root.addSpacing(40)

        # Code display — 9 boxes showing digits typed so far.
        self._code_buffer = ""
        self.code_boxes = []
        boxes_wrap = QHBoxLayout()
        boxes_wrap.setSpacing(10)
        boxes_wrap.addStretch()
        for i in range(9):
            b = QLabel("•")
            b.setFixedSize(70, 90)
            b.setAlignment(Qt.AlignCenter)
            b.setStyleSheet(self._code_box_style(False))
            self.code_boxes.append(b)
            boxes_wrap.addWidget(b)
            if i == 2 or i == 5:
                sep = QLabel("-")
                sep.setStyleSheet(f"color: {COLORS['pink']}; font-size: 36px; font-weight: 700; background: transparent;")
                boxes_wrap.addWidget(sep)
        boxes_wrap.addStretch()
        root.addLayout(boxes_wrap)
        root.addSpacing(20)

        self.code_status = QLabel(" ")
        self.code_status.setAlignment(Qt.AlignCenter)
        self.code_status.setStyleSheet(f"color: {COLORS['danger']}; font-size: 18px; font-weight: 700; background: transparent;")
        root.addWidget(self.code_status)
        root.addSpacing(20)

        # Numeric keypad (3x4 grid + backspace + clear).
        keypad_wrap = QHBoxLayout()
        keypad_wrap.addStretch()
        keypad = QGridLayout()
        keypad.setSpacing(12)
        rows = [["1","2","3"],["4","5","6"],["7","8","9"],["⌫","0","✓"]]
        for r, row in enumerate(rows):
            for c, val in enumerate(row):
                btn = QPushButton(val)
                btn.setFixedSize(110, 90)
                btn.setCursor(Qt.PointingHandCursor)
                if val == "✓":
                    btn.setStyleSheet(f"""
                        QPushButton {{
                            background: {COLORS['success']}; color: white;
                            border-radius: 22px; font-size: 32px; font-weight: 900;
                        }}
                        QPushButton:hover {{ background: #3BB394; }}
                    """)
                    btn.clicked.connect(self._code_submit)
                elif val == "⌫":
                    btn.setStyleSheet(f"""
                        QPushButton {{
                            background: {COLORS['pink_soft']}; color: {COLORS['pink_dk']};
                            border-radius: 22px; font-size: 28px; font-weight: 800;
                        }}
                        QPushButton:hover {{ background: {COLORS['pink']}; color: white; }}
                    """)
                    btn.clicked.connect(self._code_backspace)
                else:
                    btn.setStyleSheet("""
                        QPushButton {
                            background: white; color: #3B2A4A;
                            border-radius: 22px; font-size: 36px; font-weight: 800;
                        }
                        QPushButton:hover { background: #FFF0F5; }
                    """)
                    btn.clicked.connect(partial(self._code_digit, val))
                self._add_shadow(btn, blur=14, y_offset=3, alpha=100)
                keypad.addWidget(btn, r, c)
        keypad_wrap.addLayout(keypad)
        keypad_wrap.addStretch()
        root.addLayout(keypad_wrap)
        root.addSpacing(20)

        # Bottom: KEMBALI ke layout picker.
        bot = QHBoxLayout()
        bot.addStretch()
        btn_back = QPushButton("← KEMBALI")
        btn_back.setFixedHeight(56)
        btn_back.setMinimumWidth(180)
        btn_back.setCursor(Qt.PointingHandCursor)
        btn_back.setStyleSheet(f"""
            QPushButton {{
                background: white; color: {COLORS['ink']};
                border: 2px solid {COLORS['pink_soft']};
                border-radius: 28px; font-size: 16px; font-weight: 700;
                padding: 0 24px;
            }}
            QPushButton:hover {{ background: {COLORS['pink_soft']}; }}
        """)
        btn_back.clicked.connect(lambda: self.stack.setCurrentIndex(self.SCREEN_LAYOUTS))
        bot.addWidget(btn_back)
        bot.addStretch()
        root.addLayout(bot)
        root.addStretch(1)

        self.stack.addWidget(screen)

    @staticmethod
    def _code_box_style(filled):
        if filled:
            return f"""
                background: white; color: #3B2A4A;
                border-radius: 14px; font-size: 44px; font-weight: 900;
                border: 3px solid {COLORS['yellow']};
            """
        return """
            background: rgba(255,255,255,0.7); color: #FFB3CD;
            border-radius: 14px; font-size: 44px; font-weight: 900;
            border: 2px dashed #FFC2D8;
        """

    def _refresh_code_boxes(self):
        for i, b in enumerate(self.code_boxes):
            if i < len(self._code_buffer):
                b.setText(self._code_buffer[i])
                b.setStyleSheet(self._code_box_style(True))
            else:
                b.setText("•")
                b.setStyleSheet(self._code_box_style(False))

    def _code_digit(self, d):
        if len(self._code_buffer) < 9:
            self._code_buffer += d
            self.code_status.setText(" ")
            self._refresh_code_boxes()

    def _code_backspace(self):
        self._code_buffer = self._code_buffer[:-1]
        self.code_status.setText(" ")
        self._refresh_code_boxes()

    def _code_submit(self):
        if len(self._code_buffer) != 9:
            self.code_status.setText("Masukkan 9 digit lengkap dulu")
            return
        result = _check_and_use_code(self._code_buffer)
        if result == "ok":
            self.code_status.setText("✓ Kode valid")
            self.code_status.setStyleSheet(f"color: {COLORS['success']}; font-size: 18px; font-weight: 700; background: transparent;")
            # Reset buffer for next session.
            entered = self._code_buffer
            self._code_buffer = ""
            self._refresh_code_boxes()
            self.code_status.setStyleSheet(f"color: {COLORS['danger']}; font-size: 18px; font-weight: 700; background: transparent;")
            self.code_status.setText(" ")
            # Save which code was used for the session log.
            self._session_access_code = entered
            QTimer.singleShot(200, self._access_done)
        elif result == "used":
            self.code_status.setText("Kode sudah pernah dipakai")
        elif result == "invalid":
            self.code_status.setText("Kode tidak valid")
        else:
            self.code_status.setText("Error baca file kode")

    # =============== QRIS PAYMENT SCREEN ===============
    def _build_payment_screen(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        root = QVBoxLayout(screen)
        root.setContentsMargins(80, 50, 80, 50)
        root.setSpacing(0)
        root.addStretch(1)
        eyebrow = QLabel("PEMBAYARAN")
        eyebrow.setAlignment(Qt.AlignCenter)
        eyebrow.setStyleSheet(f"color: {COLORS['pink']}; font-size: 16px; font-weight: 700; "
                              f"letter-spacing: 10px; background: transparent;")
        root.addWidget(eyebrow)
        root.addSpacing(12)
        title = QLabel("Scan untuk bayar")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(f"color: {COLORS['ink']}; font-size: 52px; font-weight: 800; "
                            f"font-family: '{FONT_DISPLAY}'; background: transparent;")
        root.addWidget(title)
        root.addSpacing(6)
        self.pay_sub = QLabel("")
        self.pay_sub.setAlignment(Qt.AlignCenter)
        self.pay_sub.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 20px; "
                                   f"font-weight: 600; background: transparent;")
        root.addWidget(self.pay_sub)
        root.addSpacing(4)
        self.pay_amount = QLabel("")
        self.pay_amount.setAlignment(Qt.AlignCenter)
        self.pay_amount.setStyleSheet(f"color: {COLORS['ink']}; font-size: 44px; font-weight: 700; "
                                      f"font-family: '{FONT_MONO}'; background: transparent;")
        root.addWidget(self.pay_amount)
        root.addSpacing(18)
        self.pay_qr = QLabel("")
        self.pay_qr.setAlignment(Qt.AlignCenter)
        self.pay_qr.setFixedSize(380, 380)
        self.pay_qr.setStyleSheet(f"background: white; border: 4px solid {COLORS['pink_soft']}; "
                                  f"border-radius: 22px; padding: 14px; color: {COLORS['ink_soft']}; "
                                  f"font-size: 20px; font-weight: 700;")
        self._add_shadow(self.pay_qr, blur=30, y_offset=8, alpha=110)
        root.addWidget(self.pay_qr, 0, Qt.AlignHCenter)
        root.addSpacing(16)
        self.pay_status = QLabel("")
        self.pay_status.setAlignment(Qt.AlignCenter)
        self.pay_status.setWordWrap(True)
        self.pay_status.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 18px; "
                                      f"font-weight: 700; background: transparent;")
        root.addWidget(self.pay_status)
        root.addSpacing(4)
        self.pay_timer_lbl = QLabel("")
        self.pay_timer_lbl.setAlignment(Qt.AlignCenter)
        self.pay_timer_lbl.setStyleSheet(f"color: {COLORS['pink_dk']}; font-size: 22px; "
                                         f"font-weight: 700; font-family: '{FONT_MONO}'; background: transparent;")
        root.addWidget(self.pay_timer_lbl)
        root.addSpacing(18)
        row = QHBoxLayout()
        row.setSpacing(20)
        row.addStretch(1)
        self.btn_pay_cancel = QPushButton("Batal")
        self.btn_pay_mock = QPushButton("Simulasi lunas (demo)")
        for b, primary in ((self.btn_pay_cancel, False), (self.btn_pay_mock, True)):
            b.setFixedHeight(64)
            b.setMinimumWidth(220)
            b.setCursor(Qt.PointingHandCursor)
            if primary:
                b.setStyleSheet(f"""
                    QPushButton {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                        stop:0 {COLORS['pink']}, stop:1 {COLORS['lilac']}); color: white;
                        border-radius: 32px; font-size: 18px; font-weight: 900; padding: 0 24px; }}""")
            else:
                b.setStyleSheet(f"""
                    QPushButton {{ background: white; color: {COLORS['ink']};
                        border: 2px solid {COLORS['pink_soft']}; border-radius: 32px;
                        font-size: 18px; font-weight: 800; padding: 0 24px; }}
                    QPushButton:hover {{ background: {COLORS['pink_soft']}; }}""")
            row.addWidget(b)
        row.addStretch(1)
        root.addLayout(row)
        root.addStretch(1)
        self.btn_pay_cancel.clicked.connect(self._payment_cancel)
        self.btn_pay_mock.clicked.connect(self._payment_mock_paid)
        self.stack.addWidget(screen)
        self.SCREEN_PAYMENT = self.stack.indexOf(screen)
        self._build_contact_screen()
        self._build_coupon_screen()
        self.qris = make_qris_client()
        self._pay_order = None
        self._pay_token = 0
        self._pay_polling = False
        self._payment_info = None
        self._extras_payment_info = None
        self._bonus_payment_info = None
        self._bonus_paid_n = 0          # bonus photos already paid this session
        self._bonus_warned = False      # limit popup shown this session
        self._extras_cleared = False
        self._pay_on_paid, self._pay_on_abort, self._pay_kind = None, None, "session"
        self._pay_tick = QTimer(self)
        self._pay_tick.setInterval(1000)
        self._pay_tick.timeout.connect(self._payment_tick)
        LOG.info(f"[QRIS] payment {'ON' if PAYMENT_ENABLED else 'OFF'}, "
                 f"{type(self.qris).__name__} "
                 f"{'MOCK (no server key)' if self.qris.mock else ('PRODUCTION' if self.qris.production else 'SANDBOX')}"
                 + (", mode COUPON (QRIS not used)" if coupon_mode() else ""))

    def _set_payment_qr(self, text=None, png_bytes=None):
        """Render the QR from its string (or a downloaded PNG) into the label."""
        size = self.pay_qr.width() - 36
        try:
            if png_bytes is not None:
                import io
                img = Image.open(io.BytesIO(png_bytes)).convert("RGB")
            else:
                import qrcode
                qr = qrcode.QRCode(version=None, error_correction=qrcode.constants.ERROR_CORRECT_M,
                                   box_size=10, border=2)
                qr.add_data(text)
                qr.make(fit=True)
                img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
            img = img.resize((size, size), Image.NEAREST)
            if self.qris.mock:
                # Stamp DEMO across the mock QR so nobody tries to pay it.
                from PIL import ImageDraw
                d = ImageDraw.Draw(img)
                band = size // 7
                d.rectangle([0, (size - band) // 2, size, (size + band) // 2], fill=(200, 90, 50))
                try:
                    from PIL import ImageFont
                    f = ImageFont.load_default(size=int(band * 0.6))
                except Exception:
                    f = None
                d.text((size // 2, size // 2), "DEMO", fill="white", anchor="mm", font=f)
            data = img.tobytes("raw", "RGB")
            qimg = QImage(data, img.width, img.height, img.width * 3, QImage.Format_RGB888)
            self.pay_qr.setPixmap(QPixmap.fromImage(qimg.copy()))
        except Exception as e:
            LOG.error(f"[QRIS] QR render failed: {e}")
            self.pay_qr.setText("QR gagal ditampilkan")

    # ================= CUSTOMER CONTACT FORM =================
    def _build_contact_screen(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        root = QVBoxLayout(screen)
        root.setContentsMargins(80, 16, 80, 16)
        root.setSpacing(0)
        root.addStretch(1)
        title = QLabel("Contact Information")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(f"color: {COLORS['ink']}; font-size: 48px; font-weight: 800; "
                            f"font-family: '{FONT_DISPLAY}'; background: transparent;")
        root.addWidget(title)
        sub = QLabel("Isi data kamu dulu ya, Kak. Fotonya bakal kami simpan buat kamu!")
        sub.setAlignment(Qt.AlignCenter)
        sub.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 20px; font-weight: 600; "
                          f"background: transparent;")
        root.addWidget(sub)
        root.addSpacing(18)

        card = QWidget()
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setFixedWidth(1000)
        card.setStyleSheet(f"background: {COLORS['pink_soft']}; border-radius: 28px;")
        grid = QGridLayout(card)
        grid.setContentsMargins(34, 26, 34, 24)
        grid.setHorizontalSpacing(28)
        grid.setVerticalSpacing(6)
        field_css = f"""
            QLineEdit {{ background: white; color: {COLORS['ink']}; border: 2px solid white;
                         border-radius: 14px; padding: 0 16px; font-size: 24px; font-weight: 600; }}
            QLineEdit:focus {{ border: 3px solid {COLORS['pink']}; }}"""
        self.cf_fields = {}
        self._cf_labels = {}
        specs = [("name", "Nama", "Nama kamu", 0, 0), ("phone", "Telpon", "08xxxxxxxxxx", 0, 1),
                 ("email", "Email", "nama@email.com", 2, 0), ("instagram", "IG", "@username", 2, 1)]
        for key, label, ph, r, c in specs:
            lab = QLabel(label)
            lab.setStyleSheet(f"color: {COLORS['ink']}; font-size: 22px; font-weight: 800; "
                              f"background: transparent;")
            ed = QLineEdit()
            ed.setPlaceholderText(ph)
            ed.setFixedHeight(58)
            ed.setStyleSheet(field_css)
            ed.installEventFilter(self)
            ed.returnPressed.connect(partial(self._contact_next_field, key))
            grid.addWidget(lab, r, c)
            grid.addWidget(ed, r + 1, c)
            self.cf_fields[key] = ed
            self._cf_labels[key] = (lab, label)
        grid.setRowMinimumHeight(2, 46)
        grid.setRowMinimumHeight(4, 46)
        grid.setRowMinimumHeight(6, 56)
        plab = QLabel("Kode Promo (opsional)")
        plab.setStyleSheet(f"color: {COLORS['ink']}; font-size: 22px; font-weight: 800; "
                           f"background: transparent;")
        ped = QLineEdit()
        ped.setPlaceholderText("Punya kode promo?")
        ped.setFixedHeight(58)
        ped.setStyleSheet(field_css)
        ped.setMaxLength(11)
        ped.setValidator(QRegExpValidator(QRegExp(r"[A-Za-z0-9_-]{0,11}")))
        ped.installEventFilter(self)
        ped.returnPressed.connect(partial(self._contact_next_field, "promo"))
        ped.textEdited.connect(lambda t, e=ped: (e.setText(t.upper()), e.setCursorPosition(len(t)))
                               if t != t.upper() else None)
        grid.addWidget(plab, 4, 0)
        grid.addWidget(ped, 5, 0)
        self.cf_fields["promo"] = ped
        self.cf_promo_status = QLabel("")
        self.cf_promo_status.setWordWrap(True)
        self.cf_promo_status.setStyleSheet(f"color: {COLORS['pink_dk']}; font-size: 20px; "
                                           f"font-weight: 800; background: transparent;")
        grid.addWidget(self.cf_promo_status, 5, 1)
        self.cf_fields["name"].setMaxLength(60)
        self.cf_fields["phone"].setMaxLength(16)
        self.cf_fields["phone"].setValidator(QRegExpValidator(QRegExp(r"\+?[0-9]{0,15}")))
        self.cf_fields["email"].setMaxLength(100)
        self.cf_fields["instagram"].setMaxLength(31)
        self.cf_fields["instagram"].setValidator(QRegExpValidator(QRegExp(r"@?[A-Za-z0-9._]{0,30}")))
        self.cf_promo = QCheckBox("Beritahu saya tentang promo dan update terbaru")
        self.cf_promo.setCursor(Qt.PointingHandCursor)
        self.cf_promo.setFocusPolicy(Qt.NoFocus)
        self.cf_promo.setStyleSheet(f"""
            QCheckBox {{ color: {COLORS['ink']}; font-size: 20px; font-weight: 700;
                         background: transparent; spacing: 12px; }}
            QCheckBox::indicator {{ width: 30px; height: 30px; border-radius: 8px;
                                    border: 2px solid {COLORS['pink']}; background: white; }}
            QCheckBox::indicator:checked {{ background: {COLORS['pink']}; }}
            QCheckBox:disabled {{ color: {COLORS['ink']}; }}
            QCheckBox::indicator:checked:disabled {{ background: {COLORS['pink']}; }}""")
        grid.addWidget(self.cf_promo, 6, 0, 1, 2)
        note = QLabel("")
        self.cf_note = note
        note.setWordWrap(True)
        note.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 15px; font-weight: 600; "
                           f"background: transparent;")
        grid.addWidget(note, 7, 0, 1, 2)
        root.addWidget(card, 0, Qt.AlignHCenter)
        root.addSpacing(10)
        self.cf_error = QLabel(" ")
        self.cf_error.setAlignment(Qt.AlignCenter)
        self.cf_error.setStyleSheet(f"color: {COLORS['danger']}; font-size: 20px; font-weight: 800; "
                                    f"background: transparent;")
        root.addWidget(self.cf_error)
        root.addSpacing(8)
        self.cf_keyboard = OnScreenKeyboard()
        root.addWidget(self.cf_keyboard, 0, Qt.AlignHCenter)
        root.addSpacing(14)
        self.btn_cf_next = QPushButton("Lanjut  \u2192")
        self.btn_cf_next.setFixedSize(320, 70)
        self.btn_cf_next.setCursor(Qt.PointingHandCursor)
        self.btn_cf_next.setFocusPolicy(Qt.NoFocus)
        self.btn_cf_next.setStyleSheet(f"""
            QPushButton {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                               stop:0 {COLORS['pink']}, stop:1 {COLORS['lilac']});
                           color: white; border: 3px solid white; border-radius: 35px;
                           font-size: 24px; font-weight: 900; }}""")
        self._add_shadow(self.btn_cf_next, blur=18, y_offset=4, alpha=110)
        self.btn_cf_next.clicked.connect(self._contact_submit)
        self.btn_cf_back = QPushButton("Kembali")
        self.btn_cf_back.setFixedSize(220, 70)
        self.btn_cf_back.setCursor(Qt.PointingHandCursor)
        self.btn_cf_back.setFocusPolicy(Qt.NoFocus)
        self.btn_cf_back.setStyleSheet(f"""
            QPushButton {{ background: white; color: {COLORS['ink']};
                           border: 2px solid {COLORS['pink_soft']}; border-radius: 35px;
                           font-size: 22px; font-weight: 800; }}""")
        self.btn_cf_back.clicked.connect(
            lambda: self._goto_layout_picker() if len(self.layouts or []) > 1 else self._reset_to_home())
        nav = QHBoxLayout()
        nav.setSpacing(28)
        nav.addStretch(1)
        nav.addWidget(self.btn_cf_back)
        nav.addWidget(self.btn_cf_next)
        nav.addStretch(1)
        root.addLayout(nav)
        root.addStretch(1)
        self.stack.addWidget(screen)
        self.SCREEN_CONTACT = self.stack.indexOf(screen)
        self._customer = {}
        self._promo = None
        self._promo_job = None
        # Hidden exit: 3 taps in the top-left corner (anywhere in the app).
        self._corner_taps = []
        self._last_tap_ts = None
        self._exit_overlay = None
        QApplication.instance().installEventFilter(self)

    def eventFilter(self, obj, event):
        if event.type() == QEvent.MouseButtonPress and self._exit_overlay is None:
            ts = event.timestamp()
            if ts != self._last_tap_ts:          # same press bubbling to a parent
                self._last_tap_ts = ts
                p = self.mapFromGlobal(event.globalPos())
                if 0 <= p.x() < 120 and 0 <= p.y() < 120:
                    now = time.monotonic()
                    self._corner_taps = [t for t in self._corner_taps if now - t < 2.0] + [now]
                    if len(self._corner_taps) >= 3:
                        self._corner_taps = []
                        QTimer.singleShot(0, self._ask_exit)
                else:
                    self._corner_taps = []
        if (obj is getattr(self, "fp_preview", None)
                and event.type() in (QEvent.MouseButtonPress, QEvent.MouseMove, QEvent.MouseButtonRelease)
                and self._fp_deco_event(event)):
            return True                              # an added sticker took it
        if (event.type() == QEvent.MouseButtonRelease and obj is getattr(self, "fp_preview", None)
                and _full_frame()):
            self._fp_preview_tapped(event.pos())
        if (event.type() == QEvent.FocusIn and isinstance(obj, QLineEdit)
                and obj in getattr(self, "_st_line_edits", ())):
            self.st_keyboard.target = obj
        if (event.type() == QEvent.FocusIn and isinstance(obj, QLineEdit)
                and obj in getattr(self, "_pe_line_edits", ())):
            self.pe_keyboard.target = obj
        if (event.type() == QEvent.FocusIn and isinstance(obj, QLineEdit)
                and obj in getattr(self, "cf_fields", {}).values()):
            self.cf_keyboard.target = obj
            # Capital letter at the start of a name.
            self.cf_keyboard.set_shift(obj is self.cf_fields["name"] and not obj.text())
        return super().eventFilter(obj, event)

    def _contact_required(self):
        cfg = CONFIG.get("customer_form", {}) or {}
        return set(cfg.get("required", ["name", "phone"]) or [])

    def _goto_contact_form(self):
        req = self._contact_required()
        for key, ed in self.cf_fields.items():
            ed.clear()
            if key in self._cf_labels:
                lab, text = self._cf_labels[key]
                lab.setText(text + (" *" if key in req else ""))
        # optin_locked: always ticked and can't be unticked.
        locked = bool((CONFIG.get("customer_form", {}) or {}).get("optin_locked", True))
        self.cf_promo.setChecked(locked)
        self.cf_promo.setEnabled(not locked)
        self.cf_note.setText(
            "Data kamu dipakai NEO PHOTO untuk sesi ini dan untuk kirim info promo & update terbaru."
            if locked else
            "Data kamu hanya dipakai NEO PHOTO untuk sesi ini. Info promo cuma dikirim kalau dicentang.")
        self.cf_promo_status.setText("")
        self.btn_cf_next.setEnabled(True)
        self._promo_job = None
        self.cf_error.setText(" ")
        self.stack.setCurrentIndex(self.SCREEN_CONTACT)
        self.cf_fields["name"].setFocus()

    def _contact_next_field(self, key):
        order = ["name", "phone", "email", "instagram", "promo"]
        i = order.index(key)
        if i + 1 < len(order):
            self.cf_fields[order[i + 1]].setFocus()
        else:
            self._contact_submit()

    def _contact_submit(self):
        import re
        if getattr(self, "_promo_job", None):
            return                                  # promo check still running
        v = {k: self.cf_fields[k].text().strip() for k in ("name", "phone", "email", "instagram")}
        v["instagram"] = v["instagram"].lstrip("@")
        req = self._contact_required()
        labels = {"name": "Nama", "phone": "Telpon", "email": "Email", "instagram": "IG"}
        problem = None
        for key in ("name", "phone", "email", "instagram"):
            if key in req and not v[key]:
                problem = (key, f"{labels[key]} belum diisi ya, Kak")
                break
        if problem is None and v["name"] and len(v["name"]) < 2:
            problem = ("name", "Nama minimal 2 huruf ya, Kak")
        if problem is None and v["phone"] and not (8 <= len(v["phone"].lstrip("+")) <= 15):
            problem = ("phone", "Nomor telpon sepertinya kurang tepat, coba cek lagi ya")
        if problem is None and v["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[A-Za-z]{2,}", v["email"]):
            problem = ("email", "Format email sepertinya kurang tepat, coba cek lagi ya")
        if problem:
            self.cf_error.setText(problem[1])
            self.cf_fields[problem[0]].setFocus()
            return
        v["promo_optin"] = self.cf_promo.isChecked()
        self._customer = v
        LOG.info(f"[CONTACT] form filled (promo={'yes' if v['promo_optin'] else 'no'})")
        code = self.cf_fields["promo"].text().strip().upper()
        if not code:
            self._promo = None
            self._access_gate()
            return
        if self._promo and self._promo.get("code", "").upper() == code:
            self._access_gate()                     # already checked
            return
        # Check the code online without freezing the screen.
        job = {"code": code, "result": None}
        self._promo_job = job
        self.cf_error.setText(" ")
        self.cf_promo_status.setText("Mengecek kode promo\u2026")
        self.btn_cf_next.setEnabled(False)

        if self.web_bridge is not None:
            self.web_bridge.call("/booth/promo", {"code": code},
                                 lambda st, data, err: job.__setitem__(
                                     "result", promo_result_from(st, data, err)))
        else:
            def work():
                job["result"] = check_promo_code(code)
            threading.Thread(target=work, daemon=True).start()
        self._poll_promo_job(job)

    def _poll_promo_job(self, job):
        if job is not getattr(self, "_promo_job", None):
            return
        if job["result"] is None:
            QTimer.singleShot(100, lambda: self._poll_promo_job(job))
            return
        self._promo_job = None
        self.btn_cf_next.setEnabled(True)
        status, data = job["result"]
        if self.stack.currentIndex() != self.SCREEN_CONTACT:
            return
        if status != "ok":
            self._promo = None
            self.cf_promo_status.setText("")
            self.cf_error.setText(data)
            self.cf_fields["promo"].setFocus()
            return
        promo = dict(data, code=job["code"])
        price = _qris_price(self.current_layout)
        off = promo_discount(promo, price)
        self._promo = promo
        name = promo.get("nama") or job["code"]
        self.cf_promo_status.setText(f"\u2713 {name}: hemat {_rp(off)}" if off else f"\u2713 {name}")
        LOG.info(f"[PROMO] {job['code']} ok, -{off}")
        QTimer.singleShot(900, lambda: self.stack.currentIndex() == self.SCREEN_CONTACT
                          and self._access_gate())

    # =============== COUPON CODE (config "payment": {"mode": "coupon"}) ===============
    def _build_coupon_screen(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        root = QVBoxLayout(screen)
        root.setContentsMargins(80, 16, 80, 16)
        root.setSpacing(0)
        root.addStretch(1)
        title = QLabel("Masukkan Kode Kamu")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(f"color: {COLORS['ink']}; font-size: 52px; font-weight: 800; "
                            f"font-family: '{FONT_DISPLAY}'; background: transparent;")
        root.addWidget(title)
        sub = QLabel("Ketik kode yang kamu dapat setelah pembayaran ya, Kak.")
        sub.setAlignment(Qt.AlignCenter)
        sub.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 20px; font-weight: 600; "
                          f"background: transparent;")
        root.addWidget(sub)
        root.addSpacing(26)
        self.cp_field = QLineEdit()
        self.cp_field.setPlaceholderText("Kode")
        self.cp_field.setAlignment(Qt.AlignCenter)
        self.cp_field.setFixedSize(640, 84)
        self.cp_field.setMaxLength(64)
        self.cp_field.setValidator(QRegExpValidator(QRegExp(r"\S{0,64}")))
        self.cp_field.setStyleSheet(f"""
            QLineEdit {{ background: white; color: {COLORS['ink']}; border: 3px solid {COLORS['pink']};
                         border-radius: 20px; padding: 0 16px; font-size: 36px; font-weight: 800;
                         letter-spacing: 4px; }}""")
        self.cp_field.returnPressed.connect(self._coupon_submit)
        root.addWidget(self.cp_field, 0, Qt.AlignHCenter)
        root.addSpacing(12)
        self.cp_status = QLabel(" ")
        self.cp_status.setAlignment(Qt.AlignCenter)
        self.cp_status.setStyleSheet(f"color: {COLORS['pink_dk']}; font-size: 20px; font-weight: 800; "
                                     f"background: transparent;")
        root.addWidget(self.cp_status)
        root.addSpacing(12)
        self.cp_keyboard = OnScreenKeyboard()
        self.cp_keyboard.target = self.cp_field
        root.addWidget(self.cp_keyboard, 0, Qt.AlignHCenter)
        root.addSpacing(20)
        self.btn_cp_next = QPushButton("Lanjut  →")
        self.btn_cp_next.setFixedSize(320, 70)
        self.btn_cp_next.setCursor(Qt.PointingHandCursor)
        self.btn_cp_next.setFocusPolicy(Qt.NoFocus)
        self.btn_cp_next.setStyleSheet(self.btn_cf_next.styleSheet())
        self._add_shadow(self.btn_cp_next, blur=18, y_offset=4, alpha=110)
        self.btn_cp_next.clicked.connect(self._coupon_submit)
        btn_back = QPushButton("Kembali")
        btn_back.setFixedSize(220, 70)
        btn_back.setCursor(Qt.PointingHandCursor)
        btn_back.setFocusPolicy(Qt.NoFocus)
        btn_back.setStyleSheet(self.btn_cf_back.styleSheet())
        btn_back.clicked.connect(self._reset_to_home)
        nav = QHBoxLayout()
        nav.setSpacing(28)
        nav.addStretch(1)
        nav.addWidget(btn_back)
        nav.addWidget(self.btn_cp_next)
        nav.addStretch(1)
        root.addLayout(nav)
        root.addStretch(1)
        self.stack.addWidget(screen)
        self.SCREEN_COUPON = self.stack.indexOf(screen)
        self._coupon_screen = screen
        self._coupon = None
        self._coupon_job = None

    def _goto_coupon_input(self):
        self._coupon = None
        self._coupon_job = None
        self.cp_field.clear()
        self.cp_status.setText(" ")
        self.btn_cp_next.setEnabled(True)
        self.stack.setCurrentIndex(self.SCREEN_COUPON)
        self.cp_field.setFocus()

    def _layout_for_print_type(self, print_type):
        """The layout whose "print_type" (else "id") equals the order's printType."""
        want = str(print_type if print_type is not None else "").strip()
        if not want:
            return None
        for lay in self.layouts or []:
            key = lay.get("print_type", lay.get("id"))
            if str(key if key is not None else "").strip() == want:
                return lay
        return None

    def _coupon_reject(self, title, body):
        self.cp_status.setText(" ")
        self._show_popup(self._coupon_screen, title,
                         body + "\nSilakan panggil karyawan kami ya, Kak.")

    def _coupon_submit(self):
        if self._coupon_job is not None:
            return                                   # still checking
        code = self.cp_field.text().strip()
        if not code:
            self.cp_status.setText("Kodenya belum diisi ya, Kak")
            return
        if self.web_bridge is None:
            LOG.error("[COUPON] BOOTH_SITE_URL is empty: codes cannot be checked")
            self._coupon_reject("Kode belum bisa dicek",
                                "Mesin ini belum tersambung ke website.")
            return
        job = {"code": code, "tried": [], "errors": []}
        self._coupon_job = job
        self.cp_status.setText("Mengecek kode…")
        self.btn_cp_next.setEnabled(False)
        self._coupon_lookup(job, None)

    def _coupon_lookup(self, job, site):
        """Ask one website about the code (site None = the one in use, else its index).
        A code the site does not know is asked on the next site (main, then the backup
        one(s): a code bought while the main site was down lives only on the backup)."""
        bridge = self.web_bridge

        def got(st, data, err):
            if job is not self._coupon_job:
                return
            served = bridge.last_idx
            job["tried"].append(served)
            status, info = coupon_result_from(st, data, err)
            if status in ("ok", "used", "not_paid"):
                job["site"] = served
                if served != 0:
                    LOG.warning(f"[COUPON] {job['code']}: found on the backup site {bridge.urls[served]} "
                                f"({status})")
                self._coupon_checked(job, status, info)
                return
            if status == "error":
                job["errors"].append(info)
            nxt = [i for i in range(len(bridge.urls)) if i not in job["tried"]]
            if nxt:
                if status == "not_found":
                    LOG.info(f"[COUPON] {job['code']}: not on {bridge.urls[served]}, "
                             f"asking {bridge.urls[nxt[0]]}")
                self._coupon_lookup(job, nxt[0])
                return
            # Nowhere: "not found" only when no site failed to answer.
            if job["errors"]:
                self._coupon_checked(job, "error", job["errors"][0])
            else:
                self._coupon_checked(job, "not_found", info)

        bridge.call("/booth/coupon", {"code": job["code"]}, got, site=site)

    def _coupon_checked(self, job, status, data):
        if job is not self._coupon_job:
            return
        self._coupon_job = None
        self.btn_cp_next.setEnabled(True)
        if self.stack.currentIndex() != self.SCREEN_COUPON:
            return
        code = job["code"]
        if status == "not_found":
            LOG.info(f"[COUPON] {code}: not found")
            self._coupon_reject("Kode tidak ditemukan", "Kode ini tidak terdaftar.")
            return
        if status == "not_paid":
            LOG.info(f"[COUPON] {code}: order not paid")
            self._coupon_reject("Kode belum aktif", "Pesanan untuk kode ini belum lunas.")
            return
        if status == "used":
            LOG.info(f"[COUPON] {code}: already used")
            self._coupon_reject("Kode sudah dipakai", "Kode ini sudah pernah dipakai foto.")
            return
        if status != "ok":
            self._coupon_reject("Kode belum bisa dicek", data)
            return
        free_pick = not str(data.get("print_type") if data.get("print_type") is not None else "").strip()
        lay = None if free_pick else self._layout_for_print_type(data.get("print_type"))
        if free_pick and not self.layouts:
            self._coupon_reject("Layout tidak tersedia", "Belum ada layout di mesin ini.")
            return
        if lay is None and not free_pick:
            LOG.warning(f"[COUPON] {code}: printType {data.get('print_type')!r} has no layout "
                        f"on this machine")
            self._coupon_reject("Frame tidak tersedia",
                                "Frame untuk kode ini tidak ada di mesin ini.")
            return
        try:
            prints = max(1, int(data.get("print_count") or 1))
        except (TypeError, ValueError):
            prints = 1
        left = self._paper_left() if hasattr(self, "dnp") else None
        if left is not None and left < prints:
            LOG.warning(f"[COUPON] {code}: needs {prints} sheet(s), printer has {left}")
            self._coupon_reject("Kertas tidak cukup",
                                f"Kode ini untuk {prints} cetak, kertas di printer tinggal {left}.")
            return
        self._coupon = {"code": code, "order_id": data.get("order_id"),
                        "item_id": data.get("item_id"),
                        # website the code lives on (0 = main): use / done go there too
                        "site": int(job.get("site") or 0),
                        "print_type": data.get("print_type"), "print_count": prints}
        if free_pick:
            # Code without a layout (no printType): the customer picks any layout of this
            # machine, then straight to the photos (nothing to pay).
            LOG.info(f"[COUPON] {code} ok: order {data.get('order_id')}, no layout in the order: "
                     f"customer picks, {prints} print(s)")
            self.cp_status.setText(f"✓ Kode valid · pilih layout · {prints} cetak")
            self._coupon_choose = True
            self._fill_layout_strip(self.layouts)
            QTimer.singleShot(700, self._show_coupon_layouts)
            return
        LOG.info(f"[COUPON] {code} ok: order {data.get('order_id')}, layout {lay.get('id')}, "
                 f"{prints} print(s)")
        self.cp_status.setText(f"✓ Kode valid · {lay.get('name', '')} · {prints} cetak")
        self._apply_layout(lay)
        self._customer = {}
        self._promo = None
        self._payment_info = None
        self._session_access_code = code
        # Straight to the live camera: stickers, then MULAI FOTO (only that uses the code).
        QTimer.singleShot(700, lambda: self.stack.currentIndex() == self.SCREEN_COUPON
                          and self._coupon and self._access_done())

    def _show_coupon_layouts(self):
        if not (self._coupon_choose and self._coupon and self.stack.currentIndex() == self.SCREEN_COUPON):
            return
        self.stack.setCurrentIndex(self.SCREEN_LAYOUTS)
        QTimer.singleShot(0, self._fit_lp_layout)

    def _coupon_layout_chosen(self, lay):
        """The layout picked for a code without one: start like any code."""
        self._coupon_choose = False
        if not self._coupon or lay is None:
            self._reset_to_home()
            return
        code = self._coupon["code"]
        self._coupon["print_type"] = lay.get("print_type", lay.get("id"))
        LOG.info(f"[COUPON] {code}: customer picked layout {lay.get('id')}")
        self._apply_layout(lay)
        self._customer = {}
        self._promo = None
        self._payment_info = None
        self._session_access_code = code
        self._access_done()

    def _err_count_add(self, sheets, why):
        """config.json err.count += sheets: sheets printed for sessions the central
        database does not have (they went through the backup website). The paper count
        shown on the machine and the dashboard is the printer's count + err.count."""
        try:
            n = int(cfg_get("err.count", 0) or 0) + max(0, int(sheets))
            save_config_values({"err.count": n})
            LOG.warning(f"[ERR] err.count +{sheets} = {n} ({why})")
            self._refresh_media_ui()              # paper shown = printer + err.count
        except Exception as e:
            LOG.error(f"[ERR] err.count not saved (+{sheets}, {why}): {e}")

    def _flush_sessions_now(self):
        if self.web_bridge is not None:
            self._flush_sessions_bridge()
            self._flush_softfile()
        elif SESSIONS_URL:
            threading.Thread(target=flush_session_uploads, daemon=True).start()

    def _flush_sessions_bridge(self):
        """Send queued sessions one by one through the hidden browser."""
        if self.web_bridge is None or self._db_flushing:
            return
        items = _read_session_queue()
        if not items:
            return
        rec = items[0]
        self._db_flushing = True

        def done(status, data, err):
            self._db_flushing = False
            sid = rec.get("session_id")
            ok = status == 200 and isinstance(data, dict) and bool(data.get("ok"))
            if ok or status == 400:
                with _sessions_lock:      # drop exactly this record (a newer one may have replaced it)
                    _write_session_queue([r for r in _read_session_queue() if r != rec])
                if ok and rec.get("stage") == "done" and self.web_bridge.last_idx != 0:
                    # Saved on the backup site: not in the central database.
                    self._err_count_add(int(rec.get("prints") or 1),
                                        f"session {sid} saved on the backup site")
                if ok:
                    LOG.info(f"[DB] uploaded session {sid} ({rec.get('stage')})")
                else:
                    LOG.error(f"[DB] session {sid} rejected: {data or err}")
                QTimer.singleShot(0, self._flush_sessions_bridge)
            else:
                hint = _body_hint((err or "").encode("utf-8")) if err else (data or "-")
                LOG.warning(f"[DB] upload of {sid} failed (HTTP {status}: {hint}), will retry")

        self.web_bridge.call("/booth/session", rec, done)

    # ================= SOFT FILE PAGE (website /s/<code>) =================
    def _flush_softfile(self):
        """Send waiting soft file page links to the website, one by one. Until one
        arrives, its page says "sedang disiapkan" and looks again by itself."""
        if self.web_bridge is None or self._softfile_sending:
            return
        items = _read_softfile_queue()["register"]
        if not items:
            return
        item = items[0]
        self._softfile_sending = True

        def done(status, data, err):
            self._softfile_sending = False
            st = int(status or 0)
            ok = 200 <= st < 300 and isinstance(data, dict) and bool(data.get("ok"))
            stale = time.time() - float(item.get("created_ts") or 0) > 14 * 86400
            if ok or st in (409, 422) or stale:
                _softfile_queue_edit(lambda q: q.__setitem__(
                    "register", [r for r in q["register"] if r != item]))
                if ok:
                    LOG.info(f"[SOFTFILE] page ready: {data.get('url') or item.get('code')}")
                else:
                    LOG.error(f"[SOFTFILE] link {item.get('code')} dropped "
                              f"(HTTP {st}: {data or err or 'too old'})")
                self._softfile_retry = 0
                QTimer.singleShot(0, self._flush_softfile)
            else:
                LOG.warning(f"[SOFTFILE] link {item.get('code')} not sent (HTTP {st}: "
                            f"{err or data}), will retry")
                # Soon a couple of times (the customer may be scanning now), then with
                # the 5-minute session timer.
                self._softfile_retry = getattr(self, "_softfile_retry", 0) + 1
                if self._softfile_retry <= 3:
                    QTimer.singleShot(20000 * self._softfile_retry, self._flush_softfile)

        try:
            self.web_bridge.call("/booth/softfile", item, done)
        except Exception as e:
            self._softfile_sending = False
            LOG.warning(f"[SOFTFILE] send failed: {e}")

    def _run_softfile_cleanup(self):
        """Every hour: ask the website which session folders are past their time
        (and which a member keeps), remove those from Drive, report them back."""
        if (self.web_bridge is None or self._softfile_busy or not BOOTH_SITE_URL
                or getattr(self, "_shut_down", False)):
            return
        self._flush_softfile()
        gd = _load_gdrive_config()
        tok = Path(gd.get("token_path", "oauth_token.json"))
        tok = tok if tok.is_absolute() else BASE_DIR / tok
        can_delete = bool(gd.get("enabled", False)) and tok.exists()
        payload = {"booth_name": str(CONFIG.get("booth_name", "") or "").strip(),
                   "deleted": _read_softfile_queue()["deleted"][:500]}
        self._softfile_busy = True

        def done(status, data, err):
            st = int(status or 0)
            if not (200 <= st < 300 and isinstance(data, dict) and data.get("ok")):
                self._softfile_busy = False
                LOG.warning(f"[SOFTFILE] due list failed (HTTP {st}: {err or data})")
                return
            sent = set(payload["deleted"])
            if sent:
                _softfile_queue_edit(lambda q: q.__setitem__(
                    "deleted", [d for d in q["deleted"] if d not in sent]))
            self._softfile_held = {str(x) for x in (data.get("held") or [])}
            self._softfile_held_at = time.time()
            if self._cleanup_after_held:
                self._cleanup_after_held = False
                QTimer.singleShot(0, self._run_cleanup)
            due = [str(x) for x in (data.get("due") or []) if str(x) not in self._softfile_held]
            if not due or not can_delete:
                self._softfile_busy = False
                return
            threading.Thread(target=self._softfile_delete, args=(due, gd), daemon=True).start()

        try:
            self.web_bridge.call("/booth/softfile/due", payload, done)
        except Exception as e:
            self._softfile_busy = False
            LOG.warning(f"[SOFTFILE] due list failed: {e}")

    def _softfile_delete(self, due, gd):
        """Worker thread: remove the due folders from Drive."""
        removed = []
        try:
            up = GDriveUploader(gd.get("client_secrets_path", "client_secret.json"),
                                gd.get("folder_id"), gd.get("token_path", "oauth_token.json"))
            permanent = bool((CONFIG.get("cleanup", {}) or {}).get("drive_permanent_delete", True))
            for fid in due:
                if up.delete_folder(fid, permanent=permanent) is True:
                    removed.append(fid)
            if removed:
                _softfile_queue_edit(lambda q: q["deleted"].extend(
                    x for x in removed if x not in q["deleted"]))
            LOG.info(f"[SOFTFILE] Drive: removed {len(removed)}/{len(due)} session folder(s) "
                     f"past their time")
        except Exception as e:
            LOG.error(f"[SOFTFILE] Drive cleanup failed: {e}")
        finally:
            self._ui(lambda r=bool(removed): self._softfile_deleted(r))

    def _softfile_deleted(self, report):
        self._softfile_busy = False
        if report:                                  # tell the website now, not in an hour
            QTimer.singleShot(3000, self._run_softfile_cleanup)

    def _session_db_record(self, stage="done"):
        """Session data for the online database. "paid": right after payment
        (customer, package, amount). "done": after printing, with frame,
        sheets, bonus photos and extras; the server updates the same row."""
        if stage == "paid":
            promo = getattr(self, "_promo", None) or {}
            cust = getattr(self, "_customer", {}) or {}
            lay = self.current_layout or {}
            pkg = {"package": getattr(self, "_payment_info", None)}
            access_code = getattr(self, "_session_access_code", None)
        else:
            cust = getattr(self, "_pending_customer", {}) or {}
            lay = getattr(self, "_pending_layout", None) or {}
            pkg = getattr(self, "_pending_pay", {}) or {}
            access_code = getattr(self, "_pending_access_code", None)
            promo = getattr(self, "_pending_promo", None) or {}
        amounts = {k: int((pkg.get(k) or {}).get("amount") or 0) for k in ("package", "bonus", "extras")}
        orders = [str((pkg.get(k) or {}).get("order_id")) for k in ("package", "bonus", "extras")
                  if (pkg.get(k) or {}).get("order_id")]
        # orders.apprcode: Midtrans approval code, else Midtrans transaction id, per payment.
        apprs = []
        for k in ("package", "bonus", "extras"):
            p = pkg.get(k) or {}
            ref = p.get("approval_code") or p.get("transaction_id")
            if ref:
                apprs.append(str(ref))
        if pkg.get("package"):
            mode = pkg["package"].get("mode") or ""
        elif promo:
            mode = "promo"
        elif access_code:
            mode = "code"
        else:
            mode = "free"
        done = stage != "paid"
        copies = int(getattr(self, "_pending_copies", 1) or 1) if done else 1
        return {
            "session_id":     getattr(self, "_session_id", None),
            "stage":          stage,
            "booth_name":     str(CONFIG.get("booth_name", "") or ""),
            "outlet":         str(CONFIG.get("outlet", "") or ""),
            "created_at":     datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "customer_name":  cust.get("name", ""),
            "phone":          cust.get("phone", ""),
            "email":          cust.get("email", ""),
            "instagram":      cust.get("instagram", ""),
            "promo_optin":    1 if cust.get("promo_optin") else 0,
            "product_id":     int(lay.get("product_id") or 0),
            "layout_id":      str(lay.get("id", "")),
            "layout_name":    str(lay.get("name", "")),
            "frame":          (getattr(self, "_pending_frame", "") or "") if done else "",
            "filter":         (getattr(self, "_pending_filter", "") or "") if done else "",
            "shots_total":    len(getattr(self, "_pending_all_shots", []) or []) if done else 0,
            "photos_kept":    len(getattr(self, "_pending_picked", []) or []) if done else 0,
            "bonus_photos":   int(getattr(self, "_pending_bonus_n", 0) or 0) if done else 0,
            "prints":         copies,
            "extra_prints":   max(0, copies - 1),
            "amount_package": amounts["package"],
            "amount_bonus":   amounts["bonus"],
            "amount_extras":  amounts["extras"],
            "amount_total":   sum(amounts.values()),
            "payment_mode":   mode,
            "payment_provider": ",".join(dict.fromkeys(
                str((pkg.get(k) or {}).get("provider") or "") for k in ("package", "bonus", "extras")
                if (pkg.get(k) or {}).get("provider"))),
            "promo_id":       int(promo.get("id") or 0),
            "promo_code":     str(promo.get("code") or ""),
            "amount_discount": promo_discount(promo, _qris_price(lay)) if promo else 0,
            "order_ids":      ",".join(orders),
            "apprcode":       ",".join(apprs),
            "folder_url":     (getattr(self, "_pending_folder_url", None) or "") if done else "",
        }

    def _goto_payment(self, layout_def):
        """Package payment after the layout pick (minus the promo, if any)."""
        price = _qris_price(layout_def)
        promo = getattr(self, "_promo", None)
        off = promo_discount(promo, price)
        sub = layout_def.get("name", "")
        if off:
            sub += f"  \u00b7  Promo {promo.get('nama') or promo.get('code')} -{_rp(off)}"
        self._begin_payment(price - off, sub,
                            on_paid=self._access_done, on_abort=self._reset_to_home,
                            kind="session")

    def _begin_payment(self, amount, subtitle, on_paid, on_abort, kind):
        self._pay_on_paid, self._pay_on_abort, self._pay_kind = on_paid, on_abort, kind
        self._pay_token += 1
        token = self._pay_token
        self._pay_amount = amount
        self._pay_order = (f"NEO-{datetime.datetime.now():%Y%m%d%H%M%S}-"
                           f"{random.randint(0, 0xFFFF):04x}")
        self._pay_left = int(PAYMENT_TIMEOUT_MINUTES) * 60
        if kind == "session":
            self._payment_info = None
        self.pay_sub.setText(subtitle)
        self.pay_amount.setText(_rp(amount))
        self.pay_qr.clear()
        self.pay_qr.setText("Menyiapkan QR…")
        self.pay_status.setText("Bisa dibayar dengan GoPay, OVO, DANA, ShopeePay, LinkAja, "
                                "atau m-banking yang mendukung QRIS")
        self.pay_timer_lbl.setText("")
        self.btn_pay_mock.setVisible(self.qris.mock and SHOW_MOCK_PAY_BUTTON)
        self.btn_pay_cancel.show()
        self.stack.setCurrentIndex(self.SCREEN_PAYMENT)
        order = self._pay_order

        def _work():
            try:
                res = self.qris.charge(order, amount)
                png = None
                if not res.get("qr_string") and res.get("qr_url"):
                    import urllib.request
                    with urllib.request.urlopen(res["qr_url"], timeout=15) as r:
                        png = r.read()
                self._ui(lambda: self._payment_ready(token, res, png))
            except Exception as e:
                LOG.error(f"[QRIS] charge failed: {e}")
                self._ui(lambda e=e: self._payment_failed(token, f"Pembayaran tidak tersedia: {e}"))
        threading.Thread(target=_work, daemon=True).start()

    def _payment_ready(self, token, res, png):
        if token != self._pay_token:
            return
        self._set_payment_qr(text=res.get("qr_string"), png_bytes=png)
        if self.qris.mock:
            self.pay_status.setText("MODE DEMO — QR ini bukan pembayaran asli "
                                    "(key QRIS belum diisi)")
        self._pay_tick.start()
        self._payment_tick()

    def _payment_tick(self):
        """Every second: countdown; every 2 s: ask Midtrans for the status."""
        if self.stack.currentIndex() != self.SCREEN_PAYMENT:
            self._pay_tick.stop()
            return
        self._pay_left -= 1
        m, s_ = divmod(max(0, self._pay_left), 60)
        self.pay_timer_lbl.setText(f"Berlaku {m:02d}:{s_:02d}")
        if self._pay_left <= 0:
            # Time is up: stop showing the QR, but keep checking a little longer, so a
            # payment made in the last seconds is not lost (Midtrans' QR is cancelled right
            # away; BCA's stays valid longer and is then watched in the background).
            if self._pay_left == 0:
                order = self._pay_order
                threading.Thread(target=lambda: self.qris.cancel(order), daemon=True).start()
                self.pay_qr.clear()
                self.pay_qr.setText("Mengecek pembayaran…")
            self.pay_timer_lbl.setText("Waktu habis")
            if self._pay_left <= -int(getattr(self.qris, "GRACE_S", 6)):
                self._pay_tick.stop()
                self._payment_failed(self._pay_token, "Waktu pembayaran habis")
                return
        if self._pay_left % 2 == 0 and not self._pay_polling:
            self._pay_polling = True
            token, order = self._pay_token, self._pay_order

            def _poll():
                try:
                    st = self.qris.status(order)
                except Exception as e:
                    LOG.warning(f"[QRIS] status check failed: {e}")
                    st = None
                finally:
                    self._pay_polling = False
                if st:
                    self._ui(lambda: self._payment_status(token, st))
            threading.Thread(target=_poll, daemon=True).start()

    def _payment_status(self, token, st):
        if token != self._pay_token or self.stack.currentIndex() != self.SCREEN_PAYMENT:
            return
        if st in QrisClient.PAID:
            self._pay_tick.stop()
            d = self.qris.detail(self._pay_order)
            info = {"order_id": self._pay_order, "amount": self._pay_amount,
                    "provider": self._qris_provider(self._pay_order),
                    # Midtrans' own references: approval_code (when the issuer sends one)
                    # and transaction_id (always), for orders.apprcode.
                    "approval_code": str(d.get("approval_code") or ""),
                    "transaction_id": str(d.get("transaction_id") or ""),
                    "issuer": str(d.get("issuer") or ""),
                    "mock": self.qris.mock,
                    "mode": "mock" if self.qris.mock else
                    ("production" if self.qris.production else "sandbox")}
            if self._pay_kind == "extras":
                self._extras_payment_info = dict(info, detail=self.pay_sub.text())
            elif self._pay_kind == "bonus":
                self._bonus_payment_info = dict(info, detail=self.pay_sub.text())
            else:
                self._payment_info = info
            LOG.info(f"[QRIS] PAID {self._pay_order} Rp{self._pay_amount} via {info['provider']}"
                     + (" (mock)" if self.qris.mock else ""))
            self.pay_status.setText("Pembayaran diterima. Terima kasih!")
            self.pay_timer_lbl.setText("")
            self.btn_pay_mock.hide()
            self.btn_pay_cancel.hide()
            self._pay_token += 1          # ignore late poll results
            QTimer.singleShot(1200, self._pay_on_paid)
        elif st in QrisClient.FAILED:
            self._pay_tick.stop()
            self._payment_failed(token, "Pembayaran dibatalkan atau kedaluwarsa")

    def _qris_provider(self, order_id):
        """Which QRIS provider took this order ("bca" / "midtrans")."""
        f = getattr(self.qris, "provider_for", None)
        return f(order_id) if f else getattr(self.qris, "PROVIDER", "")

    def _watch_late_payment(self, order, amount):
        """A BCA QR stays payable after the booth gave up (it can't be cancelled):
        keep checking in the background until it expires, and log a late payment
        loudly so the customer can be given a session or a refund."""
        f = getattr(self.qris, "payable_for", None)
        left = f(order) if (f and order) else 0
        if left <= 0:
            return
        qris = self.qris
        LOG.info(f"[QRIS] {order}: QR BCA masih bisa dibayar {left} detik lagi, dicek di belakang")

        def _watch():
            until = time.time() + left + 30
            while time.time() < until and not getattr(self, "_shut_down", False):
                time.sleep(30)
                try:
                    st = qris.status(order)
                except Exception:
                    continue
                if st in qris.PAID:
                    LOG.error(f"[QRIS] DIBAYAR SETELAH LAYAR BAYAR DITUTUP: {order} Rp{amount} "
                              f"via BCA. Customer belum dapat sesi: cek mutasi, beri sesi / refund.")
                    return
                if st in qris.FAILED:
                    return
        threading.Thread(target=_watch, daemon=True).start()

    def _payment_failed(self, token, msg):
        if token != self._pay_token:
            return
        self._watch_late_payment(self._pay_order, getattr(self, "_pay_amount", 0))
        self._pay_token += 1
        self._pay_tick.stop()
        self.pay_qr.clear()
        self.pay_qr.setText("")
        self.pay_status.setText(msg)
        self.pay_timer_lbl.setText({"extras": "Kembali ke pilih frame\u2026",
                                    "bonus": "Kembali ke pilih foto\u2026"}
                                   .get(self._pay_kind, "Kembali ke awal\u2026"))
        self.btn_pay_mock.hide()
        QTimer.singleShot(3500, lambda: (self.stack.currentIndex() == self.SCREEN_PAYMENT)
                          and self._pay_on_abort())

    def _payment_cancel(self):
        order = self._pay_order
        self._pay_token += 1
        self._pay_tick.stop()
        if order:
            threading.Thread(target=lambda: self.qris.cancel(order), daemon=True).start()
            self._watch_late_payment(order, getattr(self, "_pay_amount", 0))
        LOG.info(f"[QRIS] cancelled by customer {order}")
        self._pay_on_abort()

    def _payment_mock_paid(self):
        if self.qris.mock and self._pay_order:
            self.qris.mark_mock_paid(self._pay_order)

    def _goto_code_input(self):
        """Show the code input screen. Called after layout pick."""
        self._code_buffer = ""
        self.code_status.setText(" ")
        self._refresh_code_boxes()
        self.stack.setCurrentIndex(self.SCREEN_CODE)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit_capture_layout()
        self._fit_fp_layout()
        self._fit_lp_layout()
        self._fit_pick_layout()
        if hasattr(self, "stack"):
            self._update_help_btn()

    def _fit_capture_layout(self):
        if not hasattr(self, "capture_screen") or self.capture_screen is None:
            return
        if not self.preview_container or not self.preview_label:
            return
        sw = self.capture_screen.width()
        sh = self.capture_screen.height()
        if sw < 10 or sh < 10:
            return
        if self._top_bar_widget is not None:
            self._top_bar_widget.setGeometry(0, 0, sw, 80)
        pose_idx = len(self.captured_frames) % max(1, self.shots_per_session)
        if pose_idx < len(self.pose_aspects):
            preview_aspect = self.pose_aspects[pose_idx]
        else:
            preview_aspect = 3 / 4
        raw = getattr(self, "_last_uncropped_frame", None)
        if _crop_preview():
            preview_aspect = self._live_pose_aspect()                     # cut to the frame hole
        elif _full_frame() and raw is not None:
            preview_aspect = raw.shape[1] / float(max(1, raw.shape[0]))   # whole camera frame
        N = max(1, min(MAX_SLOTS, self.total_shots))
        thumb_strip_h = 130 if N > 0 else 0
        bottom_pad = 30
        progress_pill_h = 60
        progress_pill_gap = 18
        avail_top = 100
        avail_bot = bottom_pad + progress_pill_h + progress_pill_gap + thumb_strip_h + 16
        avail_h = sh - avail_top - avail_bot
        avail_w = int(sw * 0.86)
        if _side_panel_on():
            avail_w = min(avail_w, sw - 2 * (204 + 52))    # room for the sticker panel
        # Photos taken so far: a grid in a column left of the live view.
        thumb_col_w = max(200, int(sw * 0.13))
        avail_w = min(avail_w, sw - 2 * (thumb_col_w + 24))
        fit_h = avail_h
        fit_w = int(round(fit_h * preview_aspect))
        if fit_w > avail_w:
            fit_w = avail_w
            fit_h = int(round(fit_w / preview_aspect))
        pc_w, pc_h = max(120, fit_w), max(120, fit_h)
        pc_x = (sw - pc_w) // 2
        pc_y = avail_top + (avail_h - pc_h) // 2
        self.preview_container.setGeometry(pc_x, pc_y, pc_w, pc_h)
        rpanel = getattr(self, "ready_panel", None)
        if rpanel is not None:
            # Under the live view, over the (still empty) photo strip.
            rw = min(sw - 80, 860)
            ry = pc_y + pc_h + 14
            rh = max(150, min(200, sh - ry - 16))
            rpanel.setGeometry((sw - rw) // 2, ry, rw, rh)
            rpanel.raise_()
        bar = getattr(self, "cap_sticker_bar", None)
        if bar is not None:
            bar_x = pc_x + pc_w + 28
            bar_w = max(104, min(330, sw - bar_x - 20))
            cols = max(1, min(3, (bar_w + 8) // 104))
            for pk in (self._cap_picker, getattr(self, "_fb_picker", None)):
                if pk and cols != pk["cols"]:
                    pk["cols"] = cols
                    self._show_sticker_cat(pk, pk["cat"])
            bar_w = cols * 104 - 8 + 4
            bar_h = max(200, min(sh - 120, pc_h + 40))
            bar.setGeometry(bar_x, max(90, pc_y + (pc_h - bar_h) // 2), bar_w, bar_h)
            bar.raise_()
        if not self.is_reviewing_final:
            self.preview_label.setGeometry(0, 0, pc_w, pc_h)
        cd_h = int(min(pc_w, pc_h) * 0.45)
        cd_w = max(cd_h, int(pc_w * 0.55))
        cd_font = max(60, int(cd_h * 0.78))
        # No card behind the number (its shadow is set once at build).
        self.countdown_label.setStyleSheet(f"color: white; background: transparent; font-weight: 700; "
                                           f"font-family: '{FONT_MONO}'; font-size: {cd_font}px;")
        self.countdown_label.setFixedSize(cd_w, cd_h)
        self.countdown_label.setGeometry((pc_w - cd_w) // 2, (pc_h - cd_h) // 2, cd_w, cd_h)
        rb_w = int(pc_w * 0.55)
        self.ready_banner.setFixedSize(rb_w, 50)
        self.ready_banner.move((pc_w - rb_w) // 2, int(pc_h * 0.80))
        # Photos taken so far: left of the live view (they used to sit under it, where the
        # phone remote's ready panel covered them). As big as fits, 1-3 columns.
        area_x, area_w = 16, max(80, pc_x - 36)
        title_h = 28
        area_top = pc_y
        area_h = max(120, sh - area_top - (bottom_pad + progress_pill_h + progress_pill_gap) - title_h)
        aspects = [(self.pose_aspects[i % len(self.pose_aspects)] if self.pose_aspects else 3 / 4) or 3 / 4
                   for i in range(N)]
        gap = 10
        best = None
        for cols in (1, 2, 3):
            cw = min(240.0, (area_w - gap * (cols - 1)) / cols)
            rows = [aspects[r * cols:(r + 1) * cols] for r in range((N + cols - 1) // cols)]
            need_h = sum(max(cw / a for a in row) for row in rows) + gap * (len(rows) - 1)
            cw_fit = cw * min(1.0, area_h / need_h) if need_h > 0 else cw
            if best is None or cw_fit > best[0] + 0.5:
                best = (cw_fit, cols)
        cw, cols = best
        grid_w = cols * cw + gap * (cols - 1)
        gx0 = area_x + (area_w - grid_w) / 2.0
        title = getattr(self, "cap_thumbs_title", None)
        if title is not None:
            title.setGeometry(int(gx0), area_top, max(80, int(grid_w)), title_h - 6)
            title.setVisible(N > 0)
        for s in self.slot_widgets:
            s.setVisible(False)
        y = area_top + title_h
        for r in range((N + cols - 1) // cols):
            idx = list(range(r * cols, min(N, (r + 1) * cols)))
            row_h = max(cw / aspects[i] for i in idx)
            for c, i in enumerate(idx):
                sh_i = cw / aspects[i]
                self.slot_widgets[i].setGeometry(int(gx0 + c * (cw + gap)), int(y + (row_h - sh_i) / 2),
                                                 max(30, int(cw)), max(30, int(sh_i)))
                self.slot_widgets[i].setVisible(True)
            y += row_h + gap
        for slot in self.slot_widgets:
            if not slot.isVisible():
                continue
            sw_s = slot.width(); sh_s = slot.height()
            slot.placeholder_text.setGeometry(0, 0, sw_s, sh_s)
            if slot.image_label is not None:
                slot.image_label.setGeometry(2, 2, sw_s - 4, sh_s - 4)
        pp_w = 270 + 34 * min(self.total_shots, len(self.progress_dots))
        pp_h = progress_pill_h
        self.progress_pill.setGeometry((sw - pp_w) // 2, sh - pp_h - bottom_pad, pp_w, pp_h)
        rv_w = 540
        rv_h = 100
        self.review_widget.setGeometry((sw - rv_w) // 2, sh - pp_h - bottom_pad - rv_h - 12, rv_w, rv_h)

    def _on_cam_frame(self, frame, raw_frame, is_cropped):
        """Camera thread -> GUI. Keep only the newest frame and handle it once
        the GUI is free: when a frame takes longer than the camera's interval,
        older frames are dropped instead of piling up (no growing delay)."""
        self._cam_pending = (frame, raw_frame, is_cropped)
        if not getattr(self, "_cam_drain_queued", False):
            self._cam_drain_queued = True
            QTimer.singleShot(0, self._drain_cam_frame)

    def _drain_cam_frame(self):
        self._cam_drain_queued = False
        item, self._cam_pending = getattr(self, "_cam_pending", None), None
        if item is not None:
            self._update_preview(*item)

    def _update_preview(self, frame, raw_frame, is_cropped):
        if CONFIG.get("mirror", True):
            # Selfie view: customer's left on the left. Applied here so the
            # preview, webcam stills, BTS and moving clips all match.
            frame = cv2.flip(frame, 1)
            raw_frame = cv2.flip(raw_frame, 1)
        self.last_raw_frame = frame
        self._last_uncropped_frame = raw_frame
        self._cam_frame_seen = True
        if (self.session_started and not self._cam_warming
                and not getattr(self, "_ready_mode", False)
                and not self.is_reviewing and not self.is_reviewing_final):
            now = time.perf_counter()
            min_dt = 1.0 / max(self.video_fps, 1)
            if now - self._last_record_ts >= min_dt:
                self._last_record_ts = now
                rh, rw = raw_frame.shape[:2]
                target_short = self.video_short_side
                if rh <= rw:
                    new_h = target_short
                    new_w = int(round(rw * (target_short / rh)))
                else:
                    new_w = target_short
                    new_h = int(round(rh * (target_short / rw)))
                if new_w % 2: new_w -= 1
                if new_h % 2: new_h -= 1
                small = pack_video_frame(
                    cv2.resize(raw_frame, (new_w, new_h), interpolation=cv2.INTER_AREA))
                bts_cap = int(self.video_fps * 60.0)
                if len(self.bts_buffer) < bts_cap:
                    self.bts_buffer.append(small)
                self.rolling_buffer.append(small)
                max_rolling = int(self.video_fps * self.moving_clip_s) + 2
                if len(self.rolling_buffer) > max_rolling:
                    self.rolling_buffer = self.rolling_buffer[-max_rolling:]
        if self.is_reviewing or self.is_reviewing_final:
            return
        if self.stack.currentIndex() != self.SCREEN_CAPTURE:
            return
        w = self.preview_label.width()
        h = self.preview_label.height()
        if w < 10 or h < 10:
            self._fit_capture_layout()
            w = self.preview_label.width()
            h = self.preview_label.height()
        if w < 10 or h < 10:
            return
        if _crop_preview() and not is_cropped:
            # Only the part that fills the frame hole (the photo itself stays whole);
            # the box takes this pose's shape when it changes.
            pa = self._live_pose_aspect()
            frame = center_crop_to_aspect(frame, pa)
            is_cropped = True
            if abs(pa - getattr(self, "_fit_cam_aspect", 0.0)) > 0.01:
                self._fit_cam_aspect = pa
                self._fit_capture_layout()
                w, h = self.preview_label.width(), self.preview_label.height()
        if _full_frame() and not is_cropped:
            # The live view box follows the camera's own shape once it is known.
            fa = frame.shape[1] / float(max(1, frame.shape[0]))
            if abs(fa - getattr(self, "_fit_cam_aspect", 0.0)) > 0.01:
                self._fit_cam_aspect = fa
                self._fit_capture_layout()
                w, h = self.preview_label.width(), self.preview_label.height()
        fx_t0 = time.perf_counter()
        mesh_faces = None                  # beauty's face mesh for this frame, reused by stickers
        if getattr(self, "beauty_on", False) and _beauty_on("live"):
            # Retouch at about the size shown (fast), only what the guest sees;
            # smaller still when this PC can't keep up (see _live_cap below).
            cap = getattr(self, "_live_cap", 1280)
            fs = min(1.0, min(max(w, h), cap) / float(max(frame.shape[:2])))
            if fs < 0.95:
                frame = cv2.resize(frame, (max(1, int(frame.shape[1] * fs)), max(1, int(frame.shape[0] * fs))),
                                   interpolation=cv2.INTER_AREA)
            self._bty_n = getattr(self, "_bty_n", 0) + 1
            faces = getattr(self, "_bty_faces", None)
            if faces is None or self._bty_n % 2 or getattr(self, "_bty_shape", None) != frame.shape:
                faces = beauty.find_faces(frame, live=True)          # every other frame
                self._bty_faces, self._bty_shape = faces, frame.shape
            frame = beauty.beautify(frame, _beauty_level(), faces=faces, live=True)
            mesh_faces = faces
        sid = getattr(self, "sticker_id", "")
        if sid and _stickers_on("live"):
            if max(frame.shape[:2]) > getattr(self, "_live_cap", 1280):
                fs = getattr(self, "_live_cap", 1280) / float(max(frame.shape[:2]))
                frame = cv2.resize(frame, (max(1, int(frame.shape[1] * fs)), max(1, int(frame.shape[0] * fs))),
                                   interpolation=cv2.INTER_AREA)
                mesh_faces = None                            # points were for the bigger frame
            found = stickers.faces_from_mesh(mesh_faces) if mesh_faces is not None else None
            frame = self._stk_tracker.draw(frame, sid, found)   # what the guest sees, not saved
        frame = self._live_costar(frame, is_cropped)
        fx_dt = time.perf_counter() - fx_t0
        if fx_dt > 0.002:
            # Effects time per frame (smoothed). Over ~45 ms the live view would
            # stutter: work on a smaller picture; plenty of room: go back up.
            # Waits 10 frames after each change (and at the start: the first
            # frames include loading the face models).
            n = getattr(self, "_live_fx_n", 0) + 1
            ema = 0.8 * getattr(self, "_live_fx_ema", fx_dt) + 0.2 * fx_dt
            self._live_fx_n, self._live_fx_ema = n, ema
            cap = getattr(self, "_live_cap", 1280)
            if n >= 10 and ema > 0.045 and cap > 480:
                self._live_cap, self._live_fx_n = max(480, int(cap * 0.8)), 0
                LOG.info(f"[LIVE] effects {ema * 1000:.0f} ms/frame -> working size {self._live_cap}px")
            elif n >= 10 and ema < 0.018 and cap < 1280:
                self._live_cap, self._live_fx_n = min(1280, int(cap * 1.15)), 0
        rgb  = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
        qimg = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format_RGB888)
        pixmap = QPixmap.fromImage(qimg).scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        if _full_frame() and not is_cropped:
            self._draw_frame_guide(pixmap)
        self.preview_label.setPixmap(pixmap)

    def _live_pose_aspect(self):
        """Width / height of the frame hole the photo being shot goes into."""
        pose_idx = (self.current_step - 1) % max(1, self.shots_per_session)
        a = self.pose_aspects[pose_idx] if pose_idx < len(self.pose_aspects) else None
        return a or 3 / 4

    def _draw_frame_guide(self, pixmap):
        """Full-frame shooting: mark the part that fills the frame hole when the
        photo is not moved (outside dimmed, thin corners on the edge)."""
        pose_idx = (self.current_step - 1) % max(1, self.shots_per_session)
        aspect = self.pose_aspects[pose_idx] if pose_idx < len(self.pose_aspects) else 3 / 4
        pw, ph = pixmap.width(), pixmap.height()
        if pw / float(ph) > aspect:
            gw, gh = ph * aspect, float(ph)
        else:
            gw, gh = float(pw), pw / aspect
        gx, gy = (pw - gw) / 2.0, (ph - gh) / 2.0
        if gw >= pw - 2 and gh >= ph - 2:
            return
        p = QPainter(pixmap)
        dim = QColor(0, 0, 0, 90)
        p.fillRect(QRectF(0, 0, pw, gy), dim)
        p.fillRect(QRectF(0, gy + gh, pw, ph - gy - gh), dim)
        p.fillRect(QRectF(0, gy, gx, gh), dim)
        p.fillRect(QRectF(gx + gw, gy, pw - gx - gw, gh), dim)
        pen = p.pen()
        pen.setColor(QColor(255, 255, 255, 220))
        pen.setWidthF(2.0)
        p.setPen(pen)
        L = min(gw, gh) * 0.08
        for x, y, dx, dy in ((gx, gy, 1, 1), (gx + gw, gy, -1, 1),
                             (gx, gy + gh, 1, -1), (gx + gw, gy + gh, -1, -1)):
            p.drawLine(QPointF(x, y), QPointF(x + dx * L, y))
            p.drawLine(QPointF(x, y), QPointF(x, y + dy * L))
        p.end()

    def _load_frames(self):
        paths = sorted(FRAME_DIR.glob("*.png"))
        self.frame_paths = list(paths)
        while self.frame_strip.count():
            item = self.frame_strip.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()
        self.frame_buttons = []
        self.frame_strip.addStretch()
        for i, path in enumerate(self.frame_paths):
            card = QPushButton()
            card.setFixedSize(QSize(140, 200))
            card.setCursor(Qt.PointingHandCursor)
            pix = QPixmap(str(path)).scaled(124, 184, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            card.setIcon(QIcon(pix))
            card.setIconSize(QSize(124, 184))
            card.setStyleSheet(self._frame_card_style(selected=False))
            card.clicked.connect(partial(self._on_frame_selected, path, card))
            check = QLabel("✓", card)
            check.setAlignment(Qt.AlignCenter)
            check.setFixedSize(34, 34)
            check.setStyleSheet(f"background: {COLORS['success']}; color: white; font-size: 20px; font-weight: 900; border-radius: 17px; border: 2px solid white;")
            check.move(card.width() - 40, 6)
            check.hide()
            card.check_label = check
            self.frame_strip.insertWidget(self.frame_strip.count() - 1, card)
            self.frame_buttons.append(card)
        self.frame_strip.addStretch()
        if self.frame_paths:
            self.overlay_path = self.frame_paths[0]
            if self.frame_buttons:
                QTimer.singleShot(0, lambda: self._set_selected_frame_button(0))

    @staticmethod
    def _frame_card_style(selected):
        if selected:
            return f"""
                QPushButton {{
                    background: white;
                    border: 3px solid {COLORS['yellow']};
                    border-radius: 12px;
                    padding: 8px;
                }}
            """
        return """
            QPushButton {
                background: white;
                border: 3px solid transparent;
                border-radius: 12px;
                padding: 8px;
            }
            QPushButton:hover { border-color: #FFC2D8; }
        """

    def _set_selected_frame_button(self, idx):
        for i, b in enumerate(self.frame_buttons):
            b.setStyleSheet(self._frame_card_style(selected=(i == idx)))
            check = getattr(b, "check_label", None)
            if check is not None:
                if i == idx:
                    check.move(b.width() - check.width() - 6, 6)
                    check.show()
                    check.raise_()
                else:
                    check.hide()

    def _ensure_fp_slots(self, n):
        """Photo tiles of the frame screen, made as needed (every shot of a
        long remote session gets one)."""
        while len(self.fp_slot_widgets) < n:
            i = len(self.fp_slot_widgets)
            slot = QPushButton(self.fp_slot_host)
            slot.setCursor(Qt.PointingHandCursor)
            slot.setStyleSheet(self._fp_slot_style("frame"))
            slot.clicked.connect(partial(self._on_fp_slot_clicked, i))
            ph = QLabel(f"{i+1}", slot)
            ph.setAlignment(Qt.AlignCenter)
            ph.setAttribute(Qt.WA_TransparentForMouseEvents)
            ph.setStyleSheet(f"color: {COLORS['pink']}; font-size: 26px; font-weight: 800; font-family: '{FONT_DISPLAY}'; background: transparent; border: none;")
            slot.placeholder_text = ph
            slot.image_label = None
            badge = QLabel("", slot)
            badge.setAlignment(Qt.AlignCenter)
            badge.setAttribute(Qt.WA_TransparentForMouseEvents)
            slot.badge = badge
            ring = QLabel(slot)
            ring.setAttribute(Qt.WA_TransparentForMouseEvents)
            ring.setStyleSheet(f"background: transparent; border: 6px solid {COLORS['yellow']}; "
                               f"border-radius: 14px;")
            ring.hide()
            slot.sel_ring = ring
            self._add_shadow(slot, blur=14, y_offset=3, alpha=80)
            slot.hide()
            self.fp_slot_widgets.append(slot)

    def _on_frame_selected(self, path, button):
        self.overlay_path = path
        try:
            idx = self.frame_buttons.index(button)
        except ValueError:
            idx = -1
        if idx >= 0:
            self._set_selected_frame_button(idx)
        if self.stack.currentIndex() == self.SCREEN_FRAMES:
            self._fit_fp_layout()            # preview box follows the frame's shape

    def _fp_items(self):
        """Photos for the frame-picker column, in order: the first
        shots_per_session go into the frame, then the other picks (favorites),
        then every other shot of the session (all can still be swapped in)."""
        if self.pick_pool and self.all_shots:
            return [self.all_shots[i] for i in self.pick_pool if 0 <= i < len(self.all_shots)]
        return list(self.captured_frames)

    def _apply_pool_order(self):
        """Derive the frame's photos/clips from pick_pool (frame order first)."""
        N = self.shots_per_session
        pool = list(self.pick_pool)
        keep = self.pick_keep if 0 < self.pick_keep <= len(pool) else len(pool)
        self.picked_indices = pool[:keep]   # what the customer keeps (file names, upload)
        self.captured_frames = [self.all_shots[i] for i in pool[:N]]
        self.moving_clips = [self.all_clips[i] if i < len(self.all_clips) else None
                             for i in pool[:N]]

    @staticmethod
    def _fp_slot_style(kind):
        border = "white" if kind == "frame" else "transparent"
        bg = "rgba(255,255,255,0.75)" if kind == "spare" else "white"
        return (f"QPushButton {{ background: {bg}; border: 2px solid {border}; "
                f"border-radius: 14px; }} QPushButton:hover {{ border-color: #FFC2D8; }}")

    def _style_fp_slots(self):
        N = self.shots_per_session
        sel = getattr(self, "_fp_sel", None)
        for idx, slot in enumerate(self.fp_slot_widgets):
            if not slot.isVisible():
                continue
            kind = "frame" if idx < N else "spare"
            slot.setStyleSheet(self._fp_slot_style(kind))
            slot.sel_ring.setGeometry(0, 0, slot.width(), slot.height())
            slot.sel_ring.setVisible(idx == sel)
            slot.sel_ring.raise_()
            b = slot.badge
            if idx >= N:                     # below the frame photos: no label
                b.hide()
                continue
            b.setText(str(idx + 1))
            b.setStyleSheet(f"background: {COLORS['pink']}; color: white; font-size: 16px; "
                            f"font-weight: 900; border-radius: 15px; border: 2px solid white;")
            b.resize(30, 30)
            b.show()
            b.move(6, 6)
            b.raise_()

    def _on_fp_slot_clicked(self, idx):
        items = self._fp_items()
        if idx >= len(items) or not self.pick_pool:
            return
        sel = self._fp_sel
        if sel is None:
            self._fp_sel = idx
            self._style_fp_slots()
            return
        self._fp_sel = None
        if sel != idx and sel < len(self.pick_pool):
            p = self.pick_pool
            p[sel], p[idx] = p[idx], p[sel]
            self._apply_pool_order()
            LOG.info(f"[FRAME] reorder -> {[i + 1 for i in p]}")
            self._populate_fp_slots()
            N = self.shots_per_session
            if sel < N or idx < N:
                self._render_fp_preview()
        self._style_fp_slots()

    def _fp_thumb(self, shot_key, frame, w, h):
        flt = getattr(self, "current_filter", "none")
        adj = (getattr(self, "_adjust", None) or {}).get(shot_key)
        key = (shot_key, flt, w, h, adj, self._sticker_of(frame), self._costar_of(frame),
               bool(getattr(self, "beauty_on", False)))
        frame = self._with_sticker(frame)
        pix = self._fp_thumb_cache.get(key)
        if pix is not None:
            return pix
        # Downscale before beautify/filter: thumbnails don't need full res.
        if adj is not None:
            frame = crop_adjusted(frame, 2 * w, 2 * h, adj)
        fh, fw = frame.shape[:2]
        sc = min(1.0, 2.0 * max(w / max(1, fw), h / max(1, fh)))
        src = frame
        if sc < 1.0:
            src = cv2.resize(frame, (max(1, int(fw * sc)), max(1, int(fh * sc))),
                             interpolation=cv2.INTER_AREA)
        if flt and flt != "none":
            src = apply_filter(src, flt)
        rgb = np.ascontiguousarray(cv2.cvtColor(src, cv2.COLOR_BGR2RGB))
        qimg = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format_RGB888)
        pix = QPixmap.fromImage(qimg).scaled(w, h, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
        if pix.width() > w or pix.height() > h:
            pix = pix.copy((pix.width() - w) // 2, (pix.height() - h) // 2, w, h)
        self._fp_thumb_cache[key] = pix
        return pix

    def _populate_fp_slots(self):
        items = self._fp_items()
        keys = list(self.pick_pool) if (self.pick_pool and self.all_shots) else \
            [f"c{i}" for i in range(len(items))]
        for idx, slot in enumerate(self.fp_slot_widgets):
            if slot.image_label is not None:
                slot.image_label.deleteLater()
                slot.image_label = None
            if idx < len(items):
                slot.placeholder_text.hide()
                sw_s = max(slot.width() - 4, 10)
                sh_s = max(slot.height() - 4, 10)
                if sw_s < 20 or sh_s < 20:
                    continue
                pix = self._fp_thumb(keys[idx], items[idx], sw_s, sh_s)
                img_lbl = QLabel(slot)
                img_lbl.setAlignment(Qt.AlignCenter)
                img_lbl.setAttribute(Qt.WA_TransparentForMouseEvents)
                img_lbl.setStyleSheet("background: transparent; border: none; border-radius: 12px;")
                img_lbl.setPixmap(pix)
                img_lbl.setGeometry(2, 2, sw_s, sh_s)
                img_lbl.show()
                slot.image_label = img_lbl
        self._style_fp_slots()

    def _fp_preview_tapped(self, pos):
        pix = self.fp_preview.pixmap()
        wh = getattr(self, "_fp_canvas_wh", None)
        if pix is None or pix.isNull() or not wh:
            return
        # The pixmap is centred in the label.
        ox = (self.fp_preview.width() - pix.width()) / 2.0
        oy = (self.fp_preview.height() - pix.height()) / 2.0
        cx = (pos.x() - ox) * wh[0] / float(pix.width())
        cy = (pos.y() - oy) * wh[1] / float(pix.height())
        for rect, pose_idx in getattr(self, "_fp_hits", []):
            x, y, w, h = rect
            if x <= cx <= x + w and y <= cy <= y + h:
                self._open_adjust(pose_idx, rect)
                return

    def _render_fp_preview(self):
        try:
            canvas = self._build_final_canvas(with_decos=False)   # added stickers: painted below
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Gagal render: {e}")
            return
        if canvas is None:
            return
        self.temp_canvas = canvas
        ow, oh = canvas.size
        cw = self.fp_preview_container.width()
        ch = self.fp_preview_container.height()
        if cw < 10 or ch < 10:
            return
        target = ow / oh
        new_h = ch
        new_w = int(new_h * target)
        if new_w > cw:
            new_w = cw
            new_h = int(new_w / target)
        nx = (cw - new_w) // 2
        ny = (ch - new_h) // 2
        self.fp_preview.setGeometry(nx, ny, new_w, new_h)
        rgb = canvas.convert("RGB")
        data = rgb.tobytes("raw", "RGB")
        qimg = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format_RGB888)
        pix = QPixmap.fromImage(qimg).scaled(new_w, new_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        self._fp_base_pix = pix
        self._paint_fp_preview()

    # ---- stickers added on the frame screen ("decos") --------------------
    # self.decos: [{"file", "x", "y", "w", "rot"}], x / y = centre as a share of
    # the print's width / height, w = width as a share of the print's width.

    def _deco_pixmap(self, file, width):
        """The sticker picture, width px wide (0 = as stored). Cached."""
        cache = self.__dict__.setdefault("_deco_pm_cache", {})
        key = (file, int(width))
        pm = cache.get(key)
        if pm is None:
            full = cache.get((file, 0))
            if full is None:
                full = QPixmap(stickers.file_path(file))
                cache[(file, 0)] = full
            if full.isNull() or int(width) <= 0:
                return full
            if len(cache) > 80:
                cache.clear()
                cache[(file, 0)] = full
            pm = full.scaledToWidth(max(2, int(width)), Qt.SmoothTransformation)
            cache[key] = pm
        return pm

    def _deco_geom(self, d, pw, ph):
        """(centre x, centre y, width, height) of a deco on a pw x ph preview."""
        pm = self._deco_pixmap(d["file"], 0)
        ratio = pm.height() / float(max(1, pm.width())) if not pm.isNull() else 1.0
        w = d["w"] * pw
        return d["x"] * pw, d["y"] * ph, w, w * ratio

    def _paint_fp_preview(self):
        base = getattr(self, "_fp_base_pix", None)
        if base is None or base.isNull():
            return
        pm = QPixmap(base)
        decos = getattr(self, "decos", []) or []
        sel = getattr(self, "_deco_sel", -1)
        if decos:
            p = QPainter(pm)
            p.setRenderHint(QPainter.SmoothPixmapTransform, True)
            p.setRenderHint(QPainter.Antialiasing, True)
            for i, d in enumerate(decos):
                cx, cy, w, h = self._deco_geom(d, pm.width(), pm.height())
                p.save()
                p.translate(cx, cy)
                p.rotate(d.get("rot", 0))
                p.drawPixmap(int(-w / 2), int(-h / 2), self._deco_pixmap(d["file"], w))
                if i == sel:
                    pen = QPen(QColor(COLORS["pink"]), 3, Qt.DashLine)
                    p.setPen(pen)
                    p.setBrush(Qt.NoBrush)
                    p.drawRect(int(-w / 2) - 4, int(-h / 2) - 4, int(w) + 8, int(h) + 8)
                p.restore()
            p.end()
        self.fp_preview.setPixmap(pm)
        for b in getattr(self, "_deco_tool_btns", []):
            b.setEnabled(0 <= sel < len(decos))

    def _deco_hit(self, pos):
        """Index of the top deco under a point on the preview, or -1."""
        pix = self.fp_preview.pixmap()
        if pix is None or pix.isNull():
            return -1
        ox = (self.fp_preview.width() - pix.width()) / 2.0
        oy = (self.fp_preview.height() - pix.height()) / 2.0
        px, py = pos.x() - ox, pos.y() - oy
        decos = getattr(self, "decos", []) or []
        for i in range(len(decos) - 1, -1, -1):
            cx, cy, w, h = self._deco_geom(decos[i], pix.width(), pix.height())
            a = -math.radians(decos[i].get("rot", 0))
            dx, dy = px - cx, py - cy
            lx, ly = dx * math.cos(a) - dy * math.sin(a), dx * math.sin(a) + dy * math.cos(a)
            pad = 10                                           # a little easier to grab
            if abs(lx) <= w / 2 + pad and abs(ly) <= h / 2 + pad:
                return i
        return -1

    def _fp_deco_event(self, event):
        """Press / drag / release on the frame preview. True = handled here (no
        photo tap)."""
        et = event.type()
        decos = self.__dict__.setdefault("decos", [])
        pix = self.fp_preview.pixmap()
        if et == QEvent.MouseButtonPress:
            i = self._deco_hit(event.pos())
            if i >= 0:
                # Bring to front, remember where it was grabbed.
                decos.append(decos.pop(i))
                self._deco_sel = len(decos) - 1
                d = decos[-1]
                pw, ph = max(1, pix.width()), max(1, pix.height())
                self._deco_drag = (event.pos(), d["x"], d["y"], pw, ph)
                self._paint_fp_preview()
                return True
            if getattr(self, "_deco_sel", -1) >= 0:
                self._deco_sel = -1                      # tap outside: just unselect
                self._deco_swallow = True
                self._paint_fp_preview()
                return True
            return False
        if et == QEvent.MouseMove and getattr(self, "_deco_drag", None):
            start, x0, y0, pw, ph = self._deco_drag
            d = decos[self._deco_sel]
            d["x"] = min(1.0, max(0.0, x0 + (event.pos().x() - start.x()) / float(pw)))
            d["y"] = min(1.0, max(0.0, y0 + (event.pos().y() - start.y()) / float(ph)))
            self._paint_fp_preview()
            return True
        if et == QEvent.MouseButtonRelease:
            if getattr(self, "_deco_drag", None) or getattr(self, "_deco_swallow", False):
                self._deco_drag = None
                self._deco_swallow = False
                return True
        return False

    def _add_deco(self, file):
        decos = self.__dict__.setdefault("decos", [])
        if len(decos) >= 15:
            return
        k = len(decos)
        decos.append({"file": file, "x": 0.5 + ((k % 3) - 1) * 0.12,
                      "y": 0.45 + (((k // 3) % 3) - 1) * 0.1, "w": 0.24, "rot": 0})
        self._deco_sel = len(decos) - 1
        LOG.info(f"[DECO] + {file}")
        self._paint_fp_preview()

    def _deco_scale(self, k):
        if 0 <= getattr(self, "_deco_sel", -1) < len(self.decos):
            d = self.decos[self._deco_sel]
            d["w"] = min(1.2, max(0.06, d["w"] * k))
            self._paint_fp_preview()

    def _deco_rotate(self):
        if 0 <= getattr(self, "_deco_sel", -1) < len(self.decos):
            d = self.decos[self._deco_sel]
            d["rot"] = (d.get("rot", 0) + 15) % 360
            self._paint_fp_preview()

    def _deco_delete(self):
        if 0 <= getattr(self, "_deco_sel", -1) < len(self.decos):
            self.decos.pop(self._deco_sel)
            self._deco_sel = -1
            self._paint_fp_preview()

    def _fit_fp_layout(self):
        if not hasattr(self, "frames_screen") or self.frames_screen is None:
            return
        sw = self.frames_screen.width()
        sh = self.frames_screen.height()
        if sw < 10 or sh < 10:
            return
        self._fp_title.setGeometry(0, 36, sw, 64)
        self._fp_sub.setGeometry(0, 104, sw, 40)
        strip_h = 220
        bottom_pad = 24
        strip_y = sh - strip_h - bottom_pad
        nav_h = 56
        btn_w_back = max(180, self.btn_back_picker.sizeHint().width())
        btn_w_next = max(180, self.btn_continue.sizeHint().width())
        self.btn_back_picker.setFixedHeight(nav_h)
        self.btn_continue.setFixedHeight(nav_h)
        self.btn_back_picker.resize(btn_w_back, nav_h)
        self.btn_continue.resize(btn_w_next, nav_h)
        self.btn_back_picker.move(24, 24)
        self.btn_continue.move(sw - btn_w_next - 24, 24)
        self.btn_back_picker.raise_()
        self.btn_continue.raise_()
        self.frame_strip_scroll.setGeometry(40, strip_y, sw - 80, strip_h)
        top_y = max(150, nav_h + 48)
        avail_h = strip_y - top_y - 16
        filter_w = 280
        filter_x = sw - filter_w - 24
        filter_y = top_y
        filter_h = strip_y - filter_y - 16
        if hasattr(self, "chk_indiv_fx"):
            chk_h = 64
            filter_h -= chk_h + 14
            self.chk_indiv_fx.setGeometry(filter_x, filter_y + filter_h + 14, filter_w, chk_h)
            self.chk_indiv_fx.raise_()
        if hasattr(self, "extra_card"):
            if self._max_extra_prints() > 0:
                card_h = 216
                filter_h -= card_h + 14
                self.extra_card.setGeometry(filter_x, filter_y + filter_h + 14, filter_w, card_h)
                self.extra_card.show()
                self.extra_card.raise_()
            else:
                self.extra_card.hide()
        self.filter_panel_scroll.setGeometry(filter_x, filter_y, filter_w, filter_h)
        self.filter_panel_scroll.raise_()
        for _fid, _btn in (getattr(self, "filter_cards", {}) or {}).items():
            _btn.setFixedHeight(72)
        if hasattr(self, "filter_panel_title"):
            self.filter_panel_title.setStyleSheet(
                "color: #7A6488; font-size: 18px; font-weight: 800; "
                "letter-spacing: 4px; background: transparent; padding: 4px 4px 8px 4px;"
            )
        self.btn_back_picker.hide()
        # Preview: the frame's own shape, ~12% bigger than the old fixed 3:4 box.
        target_ratio = 3 / 4
        try:
            if getattr(self, "overlay_path", None):
                with Image.open(self.overlay_path) as _im:
                    target_ratio = _im.width / float(max(1, _im.height))
        except Exception:
            pass
        pc_h = int(avail_h * 1.0)
        pc_w = int(pc_h * target_ratio)
        max_pc_w = int(sw * 0.38)
        if pc_w > max_pc_w:
            pc_w = max_pc_w
            pc_h = int(pc_w / target_ratio)
        pc_x = (sw - pc_w) // 2
        pc_y = top_y + (avail_h - pc_h) // 2
        self.fp_preview_container.setGeometry(pc_x, pc_y, pc_w, pc_h)
        N = max(1, min(MAX_SLOTS, self.shots_per_session))
        items = self._fp_items()
        P = max(N, len(items))
        self._ensure_fp_slots(P)
        # Photos: two columns, every tile the same size (frame photos first).
        cols = 2
        side_margin = 32
        gap = 12
        pad = 10
        l_area_x = side_margin
        l_area_w = max(160, pc_x - 30 - l_area_x)
        hint_h = 32
        col_y = top_y + hint_h
        col_h = (strip_y - 16) - col_y
        self.fp_slot_hint.setGeometry(l_area_x, top_y, l_area_w, hint_h - 4)
        self.fp_slot_hint.setVisible(len(items) > 1)
        self.fp_slot_hint.setText("Ketuk 2 foto untuk tukar  \u00b7  geser ke bawah: foto lain"
                                  if len(items) > 2 * ((N + 1) // 2) else
                                  "Ketuk 2 foto untuk tukar posisi")
        tile_aspect = self.pose_aspects[0] if self.pose_aspects else 3 / 4
        bar_w = 14
        tile_w = min(260, (l_area_w - 2 * pad - gap - bar_w) // cols)
        rows_frame = (N + cols - 1) // cols
        max_tile_h = (col_h - 2 * pad - gap * (rows_frame - 1)) // max(1, rows_frame)
        tile_h = int(tile_w / max(0.1, tile_aspect))
        if tile_h > max_tile_h:             # the frame photos fit without scrolling
            tile_h = max(60, max_tile_h)
            tile_w = int(tile_h * tile_aspect)
        rows = (P + cols - 1) // cols
        host_w = cols * tile_w + (cols - 1) * gap + 2 * pad
        stack_h = rows * tile_h + (rows - 1) * gap + 2 * pad
        col_w = min(l_area_w, host_w + bar_w)
        self.fp_slot_scroll.setGeometry(l_area_x + (l_area_w - col_w) // 2, col_y, col_w, col_h)
        self.fp_slot_host.resize(host_w, max(stack_h, col_h))
        for s_ in self.fp_slot_widgets:
            s_.setVisible(False)
        for i in range(P):
            r, c = divmod(i, cols)
            self.fp_slot_widgets[i].setGeometry(pad + c * (tile_w + gap), pad + r * (tile_h + gap),
                                                tile_w, tile_h)
            self.fp_slot_widgets[i].setVisible(True)
        for slot in self.fp_slot_widgets:
            sw_s = slot.width(); sh_s = slot.height()
            slot.placeholder_text.setGeometry(0, 0, sw_s, sh_s)
            if slot.image_label is not None:
                slot.image_label.setGeometry(2, 2, sw_s - 4, sh_s - 4)
        self._populate_fp_slots()
        self._render_fp_preview()

    @property
    def total_shots(self):
        """Layout poses + bonus shots (capped by the slot widgets we have)."""
        n = max(1, int(self.shots_per_session))
        if getattr(self, "_remote_planned", False):
            return max(n, _cap_int("remote_max_photos", 20, 1, 60))
        return min(MAX_SLOTS, n + max(0, int(getattr(self, "extra_shots", 0) or 0)))

    def _start_session(self):
        self._tips_seen = set()
        self.extra_shots = max(0, int(CONFIG.get("extra_shots", 0) or 0))
        self._remote_close()
        self._remote_planned = _remote_wanted() and self.web_bridge is not None
        self.all_shots = []
        self._bonus_paid_n = 0
        self._bonus_warned = False
        self.all_clips = []
        self.picked_indices = []
        self.pick_pool = []
        self.pick_keep = 0
        self.retake_shots = []
        self.shot_labels = []
        self.kept_shot_idx = []
        self.extra_prints = 0
        self._refresh_extra_card()
        self.captured_frames = []
        self.current_step = 1
        self.session_started = True
        self._release_camera()       # never reuse a handle from an earlier session
        self._wait_old_cameras()
        self._create_camera()
        self.camera.crop = not _full_frame()
        self._adjust = {}                # photo key -> (zoom, cx, cy) from the frame screen
        self.sticker_id = ""             # face sticker of this session ("" = none)
        self.beauty_on = _beauty_on()    # admin setting only
        self._stk_cache = {}
        self._shot_sticker = {}          # id(photo) -> (photo, sticker id it was taken with)
        self._shot_costar = {}           # id(photo) -> (photo, (set, pose index, hole aspect))
        self.costar_id = ""              # foto bareng set of this session ("" = none)
        self.decos = []                  # stickers added on the frame screen
        self._deco_sel = -1
        self._bty_cache = {}
        self._face_cache = {}
        self._stk_tracker = stickers.LiveTracker(every=2)
        self._sync_sticker_buttons()
        self.current_filter = "none"
        self.bts_buffer = []
        self.rolling_buffer = []
        self.moving_clips = [None] * self.total_shots
        self._pending_moving_clip = None
        self._last_record_ts = 0.0
        self.retakes_used = 0
        self.temp_canvas = None
        self.is_reviewing = False
        self.is_reviewing_final = False
        self._reset_slots()
        self._update_progress_dots()
        self.preview_label.setStyleSheet(self._preview_style_live)
        self.stack.setCurrentIndex(self.SCREEN_CAPTURE)
        self._rec_blink_timer.start()
        QTimer.singleShot(0, self._fit_capture_layout)
        self._enter_ready()

    def _enter_ready(self):
        """Live view with the sticker column and MULAI FOTO. Coupon: the code is used
        only when MULAI is pressed; no press in payment.coupon_start_minutes -> home,
        code unused. Paid session: shooting starts by itself after
        capture.ready_seconds."""
        self._ready_mode = True
        self._ready_job = None
        self._cam_warming = False
        coupon = getattr(self, "_coupon", None)
        try:
            if coupon:
                secs = float(_payment_cfg().get("coupon_start_minutes", 5) or 5) * 60
            else:
                secs = float((CONFIG.get("capture", {}) or {}).get("ready_seconds", 60) or 60)
        except (TypeError, ValueError):
            secs = 300 if coupon else 60
        self._ready_left = max(10, int(secs))
        self.ready_hint.setText("Pilih sticker di samping, lalu tekan MULAI FOTO kalau sudah siap"
                                if _stickers_on("live") else "Tekan MULAI FOTO kalau sudah siap")
        if _continuous():
            n = self.total_shots
            self.ready_hint.setText(("Pilih sticker, lalu " if _stickers_on("live") else "")
                                    + f"tekan MULAI FOTO dan masuk ke ruangan: {n} foto diambil "
                                    f"beruntun, pilih yang terbaik setelahnya")
        if getattr(self, "_remote_planned", False):
            # No hurry with the phone: the wait is only a safety for an abandoned session.
            self._ready_left = max(self._ready_left, _cap_int("remote_idle_minutes", 15, 1, 240) * 60)
            self.ready_hint.setText(f"Scan QR pakai kamera HP, masuk ke ruangan, lalu tekan FOTO di HP. "
                                    f"Foto sampai {self.total_shots} kali, SELESAI kalau sudah cukup")
        self.btn_ready_start.setEnabled(True)
        self.btn_ready_start.setText("MULAI FOTO")
        self.btn_ready_cancel.setText("Batal")
        self.btn_ready_cancel.setEnabled(True)
        self.btn_ready_cancel.setVisible(bool(coupon))
        self.ready_banner.hide()
        self.countdown_label.hide()
        self.ready_qr.hide()
        self.ready_panel.show()
        self.ready_panel.raise_()
        self._ready_tick_fn(first=True)
        self._ready_tick.start()
        self._update_help_btn()
        self._auto_tips("ready")
        if getattr(self, "_remote_planned", False):
            self._remote_open()

    def _ready_tick_fn(self, first=False):
        if not self._ready_mode or self.stack.currentIndex() != self.SCREEN_CAPTURE:
            self._ready_tick.stop()
            return
        if not first:
            if getattr(self, "_guide_open", False):
                return                            # reading the guide: the clock waits
            self._ready_left -= 1
        coupon = getattr(self, "_coupon", None)
        if self._ready_left <= 0 and self._ready_job is None:
            self._ready_tick.stop()
            if coupon:
                LOG.info(f"[COUPON] {coupon.get('code')}: MULAI not pressed in time, code stays unused")
                self._reset_to_home()
                self._show_popup(self.stack.widget(self.SCREEN_HOME), "Waktu habis",
                                 "Kode kamu belum terpakai. Masukkan lagi kodenya kalau sudah siap ya, Kak.")
            else:
                if self._remote:
                    LOG.info("[REMOTE] nobody pressed FOTO - shooting without the phone")
                    self._remote_close()
                    self._remote_planned = False
                LOG.info("[READY] start not pressed - starting by itself")
                self._begin_shooting()
            return
        if self._remote:
            self.ready_timer_lbl.setText("")          # no countdown pressure with the phone
            return
        m, s_ = divmod(max(0, self._ready_left), 60)
        self.ready_timer_lbl.setText(f"Tekan MULAI dalam {m:02d}:{s_:02d}" if coupon
                                     else f"Mulai otomatis dalam {m:02d}:{s_:02d}")

    def _ready_cancel(self):
        if self._remote and self._remote.get("waiting"):
            self._remote_finish()                      # "SELESAI" between remote photos
            return
        LOG.info(f"[COUPON] {(getattr(self, '_coupon', None) or {}).get('code')}: cancelled, code stays unused")
        self._reset_to_home()

    def _ready_start(self):
        if self._remote and self._remote.get("waiting"):
            self._remote_shoot()                       # "FOTO" between remote photos
            return
        if not self._ready_mode or self._ready_job is not None:
            return
        c = getattr(self, "_coupon", None)
        if not c:
            self._begin_shooting()
            return
        # Coupon: use the code up on the website first.
        job = {"code": c["code"]}
        self._ready_job = job
        self.btn_ready_start.setEnabled(False)
        self.btn_ready_start.setText("Sebentar\u2026")
        self.web_bridge.call("/booth/coupon/use", {
            "code": c["code"], "item_id": c.get("item_id"),
            "machine": str(CONFIG.get("booth_name", "") or ""),
            "outlet": str(CONFIG.get("outlet", "") or "")},
            lambda st, data, err: self._coupon_used(
                job, *coupon_result_from(st, data, err, "/booth/coupon/use")),
            site=c.get("site", 0))

    def _coupon_used(self, job, status, data):
        if job is not self._ready_job:
            return
        self._ready_job = None
        if not self._ready_mode or not getattr(self, "_coupon", None):
            return
        code = job["code"]
        if status == "ok":
            if isinstance(data, dict) and data.get("marked") is False:
                LOG.warning(f"[COUPON] {code}: starting, NOT marked used "
                            f"(order_items.used_at column not added yet)")
            else:
                LOG.info(f"[COUPON] {code}: marked used, starting")
            self._begin_shooting()
            return
        self.btn_ready_start.setEnabled(True)
        self.btn_ready_start.setText("MULAI FOTO")
        if status in ("used", "not_found", "not_paid"):
            LOG.info(f"[COUPON] {code}: cannot be used ({status})")
            self._reset_to_home()
            self._show_popup(self.stack.widget(self.SCREEN_HOME), "Kode tidak bisa dipakai",
                             f"{data}\nSilakan panggil karyawan kami ya, Kak.")
            return
        LOG.warning(f"[COUPON] {code}: could not mark used: {data}")
        if self._ready_left <= 0:
            self._ready_tick_fn(first=True)           # time ran out while waiting
            return
        self._show_popup(self.capture_screen, "Belum bisa mulai",
                         f"{data}\nCoba tekan MULAI lagi, atau panggil karyawan kami ya, Kak.")

    def _report_coupon_done(self, coupon):
        """Tell the website how a coupon code was used (for the code-usage export):
        machine, outlet, layout, frame picked, photos taken, sheets printed, folder."""
        code = coupon.get("code")
        lay = getattr(self, "_pending_layout", None) or {}
        overlay = getattr(self, "overlay_path", None)
        frame = f"{Path(overlay).parent.name}/{Path(overlay).stem}" if overlay else ""
        payload = {
            "code": code, "item_id": coupon.get("item_id"),
            "machine": str(CONFIG.get("booth_name", "") or ""),
            "outlet": str(CONFIG.get("outlet", "") or ""),
            "layout": str(lay.get("name") or lay.get("id") or ""),
            "frame": frame,
            "photos": len(getattr(self, "_pending_all_shots", []) or []),
            "prints": int(getattr(self, "_pending_copies", 1) or 1),
            "folder_url": getattr(self, "_pending_folder_url", None) or "",
        }
        self._send_coupon_done(code, payload, 1, coupon.get("site", 0))

    def _send_coupon_done(self, code, payload, attempt, site=0):
        """POST /booth/coupon/done; a failed try is sent again (4 tries, 30/60/90 s apart)."""
        frame = payload.get("frame", "")

        def _done(st, data, err):
            if err or not (200 <= int(st or 0) < 300):
                LOG.warning(f"[COUPON] {code}: usage report failed ({st}), try {attempt}/4: {err or data}")
                if attempt < 4 and int(st or 0) not in (401, 404, 422):
                    QTimer.singleShot(30000 * attempt, lambda: self.web_bridge is not None and
                                      self._send_coupon_done(code, payload, attempt + 1, site))
            elif isinstance(data, dict) and data.get("saved") is False:
                LOG.warning(f"[COUPON] {code}: usage not saved (website migration not run yet)")
            else:
                LOG.info(f"[COUPON] {code}: usage saved (frame {frame}, {payload['photos']} photo(s))")
        try:
            self.web_bridge.call("/booth/coupon/done", payload, _done, site=site)
        except Exception as e:
            LOG.warning(f"[COUPON] {code}: usage report failed: {e}")

    def _begin_shooting(self):
        self._photo_time_up = False
        self._start_phase("photo")
        self._ready_mode = False
        self._close_guide()
        self._update_help_btn()
        self._ready_tick.stop()
        self.ready_panel.hide()
        if self._cam_frame_seen:                     # camera already live: straight to the countdown
            self.ready_banner.setText("Siap-siap ya!")
            self._start_capture_cycle()
        else:
            self._start_camera_warmup()

    def _start_camera_warmup(self):
        """Give the camera time to start before the first shot's countdown."""
        self._warm_token += 1
        token = self._warm_token
        self._cam_warming = True
        self.current_count = max(0, int(CONFIG.get("camera_warmup_seconds", 5)))
        self._warm_deadline = time.time() + self.current_count + 15
        self.ready_banner.setText("Menyiapkan kamera\u2026")
        self.ready_banner.show()
        self.ready_banner.raise_()
        self.countdown_label.show()
        self.countdown_label.raise_()
        self._warmup_tick(token)

    def _warmup_tick(self, token):
        if token != self._warm_token or not self.session_started:
            return
        if self.current_count > 0:
            self.countdown_label.setText(str(self.current_count))
            self.current_count -= 1
            QTimer.singleShot(1000, lambda: self._warmup_tick(token))
            return
        # Timer done; if the camera hasn't produced a frame yet, wait a bit
        # longer (up to 15s) rather than shooting into a dead camera.
        if not self._cam_frame_seen and time.time() < self._warm_deadline:
            self.countdown_label.setText("\u2026")
            QTimer.singleShot(250, lambda: self._warmup_tick(token))
            return
        if not self._cam_frame_seen:
            LOG.warning("[CAMERA] no live frame after warm-up; starting anyway")
        self._cam_warming = False
        self.ready_banner.setText("Siap-siap ya!")
        self._start_capture_cycle()

    def _reset_slots(self):
        title = getattr(self, "cap_thumbs_title", None)
        if title is not None:
            title.setText(f"FOTO KAMU (0/{max(1, min(MAX_SLOTS, self.total_shots))})")
        for i, slot in enumerate(self.slot_widgets):
            if slot.image_label is not None:
                slot.image_label.deleteLater()
                slot.image_label = None
            slot.setStyleSheet("""
                background: rgba(255, 255, 255, 0.85);
                border: 3px dashed #FFB3CD;
                border-radius: 14px;
            """)
            slot.placeholder_text.setText(f"{i+1}")
            slot.placeholder_text.show()
        self.thumbnail_cache.clear()

    def _update_progress_dots(self):
        N = self.shots_per_session
        T = self.total_shots
        for i, dot in enumerate(self.progress_dots):
            if i >= T:
                dot.setVisible(False)
                continue
            dot.setVisible(True)
            if i < len(self.captured_frames):
                dot.setStyleSheet(f"background: {COLORS['mint_dk']}; border-radius: 10px;")
            elif i == len(self.captured_frames):
                dot.setStyleSheet(f"background: {COLORS['pink']}; border-radius: 10px;")
            elif i >= N:
                dot.setStyleSheet(f"background: {COLORS['lilac_soft']}; border-radius: 10px;")
            else:
                dot.setStyleSheet(f"background: {COLORS['border']}; border-radius: 10px;")
        step = min(self.current_step, T)
        txt = f"Foto {step} / {T}"
        if step > N:
            txt += "  \u00b7  bonus"
        self.progress_text.setText(txt)

    def _start_capture_cycle(self):
        if self._photo_time_up and len(self.captured_frames) >= self.shots_per_session:
            self._finish_shooting()
            return
        self.is_reviewing = False
        self._canon_waiting = False
        self.review_widget.hide()
        self.rolling_buffer = []
        pose_idx = (self.current_step - 1) % max(1, self.shots_per_session)
        if pose_idx < len(self.pose_aspects):
            self.camera.target_aspect = self.pose_aspects[pose_idx]
        self._fit_capture_layout()
        self._update_progress_dots()
        self.ready_banner.show()
        self.ready_banner.raise_()
        self.countdown_label.show()
        self.countdown_label.raise_()
        self.current_count = CONFIG["countdown_seconds"]
        if self._remote:
            self.current_count = _cap_int("remote_countdown", 5, 1, 30)
            self.ready_banner.setText(f"Foto {self.current_step} \u00b7 siap-siap!")
        elif _continuous() and self.current_step > 1:
            # Back to back: shorter countdown after the first photo (the first one
            # keeps the full countdown: time to walk into the room).
            try:
                cd = int((CONFIG.get("capture", {}) or {}).get("continuous_countdown", 5))
            except (TypeError, ValueError):
                cd = 5
            self.current_count = max(1, cd)
            self.ready_banner.setText(f"Foto {self.current_step} dari {self.total_shots} \u00b7 ganti gaya!")
        if self._photo_time_up:
            # Time is up but the frame still needs photos: quick, no review.
            self.current_count = min(self.current_count, 3)
            self.ready_banner.setText(f"Waktu hampir habis \u00b7 foto {self.current_step} "
                                      f"dari {self.shots_per_session}")
        self._run_countdown()

    def _run_countdown(self):
        if self.current_count > 0:
            self.countdown_label.setText(str(self.current_count))
            self.current_count -= 1
            QTimer.singleShot(1000, self._run_countdown)
        else:
            self.countdown_label.hide()
            self.ready_banner.hide()
            self._take_shot()

    def _take_shot(self):
        # Canon path fires the real shutter; review opens when the full-res
        # photo finishes downloading (_on_canon_still).
        if getattr(self, "canon_mode", False):
            self._take_shot_canon()
            return
        if self.last_raw_frame is None:
            return
        self._pending_moving_clip = list(self.rolling_buffer)
        self._show_shot_review(self.last_raw_frame.copy())

    def _take_shot_canon(self):
        """Ask the DSLR for a full-res shutter capture (non-blocking)."""
        self._pending_moving_clip = list(self.rolling_buffer)
        self._canon_waiting = True
        # Live-view frame at the moment of the shot: the still gets its colour.
        ref = getattr(self, "_last_uncropped_frame", None)
        self._live_color_ref = ref.copy() if ref is not None else None
        try:
            self.countdown_label.setText("")
            self.countdown_label.hide()          # (it has a dark card behind the number)
        except Exception:
            pass
        self.camera.request_capture()

    def _on_canon_still(self, img):
        """Full-res DSLR photo arrived. Crop to this pose's aspect, then review."""
        if not self._canon_waiting:
            return
        self._canon_waiting = False
        try:
            self.countdown_label.hide()
        except Exception:
            pass
        aspect = float(getattr(self.camera, "target_aspect", 3 / 4) or 3 / 4)
        if CONFIG.get("mirror", True):
            img = cv2.flip(img, 1)   # match the mirrored live view
        if (not _true_color()
                and (CONFIG.get("camera", {}) or {}).get("match_liveview_color", True)):
            try:
                img = _match_color_to(img, getattr(self, "_live_color_ref", None))
            except Exception as e:
                LOG.warning(f"[COLOR] live-view colour match failed: {e}")
        if _full_frame():
            aspect = img.shape[1] / float(max(1, img.shape[0]))   # keep the whole frame
        self._show_shot_review(
            _crop_to_aspect(img, aspect, self._canon_max_long))

    def _on_canon_capture_failed(self, msg):
        """Shutter/download failed — fall back to the live frame so the
        session never dead-ends mid-shoot."""
        if not self._canon_waiting:
            return
        self._canon_waiting = False
        LOG.error(f"[CANON] capture failed ({msg}) — using live-view frame")
        try:
            self.countdown_label.hide()
        except Exception:
            pass
        if self.last_raw_frame is not None:
            self._show_shot_review(self.last_raw_frame.copy())

    def _on_canon_lost(self, reason):
        """Watchdog stopped EDSDK (camera released). Unblock any pending shot;
        later shots use the last live frame until the app is restarted."""
        LOG.error(f"[CANON] camera lost: {reason} - EDSDK stopped")
        if self._canon_waiting:
            self._on_canon_capture_failed(reason)
        self.canon_mode = False

    def _show_shot_review(self, frame):
        if (not _true_color()
                and (CONFIG.get("camera", {}) or {}).get("skin_tone_fix", True)):
            try:
                frame = skin_tone_correct(frame)
            except Exception as e:
                LOG.warning(f"[COLOR] skin tone fix failed: {e}")
        self.current_frame_data = frame
        # The face sticker shown while this photo was taken stays with it.
        sid = getattr(self, "sticker_id", "") if _stickers_on() else ""
        self.__dict__.setdefault("_shot_sticker", {})[id(frame)] = (frame, sid)
        cid = getattr(self, "costar_id", "") if _fb_on() else ""
        if cid:
            pose_idx = (self.current_step - 1) % max(1, self.shots_per_session)
            aspect = (self.pose_aspects[pose_idx] if _full_frame() and pose_idx < len(self.pose_aspects)
                      else None)
            self.__dict__.setdefault("_shot_costar", {})[id(frame)] = (frame, (cid, self.current_step - 1, aspect))
        self.is_reviewing = True
        self._show_review_pixmap()
        if self._remote:
            self._remote_queue_photo(frame, len(self.captured_frames) + 1)
        if _continuous() or self._remote or self._photo_time_up:
            # No review: show the photo a moment, then straight to the next pose.
            try:
                secs = float((CONFIG.get("capture", {}) or {}).get("continuous_preview", 1.5))
            except (TypeError, ValueError):
                secs = 1.5
            self._cont_token = getattr(self, "_cont_token", 0) + 1
            token = self._cont_token
            LOG.info(f"[CAPTURE] {'remote' if self._remote else 'continuous'}: "
                     f"photo {self.current_step}/{self.total_shots}")
            QTimer.singleShot(int(max(0.3, secs) * 1000), lambda: self._continuous_next(token))
            return
        remaining = self.max_retakes_per_shot - self.retakes_used
        self._style_retake_button(enabled=(remaining > 0), remaining=remaining)
        self.review_widget.show()
        self.review_widget.raise_()
        self._start_review_auto_confirm()

    # ---- Remote HP ----------------------------------------------------------
    # self._remote: {"key", "url", "ack", "queue": [(n, jpeg b64)], "busy", "waiting",
    #                "done", "last" (monotonic time of the last phone action), "auto"}

    @property
    def _remote(self):
        return self.__dict__.get("_remote_state")

    def _remote_open(self):
        import secrets
        self._remote_close()
        key = secrets.token_urlsafe(24)
        r = {"key": key, "url": self._active_site() + "/r/" + key, "ack": 0, "queue": [],
             "busy": False, "waiting": False, "done": False, "auto": False,
             "last": time.monotonic(), "phone": False, "lost": False}
        self.__dict__["_remote_state"] = r
        self.ready_qr.setText("Menyiapkan\nQR…")
        self.ready_qr.show()

        def opened(status, data, err):
            if r is not self._remote:
                return
            if status == 200 and isinstance(data, dict) and data.get("ok"):
                LOG.info(f"[REMOTE] open {key[:6]}… {r['url'][:60]}")
                self._remote_show_qr(r["url"])
                if not hasattr(self, "_remote_timer"):
                    self._remote_timer = QTimer(self)
                    self._remote_timer.setInterval(1000)
                    self._remote_timer.timeout.connect(self._remote_sync)
                self._remote_timer.start()
                return
            LOG.warning(f"[REMOTE] cannot open on the website ({status} {err or data}); "
                        f"shooting without the phone")
            self.__dict__["_remote_state"] = None
            self._remote_planned = False
            self.ready_qr.hide()
            if self._ready_mode:
                self._enter_ready()
        self.web_bridge.call("/booth/remote/open", {
            "key": key, "machine": str(CONFIG.get("booth_name", "") or ""),
            "max": self.total_shots, "min": self.shots_per_session}, opened)

    def _remote_show_qr(self, url):
        try:
            import qrcode
            qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=8, border=2)
            qr.add_data(url)
            qr.make(fit=True)
            img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
            side = self.ready_qr.width()
            img = img.resize((side, side), Image.NEAREST)
            data = img.tobytes("raw", "RGB")
            self.ready_qr.setPixmap(QPixmap.fromImage(
                QImage(data, img.width, img.height, img.width * 3, QImage.Format_RGB888).copy()))
        except Exception as e:
            LOG.warning(f"[REMOTE] QR failed: {e}")
            self.ready_qr.setText("QR gagal")

    def _remote_close(self, r=None):
        """End the phone remote: the key stops working, the photos on the website go."""
        cur = self.__dict__.get("_remote_state")
        r = r or cur
        if not r or r.get("closed"):
            return
        r["closed"] = True
        if r is cur:
            self.__dict__["_remote_state"] = None
            if hasattr(self, "_remote_timer"):
                self._remote_timer.stop()
            if hasattr(self, "ready_qr"):
                self.ready_qr.hide()
        if self.web_bridge is not None and not getattr(self, "_shut_down_bridge", False):
            LOG.info(f"[REMOTE] close {r['key'][:6]}…")
            self.web_bridge.call("/booth/remote/close", {"key": r["key"]}, lambda *a: None)

    def _remote_state_dict(self):
        r = self._remote
        taken = len(self.captured_frames)
        mx, mn = self.total_shots, self.shots_per_session
        st = {"taken": taken, "max": mx, "min": mn, "count": 0, "can_shoot": False, "can_finish": False}
        if r.get("done"):
            st.update(phase="done", message="Selesai! Silakan keluar ruangan untuk memilih foto.")
        elif self._ready_mode:
            busy = self._ready_job is not None
            st.update(phase="ready", can_shoot=not busy,
                      message="Sebentar…" if busy else "Siap! Masuk ke ruangan, atur posisi, lalu tekan FOTO.")
        elif self.is_reviewing or getattr(self, "_canon_waiting", False) or self._cam_warming:
            st.update(phase="saving", message="Menyimpan foto…" if not self._cam_warming
                      else "Menyiapkan kamera…")
        elif self.countdown_label.isVisible():
            st.update(phase="countdown", count=max(0, int(self.current_count) + 1),
                      message=f"Foto {self.current_step}: siap-siap, lihat ke kamera!")
        elif r.get("waiting"):
            more = mn - taken
            st.update(phase="waiting", can_shoot=taken < mx, can_finish=taken >= mn,
                      message=(f"Foto {taken} tersimpan. Tekan FOTO untuk foto lagi"
                               + (f" (minimal {more} lagi)." if more > 0 else ", atau SELESAI kalau sudah cukup.")))
        else:
            st.update(phase="busy", message="Sebentar…")
        return st

    def _remote_sync(self):
        r = self._remote
        if not r or r.get("busy") or self.web_bridge is None:
            return
        # Safety for an abandoned session: no phone action for remote_idle_minutes.
        idle = _cap_int("remote_idle_minutes", 15, 1, 240) * 60
        if r.get("waiting") and not r.get("auto") and time.monotonic() - r["last"] > idle:
            if len(self.captured_frames) >= self.shots_per_session:
                LOG.info("[REMOTE] idle - finishing")
                self._remote_finish()
            else:
                LOG.info("[REMOTE] idle - taking the missing photos by itself")
                r["auto"] = True
                self._remote_shoot()
        payload = {"key": r["key"], "ack": r["ack"], "state": self._remote_state_dict()}
        if r["queue"]:
            n, b64 = r["queue"][0]
            payload["photo"] = {"n": n, "jpeg": b64}
        r["busy"] = True
        self.web_bridge.call("/booth/remote/sync", payload,
                             lambda st, d, e: self._remote_synced(r, payload, st, d, e))

    def _remote_synced(self, r, payload, status, data, err):
        r["busy"] = False
        if r is not self._remote:
            return
        if status == 200 and isinstance(data, dict):
            if r["lost"]:
                LOG.info("[REMOTE] website back")
                r["lost"] = False
            if "photo" in payload and r["queue"] and r["queue"][0][0] == payload["photo"]["n"]:
                r["queue"].pop(0)
            if data.get("phone") and not r["phone"]:
                r["phone"] = True
                LOG.info("[REMOTE] phone connected")
            for c in data.get("cmds") or []:
                try:
                    seq = int(c.get("seq") or 0)
                except (TypeError, ValueError):
                    continue
                if seq <= r["ack"]:
                    continue
                r["ack"] = seq
                cmd = str(c.get("cmd") or "")
                LOG.info(f"[REMOTE] phone: {cmd}")
                r["last"] = time.monotonic()
                if cmd == "shoot":
                    self._remote_shoot()
                elif cmd == "finish":
                    self._remote_finish()
        elif status == 404:
            if not r["lost"]:
                LOG.warning("[REMOTE] session gone on the website; the touch screen still works")
            r["lost"] = True
        elif not r["lost"]:
            LOG.warning(f"[REMOTE] sync failed ({status} {err}); retrying")
            r["lost"] = True

    def _remote_queue_photo(self, frame, n):
        """A phone-size copy of photo n (beauty + sticker, as printed) for the remote page."""
        try:
            img = self._with_sticker(frame)
            h, w = img.shape[:2]
            s_ = min(1.0, 1080.0 / max(h, w))
            if s_ < 1.0:
                img = cv2.resize(img, (int(w * s_), int(h * s_)), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 78])
            if ok:
                import base64
                self._remote["queue"].append((n, base64.b64encode(buf.tobytes()).decode()))
        except Exception as e:
            LOG.warning(f"[REMOTE] photo {n} not sent to the phone: {e}")

    def _remote_shoot(self):
        r = self._remote
        if not r or r.get("done"):
            return
        if self._ready_mode:
            if self._ready_job is None:
                self._ready_start()            # coupon: uses the code first, like MULAI FOTO
            return
        if r.get("waiting") and len(self.captured_frames) < self.total_shots:
            r["waiting"] = False
            self.ready_panel.hide()
            self._start_capture_cycle()

    def _remote_finish(self):
        r = self._remote
        if not r or not r.get("waiting") or len(self.captured_frames) < self.shots_per_session:
            return
        LOG.info(f"[REMOTE] finished with {len(self.captured_frames)} photo(s)")
        self._finish_shooting()

    def _remote_wait(self):
        """Between remote photos: live view, waiting for FOTO / SELESAI (phone or screen)."""
        r = self._remote
        r["waiting"] = True
        taken, mn = len(self.captured_frames), self.shots_per_session
        self.ready_banner.hide()
        self.countdown_label.hide()
        self.ready_hint.setText(f"Foto {taken} tersimpan. Tekan FOTO di HP untuk foto lagi"
                                + (f" (minimal {mn} foto)" if taken < mn else ", atau SELESAI kalau sudah cukup"))
        self.btn_ready_start.setText("FOTO")
        self.btn_ready_start.setEnabled(True)
        self.btn_ready_cancel.setText("SELESAI")
        self.btn_ready_cancel.setVisible(True)
        self.btn_ready_cancel.setEnabled(taken >= mn)
        self.ready_timer_lbl.setText("")
        self.ready_qr.setVisible(not r.get("phone"))
        self.ready_panel.show()
        self.ready_panel.raise_()
        if r.get("auto"):
            QTimer.singleShot(3000, lambda: r is self._remote and self._remote_shoot())

    def _continuous_next(self, token):
        if (token != getattr(self, "_cont_token", 0) or not self.is_reviewing
                or self.stack.currentIndex() != self.SCREEN_CAPTURE):
            return
        self._next_photo()

    def _show_review_pixmap(self):
        rgb = cv2.cvtColor(self._with_sticker(self.current_frame_data), cv2.COLOR_BGR2RGB)
        qimg = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format_RGB888)
        w = self.preview_label.width()
        h = self.preview_label.height()
        if w >= 10 and h >= 10:
            self.preview_label.setPixmap(QPixmap.fromImage(qimg).scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _start_review_auto_confirm(self):
        secs = int(CONFIG.get("review_auto_confirm_seconds", 5))
        if secs <= 0:
            return
        self._review_auto_secs = secs
        if not hasattr(self, "_review_auto_timer") or self._review_auto_timer is None:
            self._review_auto_timer = QTimer(self)
            self._review_auto_timer.setInterval(1000)
            self._review_auto_timer.timeout.connect(self._on_review_auto_tick)
        self.btn_next.setText(f"Next ({self._review_auto_secs})")
        self._review_auto_timer.start()

    def _stop_review_auto_confirm(self):
        if hasattr(self, "_review_auto_timer") and self._review_auto_timer:
            self._review_auto_timer.stop()
        try:
            self.btn_next.setText("Next")
        except Exception:
            pass

    def _on_review_auto_tick(self):
        self._review_auto_secs -= 1
        if self._review_auto_secs <= 0:
            self._stop_review_auto_confirm()
            self._next_photo()
        else:
            self.btn_next.setText(f"Next ({self._review_auto_secs})")

    def _retake_photo(self):
        if self.retakes_used >= self.max_retakes_per_shot:
            return
        self._stop_review_auto_confirm()
        self.retakes_used += 1
        self.review_widget.hide()
        self.is_reviewing = False
        if self.current_frame_data is not None:
            # Keep the rejected take: the pick screen shows every photo.
            self.retake_shots.append((self.current_frame_data,
                                      self._pending_moving_clip, self.current_step))
        self.current_frame_data = None
        self._pending_moving_clip = None
        self._start_capture_cycle()

    def _next_photo(self):
        self._stop_review_auto_confirm()
        self.review_widget.hide()
        self.is_reviewing = False
        if self.current_frame_data is not None:
            slot_idx = len(self.captured_frames)
            self.captured_frames.append(self.current_frame_data)
            if (self._pending_moving_clip is not None
                    and 0 <= slot_idx < len(self.moving_clips)):
                self.moving_clips[slot_idx] = self._pending_moving_clip
            self._pending_moving_clip = None
            self.current_frame_data = None
            self._update_captured_previews()
        if self._photo_time_up:
            if len(self.captured_frames) >= self.shots_per_session:
                self._finish_shooting()
                return
            self.current_step = len(self.captured_frames) + 1
            self.retakes_used = 0
            self._update_progress_dots()
            if self._remote:
                self._remote["waiting"] = False
                self.ready_panel.hide()
            self._start_capture_cycle()
            return
        if self._remote and not self._remote.get("done"):
            if len(self.captured_frames) >= self.total_shots:
                self._finish_shooting()
            else:
                self.current_step += 1
                self.retakes_used = 0
                self._update_progress_dots()
                self._remote_wait()
            return
        if self.current_step < self.total_shots:
            self.current_step += 1
            self.retakes_used = 0
            self._update_progress_dots()
            self._start_capture_cycle()
        else:
            self._finish_shooting()

    def _finish_shooting(self):
        """Last photo taken: on to the pick screen (or straight to the frames)."""
        self._photo_time_up = False
        self._start_phase("frame")
        if self._remote:
            self._remote["done"] = True
            self._remote["waiting"] = False
            self.ready_panel.hide()
            r = self._remote
            QTimer.singleShot(8000, lambda: self._remote_close(r))   # phone sees "done" first
        self._update_progress_dots()
        self.is_reviewing_final = True
        self.camera.crop = False
        self._rec_blink_timer.stop()
        self._collect_all_shots()
        if len(self.all_shots) > self.shots_per_session:
            self._goto_pick_screen()
        else:
            self._set_pool(range(len(self.all_shots)))
            self._goto_frame_picker()

    def _collect_all_shots(self):
        """all_shots = every photo of the session in shooting order, retakes
        included (each retake right before the take that replaced it)."""
        N = self.shots_per_session
        shots, clips, labels, kept = [], [], [], []
        for i, frame in enumerate(self.captured_frames):
            step = i + 1
            tag = "   bonus" if step > N else ""
            for k, (rf, rc, rs) in enumerate(r for r in self.retake_shots if r[2] == step):
                shots.append(rf); clips.append(rc)
                labels.append(f"#{step}  ulang {k + 1}{tag}")
            kept.append(len(shots))
            shots.append(frame)
            clips.append(self.moving_clips[i] if i < len(self.moving_clips) else None)
            labels.append(f"#{step}{tag}")
        self.all_shots, self.all_clips = shots, clips
        self.shot_labels, self.kept_shot_idx = labels, kept

    # ---- Session time limits ------------------------------------------------
    def _start_phase(self, phase):
        secs = _session_limit("photo_minutes" if phase == "photo" else "frame_minutes")
        self._phase_timer.stop()
        self._phase_paused = False
        self._hide_phase_widgets()
        if secs <= 0:
            self._phase = None
            return
        self._phase = phase
        self._phase_left = secs
        self._phase_extends = 0
        self._phase_warned = secs <= 60          # a short part gets no "1 minute left" notice
        LOG.info(f"[TIMER] {phase}: {secs // 60}:{secs % 60:02d}")
        self._phase_timer.start()
        QTimer.singleShot(0, self._show_phase_left)

    def _stop_phase(self):
        self._phase = None
        self._phase_timer.stop()
        self._hide_phase_widgets()

    def _hide_phase_widgets(self):
        for d in (self._phase_labels, self.__dict__.setdefault("_phase_ext_btns", {})):
            for w_ in d.values():
                w_.hide()
        toast = getattr(self, "_phase_toast", None)
        if toast is not None:
            toast.hide()

    def _extend_offer(self):
        """(seconds one tap adds, taps left) for the running part."""
        t = CONFIG.get("session_timer", {}) or {}
        try:
            secs = int(round(float(t.get("extend_minutes", 1) or 0) * 60))
            most = int(t.get("max_extends", 1) or 0)
        except (TypeError, ValueError):
            secs, most = 60, 1
        left = max(0, most - getattr(self, "_phase_extends", 0))
        return (secs, left) if secs > 0 else (0, 0)

    def _extend_phase(self):
        add, left = self._extend_offer()
        if self._phase is None or add <= 0 or left <= 0 or self._phase_left <= 0:
            return
        self._phase_left += add
        self._phase_extends = getattr(self, "_phase_extends", 0) + 1
        LOG.info(f"[TIMER] {self._phase}: +{add}s by the guest ({self._phase_extends}x)")
        self._show_phase_toast(f"+{add // 60 if add % 60 == 0 else add} "
                               f"{'menit' if add % 60 == 0 else 'detik'} ditambahkan", "")
        self._show_phase_left()

    def _show_phase_toast(self, title, sub):
        """A notice at the top of the screen for a few seconds (taps go through it)."""
        screen = self._phase_screen()
        if screen is None:
            return
        toast = getattr(self, "_phase_toast", None)
        if toast is None:
            toast = QLabel()
            toast.setAlignment(Qt.AlignCenter)
            toast.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            toast.setTextFormat(Qt.RichText)
            self._phase_toast = toast
        if toast.parent() is not screen:
            toast.setParent(screen)
        toast.setText(f"<div style='font-size:32px; font-weight:800;'>{title}</div>"
                      + (f"<div style='font-size:22px; font-weight:600; margin-top:4px;'>{sub}</div>"
                         if sub else ""))
        toast.setStyleSheet(f"background: {COLORS['ink']}; color: {COLORS['cream']}; "
                            f"border-radius: 24px; padding: 18px 40px;")
        toast.adjustSize()
        top = 110 if screen is self.capture_screen else 150
        toast.move(max(0, (screen.width() - toast.width()) // 2), top)
        toast.show()
        toast.raise_()
        self._phase_toast_token = getattr(self, "_phase_toast_token", 0) + 1
        token = self._phase_toast_token
        QTimer.singleShot(4500, lambda: token == getattr(self, "_phase_toast_token", 0) and toast.hide())

    def _phase_screen(self):
        """The screen the running phase shows its clock on, or None (paused / left)."""
        idx = self.stack.currentIndex()
        if self._phase == "photo":
            return self.capture_screen if idx == self.SCREEN_CAPTURE else None
        if self._phase == "frame":
            if idx == getattr(self, "SCREEN_PICK", -1):
                return self.pick_screen
            if idx == self.SCREEN_FRAMES:
                return self.frames_screen
        return None

    def _show_phase_left(self):
        screen = self._phase_screen()
        btns = self.__dict__.setdefault("_phase_ext_btns", {})
        for d in (self._phase_labels, btns):
            for key, w_ in d.items():
                if screen is None or key != id(screen):
                    w_.hide()
        if screen is None or self._phase is None:
            return
        lbl = self._phase_labels.get(id(screen))
        if lbl is None:
            lbl = QLabel(screen)
            lbl.setAlignment(Qt.AlignCenter)
            lbl.setAttribute(Qt.WA_TransparentForMouseEvents, True)
            self._phase_labels[id(screen)] = lbl
        m, s_ = divmod(max(0, self._phase_left), 60)
        what = "Sisa waktu foto" if self._phase == "photo" else "Sisa waktu"
        low = self._phase_left <= 60
        lbl.setText(f"\u23F1  {what}  {m}:{s_:02d}")
        lbl.setStyleSheet(
            f"background: {COLORS['danger'] if low else 'rgba(255,255,255,0.92)'}; "
            f"color: {'white' if low else COLORS['ink']}; border-radius: 22px; "
            f"font-size: 22px; font-weight: 800; padding: 6px 20px;")
        lbl.adjustSize()
        right = screen is self.capture_screen
        if right:                                  # top bar, right of REC; stickers sit below
            lbl.move(max(0, screen.width() - lbl.width() - 28), 18)
        else:                                      # top left: the right side has the buttons
            lbl.move(28, 24)
        lbl.show()
        lbl.raise_()
        # One minute left: a notice once, and "+ 1 menit" beside the clock while on offer.
        add, taps = self._extend_offer()
        offer = add > 0 and taps > 0 and 0 < self._phase_left <= 60
        if self._phase_left <= 60 and not getattr(self, "_phase_warned", True):
            self._phase_warned = True
            self._show_phase_toast("Waktu tinggal 1 menit",
                                   "Butuh lebih? Tekan \u201c+ 1 menit\u201d di samping jam" if offer
                                   else "Siap-siap selesai ya, Kak")
        btn = btns.get(id(screen))
        if not offer:
            if btn is not None:
                btn.hide()
            return
        if btn is None:
            btn = QPushButton(screen)
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setStyleSheet(f"""
                QPushButton {{ background: {COLORS['pink']}; color: {COLORS['cream']};
                               border: 2px solid {COLORS['cream']}; border-radius: 22px;
                               font-size: 22px; font-weight: 800; padding: 0 22px; }}
                QPushButton:pressed {{ background: {COLORS['pink_dk']}; }}""")
            btn.clicked.connect(self._extend_phase)
            btns[id(screen)] = btn
        unit = f"{add // 60} menit" if add % 60 == 0 else f"{add} detik"
        btn.setText(f"+ {unit}")
        btn.adjustSize()
        btn.setFixedHeight(lbl.height())
        bw = max(btn.sizeHint().width(), 150)
        btn.setFixedWidth(bw)
        if right:
            btn.move(max(0, lbl.x() - bw - 12), lbl.y())
        else:
            btn.move(lbl.x() + lbl.width() + 12, lbl.y())
        btn.show()
        btn.raise_()

    def _phase_tick(self):
        if self._phase is None:
            self._phase_timer.stop()
            return
        if getattr(self, "_guide_open", False):
            return                                # reading the guide: the clock waits
        idx = self.stack.currentIndex()
        if self._phase == "frame" and idx == getattr(self, "SCREEN_PAYMENT", -1):
            self._phase_paused = True             # paying bonus photos / extra prints
            self._show_phase_left()
            return
        if self._phase_screen() is None:
            if self._phase == "photo" or idx not in (getattr(self, "SCREEN_PICK", -1), self.SCREEN_FRAMES):
                self._stop_phase()                # session left this part (home, print, ...)
            return
        if self._phase_paused:
            self._phase_paused = False
            self._phase_left = max(self._phase_left, 30)
        self._phase_left -= 1
        self._show_phase_left()
        if self._phase_left <= 0:
            self._phase_timer.stop()
            self._phase_expired()

    def _phase_expired(self):
        if self._phase == "photo":
            self._photo_time_up = True
            n, need = len(self.captured_frames), self.shots_per_session
            LOG.info(f"[TIMER] photo time up: {n} photo(s), frame needs {need}")
            for lbl in self._phase_labels.values():
                lbl.hide()
            r = self._remote
            if r and r.get("waiting"):
                if n >= need:
                    self._finish_shooting()
                else:
                    r["waiting"] = False
                    self.ready_panel.hide()
                    self._start_capture_cycle()
            elif self.is_reviewing and self.review_widget.isVisible():
                self._next_photo()                # keep the photo on screen, then finish
            # Countdown / capture running: _next_photo / _start_capture_cycle end it.
            return
        idx = self.stack.currentIndex()
        if idx == getattr(self, "SCREEN_PICK", -1):
            need = self.shots_per_session
            order = list(getattr(self, "_pick_order", []) or [])
            for i in list(getattr(self, "kept_shot_idx", []) or []) + list(range(len(self.all_shots))):
                if len(order) >= need:
                    break
                if i not in order:
                    order.append(i)
            self._pick_order = order[:need]       # no paid bonus photos when time is up
            LOG.info(f"[TIMER] pick time up: kept {[i + 1 for i in self._pick_order]}")
            self._confirm_pick_now()
            self._phase_left = 30                 # a moment for the frame screen
            self._phase_timer.start()
            QTimer.singleShot(0, self._show_phase_left)
            return
        if idx == self.SCREEN_FRAMES:
            close = getattr(self, "_adjust_close", None)
            if close:
                close()
            if self._charges_on() and not self._extras_cleared and getattr(self, "extra_prints", 0):
                LOG.info(f"[TIMER] frame time up: {self.extra_prints} unpaid extra print(s) dropped")
                self.extra_prints = 0
            LOG.info(f"[TIMER] frame time up: printing with "
                     f"{Path(self.overlay_path).name if getattr(self, 'overlay_path', None) else 'no frame'}")
            self._stop_phase()
            self._goto_print()

    def _goto_frame_picker(self):
        self.current_filter = "none"
        self._fp_sub.setText("Ketuk foto di frame untuk menggeser / memperbesar" if _full_frame()
                             else "Pilih desain yang paling cocok untuk momen kamu")
        icfg = CONFIG.get("individual_photos", {}) or {}
        self.chk_indiv_fx.setChecked(bool(icfg.get("apply_filter", True)))
        self._fp_sel = None
        self._fp_thumb_cache = {}
        self.fp_slot_scroll.verticalScrollBar().setValue(0)
        if hasattr(self, "filter_cards"):
            for k, btn in self.filter_cards.items():
                self._style_filter_card(btn, selected=(k == "none"))
                btn.setChecked(k == "none")
        if self.frame_paths:
            self.overlay_path = self.frame_paths[0]
            QTimer.singleShot(0, lambda: self._set_selected_frame_button(0))
        self._refresh_extra_card()
        self.stack.setCurrentIndex(self.SCREEN_FRAMES)
        QTimer.singleShot(0, self._fit_fp_layout)
        self._auto_tips("edit")

    # =============== PICK SCREEN (keep N of N+bonus shots) ===============
    def _build_pick_screen(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        self.pick_screen = screen
        self._pick_title = QLabel("Pilih Foto Favoritmu", screen)
        self._pick_title.setAlignment(Qt.AlignCenter)
        self._pick_title.setStyleSheet(
            f"color: {COLORS['ink']}; font-size: 52px; font-weight: 800; "
            f"font-family: '{FONT_DISPLAY}'; background: transparent;")
        self._pick_sub = QLabel("", screen)
        self._pick_sub.setAlignment(Qt.AlignCenter)
        self._pick_sub.setStyleSheet(
            f"color: {COLORS['ink_soft']}; font-size: 20px; font-weight: 500; background: transparent;")
        self._pick_notice = QLabel("", screen)
        self._pick_notice.setAlignment(Qt.AlignCenter)
        self._pick_notice.setWordWrap(True)
        self._pick_notice.setStyleSheet(
            f"background: {COLORS['pink']}; color: white; font-size: 20px; font-weight: 800; "
            f"border: 3px solid white; border-radius: 22px; padding: 4px 18px;")
        self._pick_notice.hide()
        self._pick_counter = QLabel("", screen)
        self._pick_counter.setAlignment(Qt.AlignCenter)
        self._pick_counter.setStyleSheet(
            f"color: {COLORS['pink_dk']}; background: white; border: 2px solid {COLORS['pink_soft']}; "
            f"border-radius: 22px; font-size: 18px; font-weight: 800;")
        self.pick_scroll = QScrollArea(screen)
        self.pick_scroll.setWidgetResizable(False)
        self.pick_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.pick_scroll.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)
        self.pick_scroll.setStyleSheet(
            "QScrollArea { border: none; background: transparent; }"
            "QScrollArea > QWidget > QWidget { background: transparent; }"
            "QScrollBar:vertical { width: 12px; background: #FFE1EC; border-radius: 6px; }"
            "QScrollBar::handle:vertical { background: #FF9CC0; border-radius: 6px; min-height: 40px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }"
        )
        self.pick_host = QWidget()
        self.pick_host.setStyleSheet("background: transparent;")
        self.pick_scroll.setWidget(self.pick_host)
        enable_touch_scroll(self.pick_scroll)
        self.pick_cards = []
        self._pick_order = []
        self._pick_pix = []
        self.btn_pick_reset = QPushButton("Ulang Pilih", screen)
        self.btn_pick_reset.setCursor(Qt.PointingHandCursor)
        self.btn_pick_reset.setStyleSheet(f"""
            QPushButton {{
                background: white; color: {COLORS['ink']};
                border: 2px solid {COLORS['pink_soft']};
                border-radius: 34px; font-size: 20px; font-weight: 800; padding: 0 26px;
            }}
            QPushButton:hover {{ background: {COLORS['pink_soft']}; }}
        """)
        self.btn_pick_reset.clicked.connect(self._pick_reset)
        self._add_shadow(self.btn_pick_reset, blur=18, y_offset=4, alpha=110)
        self.btn_pick_next = QPushButton("Lanjut  \u2192", screen)
        self.btn_pick_next.setCursor(Qt.PointingHandCursor)
        self.btn_pick_next.clicked.connect(self._confirm_pick)
        self._add_shadow(self.btn_pick_next, blur=18, y_offset=4, alpha=110)
        self.stack.addWidget(screen)
        self.SCREEN_PICK = self.stack.indexOf(screen)

    @staticmethod
    def _pick_card_style(selected):
        if selected:
            return (f"QPushButton {{ background: white; border: 5px solid {COLORS['pink']}; "
                    f"border-radius: 18px; }}")
        return ("QPushButton { background: rgba(255,255,255,0.92); border: 5px solid transparent; "
                "border-radius: 18px; } QPushButton:hover { border-color: #FFC2D8; }")

    # ---- Customer quick guide ---------------------------------------------------
    def _guide_on(self):
        return bool((CONFIG.get("guide", {}) or {}).get("enabled", True))

    def _guide_key_for_screen(self):
        """The guide step of the screen on show, or None (no help there right now)."""
        idx = self.stack.currentIndex()
        keys = {self.SCREEN_LAYOUTS: "paket", self.SCREEN_CODE: "kode", self.SCREEN_FRAMES: "frame",
                self.SCREEN_DONE: "selesai", self.SCREEN_CAPTURE: "foto"}
        for attr, key in (("SCREEN_CONTACT", "data"), ("SCREEN_PAYMENT", "bayar"),
                          ("SCREEN_COUPON", "kode"), ("SCREEN_PICK", "pilih")):
            if hasattr(self, attr):
                keys[getattr(self, attr)] = key
        key = keys.get(idx)
        if key == "foto" and not self._ready_mode:
            return None                           # posing: no button in the way
        return key

    def _update_help_btn(self):
        """"? Cara pakai" in a free corner of the current screen (bottom left; bottom
        right on the frame screen). The home screen has its own "Cara foto" button."""
        if not hasattr(self, "stack"):
            return
        on = self._guide_on()
        if hasattr(self, "btn_home_guide"):
            self.btn_home_guide.setVisible(on)
        if getattr(self, "_guide_overlay", None) is not None \
                and getattr(self, "_guide_screen", None) != self.stack.currentIndex():
            self._close_guide()                   # the session moved on by itself
        btn = getattr(self, "_help_btn", None)
        key = self._guide_key_for_screen() if on else None
        if not key:
            if btn is not None:
                btn.hide()
            return
        screen = self.stack.currentWidget()
        if btn is None:
            btn = QPushButton("?   Cara pakai")
            btn.setCursor(Qt.PointingHandCursor)
            btn.setFocusPolicy(Qt.NoFocus)
            btn.setFixedHeight(60)
            btn.setStyleSheet(f"""
                QPushButton {{ background: {COLORS['card']}; color: {COLORS['ink']};
                               border: 1px solid {COLORS['lilac']}; border-radius: 30px;
                               font-size: 22px; font-weight: 800; padding: 0 28px; }}
                QPushButton:pressed {{ background: {COLORS['pink_soft']}; }}""")
            btn.clicked.connect(self._open_help)
            self._help_btn = btn
        if btn.parent() is not screen:
            btn.setParent(screen)
        btn.adjustSize()
        w = max(btn.sizeHint().width(), 220)
        btn.resize(w, 60)
        right = self.stack.currentIndex() == self.SCREEN_FRAMES
        btn.move(screen.width() - w - 36 if right else 36, screen.height() - 60 - 32)
        btn.show()
        btn.raise_()

    def _open_help(self):
        """"? Cara pakai": the step's tips where it has them, else its step card."""
        key = self._guide_key_for_screen()
        tips = guide.TIPS_FOR_STEP.get(key)
        if tips:
            self._show_tips(tips)
        elif key:
            self._show_guide(key)

    def _capture_variant(self):
        """"remote" (Remote HP), "cont" (foto beruntun) or "" (normal), for the guide."""
        if self.stack.currentIndex() == self.SCREEN_HOME:
            remote = _remote_wanted() and self.web_bridge is not None
        else:
            remote = bool(getattr(self, "_remote_planned", False))
        if remote:
            return "remote"
        return "cont" if _continuous() else ""

    def _guide_values(self, variant=""):
        """Numbers the guide texts show: {cd} {first} {min} {max} {total}."""
        cap = CONFIG.get("capture", {}) or {}
        try:
            first = max(1, int(CONFIG.get("countdown_seconds", 3) or 3))
        except (TypeError, ValueError):
            first = 3
        if variant == "remote":
            cd = _cap_int("remote_countdown", 5, 1, 30)
            most = _cap_int("remote_max_photos", 20, 1, 60)
        else:
            try:
                cd = max(1, int(cap.get("continuous_countdown", 5) or 5))
            except (TypeError, ValueError):
                cd = 5
            most = self.total_shots
        if self.stack.currentIndex() == self.SCREEN_HOME and variant != "remote":
            poses = int((self.current_layout or {}).get("poses", self.shots_per_session) or 4)
            total = min(MAX_SLOTS, poses + max(0, int(CONFIG.get("extra_shots", 0) or 0)))
        else:
            poses, total = self.shots_per_session, self.total_shots
        return {"cd": cd, "first": first, "min": poses, "max": max(most, poses), "total": total}

    def _guide_step_key(self, key):
        """The step card of the photo step follows the capture mode."""
        if key == "foto":
            v = self._capture_variant()
            return f"foto_{v}" if v else key
        return key

    def _auto_tips(self, name):
        """Open the tips for this step by themselves, once per session."""
        g = CONFIG.get("guide", {}) or {}
        if not self._guide_on() or not g.get("auto", True):
            return
        seen = self.__dict__.setdefault("_tips_seen", set())
        if name in seen:
            return
        seen.add(name)
        try:
            secs = max(0, min(30, int(g.get("read_seconds", 5) or 0)))
        except (TypeError, ValueError):
            secs = 5
        screen = self.stack.currentIndex()

        def show():
            if self.stack.currentIndex() != screen or getattr(self, "_guide_overlay", None) is not None:
                return
            if name == "ready" and not self._ready_mode:
                return
            self._show_tips(name, secs)
        QTimer.singleShot(350, show)

    def _tip_pixmap(self, icon, w, h):
        pm = QPixmap(w, h)
        pm.fill(Qt.transparent)
        kind, data = guide.tip_icon(icon, BASE_DIR)
        try:
            if kind == "file" and Path(data).suffix.lower() == ".png":
                src = QPixmap(str(data))
                if not src.isNull():
                    return src.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            elif kind:
                from PyQt5.QtSvg import QSvgRenderer
                r = QSvgRenderer(QByteArray(data) if kind == "svg" else str(data))
                if r.isValid():
                    p = QPainter(pm)
                    p.setRenderHint(QPainter.Antialiasing)
                    r.render(p, QRectF(0, 0, w, h))
                    p.end()
        except Exception as e:
            LOG.warning(f"[GUIDE] tip picture {icon}: {e}")
        return pm

    def _show_tips(self, name, wait=0):
        """Action tiles for one step (guide.TIPS): a picture each, the words right under it.
        wait > 0: the button counts down, and only then closes the card."""
        self._close_guide()
        variant = self._capture_variant() if name == "ready" else ""
        if variant:
            name = f"ready_{variant}"
        title, numbered, tiles = guide.TIPS[name]
        vals = self._guide_values(variant)
        tiles = [(icon, label.format(**vals), line.format(**vals)) for icon, label, line in tiles]
        if name == "pick":
            tiles[2] = ("next", "Tekan Lanjut", f"Setelah {self.shots_per_session} foto dipilih")
        photo_min, frame_min = self._guide_limits()
        if name.startswith("ready"):
            parts = []
            if variant == "remote":
                parts.append(f"Bisa sampai {vals['max']} foto.")
            elif variant == "cont":
                parts.append(f"Foto pertama setelah {vals['first']} detik, lalu tiap {vals['cd']} detik.")
            if photo_min:
                parts.append(f"Waktu foto {photo_min:g} menit, jam di pojok kanan atas.")
            note = " ".join(parts)
        else:
            note = f"Waktu pilih foto & frame {frame_min:g} menit." if frame_min else ""
            if name == "edit":
                note = (note + " " if note else "") + "Selesai? Tekan LANJUT untuk cetak."
        host = self.centralWidget()
        acc, ink, soft = COLORS["pink"], COLORS["ink"], COLORS["ink_soft"]
        dim = QWidget(host)
        dim.setAttribute(Qt.WA_StyledBackground, True)
        dim.setStyleSheet("background: rgba(26, 25, 24, 175);")
        dim.setGeometry(0, 0, host.width(), host.height())
        state = {"left": max(0, int(wait))}
        def _tap_outside(e):          # a mousePressEvent must return None (else PyQt TypeError)
            if state["left"] <= 0:
                self._close_guide()
        dim.mousePressEvent = _tap_outside
        box = QWidget(dim)
        box.setAttribute(Qt.WA_StyledBackground, True)
        box.setAttribute(Qt.WA_NoMousePropagation, True)
        box.setObjectName("guideBox")
        box.setStyleSheet(f"#guideBox {{ background: {COLORS['card']}; border-radius: 28px; }}"
                          f"QLabel {{ background: transparent; border: none; }}")
        n = len(tiles)
        bw = min(1640 if n >= 4 else 1300, host.width() - 80)
        lay = QVBoxLayout(box)
        lay.setContentsMargins(56, 44, 56, 40)
        lay.setSpacing(8)
        eb = QLabel("PANDUAN SINGKAT")
        eb.setStyleSheet(f"font-family: '{FONT_MONO}'; font-size: 18px; letter-spacing: 4px; "
                         f"color: {acc}; font-weight: 700;")
        lay.addWidget(eb)
        t = QLabel(title)
        t.setStyleSheet(f"color: {ink}; font-size: 58px; font-weight: 700; font-family: '{FONT_DISPLAY}';")
        lay.addWidget(t)
        lay.addSpacing(18)
        row = QHBoxLayout()
        row.setSpacing(20)
        tw = int((bw - 112 - 20 * (n - 1)) / n)
        pw = tw - 32
        ph = int(pw * 0.75)
        for i, (icon, label, line) in enumerate(tiles, 1):
            card = QWidget()
            card.setAttribute(Qt.WA_StyledBackground, True)
            card.setObjectName("tipCard")
            card.setStyleSheet(f"#tipCard {{ background: {COLORS['bg_mid']}; border-radius: 20px; }}")
            cl = QVBoxLayout(card)
            cl.setContentsMargins(16, 16, 16, 24)
            cl.setSpacing(10)
            pic = QLabel()
            pic.setPixmap(self._tip_pixmap(icon, pw, ph))
            pic.setFixedSize(pw, ph)
            cl.addWidget(pic)
            head = QHBoxLayout()
            head.setSpacing(12)
            if numbered:
                num = QLabel(str(i))
                num.setFixedSize(40, 40)
                num.setAlignment(Qt.AlignCenter)
                num.setStyleSheet(f"background: {acc}; color: {COLORS['cream']}; border-radius: 20px; "
                                  f"font-size: 22px; font-weight: 800;")
                head.addWidget(num, 0, Qt.AlignTop)
            lb = QLabel(label)
            lb.setWordWrap(True)
            lb.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
            lb.setStyleSheet(f"color: {ink}; font-size: 29px; font-weight: 800;")
            head.addWidget(lb, 1)
            cl.addLayout(head)
            sub = QLabel(line)
            sub.setWordWrap(True)
            sub.setAlignment(Qt.AlignLeft | Qt.AlignTop)
            sub.setStyleSheet(f"color: {soft}; font-size: 23px; font-weight: 600;")
            cl.addWidget(sub)
            cl.addStretch(1)
            card.setFixedWidth(tw)
            row.addWidget(card)
        lay.addLayout(row)
        lay.addSpacing(22)
        foot = QHBoxLayout()
        foot.setSpacing(14)
        nl = QLabel(note)
        nl.setWordWrap(True)
        nl.setStyleSheet(f"color: {soft}; font-size: 22px; font-weight: 600;")
        foot.addWidget(nl, 1)
        ok = QPushButton()
        ok.setCursor(Qt.PointingHandCursor)
        ok.setFocusPolicy(Qt.NoFocus)
        ok.setFixedHeight(80)
        ok.setMinimumWidth(320)
        ready_css = (f"QPushButton {{ background: {acc}; color: {COLORS['cream']}; "
                     f"border: 1px solid {COLORS['pink_dk']}; border-radius: 6px; font-size: 26px; "
                     f"font-weight: 800; padding: 0 44px; }}"
                     f"QPushButton:pressed {{ background: {COLORS['pink_dk']}; }}")
        wait_css = (f"QPushButton {{ background: {COLORS['pink_soft']}; color: {soft}; "
                    f"border: 1px solid {COLORS['border']}; border-radius: 6px; font-size: 26px; "
                    f"font-weight: 800; padding: 0 44px; }}")
        ok.clicked.connect(lambda: state["left"] <= 0 and self._close_guide())
        foot.addWidget(ok)
        lay.addLayout(foot)

        def tick():
            if state["left"] > 0:
                ok.setText(f"Baca dulu · {state['left']}")
                ok.setStyleSheet(wait_css)
                state["left"] -= 1
                return
            if getattr(self, "_tips_timer", None) is not None:
                self._tips_timer.stop()
            ok.setText("Oke, mengerti")
            ok.setStyleSheet(ready_css)
        tick()
        if wait > 0:
            if getattr(self, "_tips_timer", None) is None:
                self._tips_timer = QTimer(self)
                self._tips_timer.setInterval(1000)
            try:
                self._tips_timer.timeout.disconnect()
            except TypeError:
                pass
            self._tips_timer.timeout.connect(tick)
            self._tips_timer.start()
        bh = lay.totalHeightForWidth(bw) if lay.hasHeightForWidth() else ph + 400
        bh = min(max(bh + 10, ph + 380), host.height() - 60)
        box.setFixedSize(bw, bh)
        box.move((host.width() - bw) // 2, max(30, (host.height() - bh) // 2))
        self._guide_overlay = dim
        self._guide_screen = self.stack.currentIndex()
        self._guide_open = True
        LOG.info(f"[GUIDE] tips {name}" + (f" (read {wait}s)" if wait else ""))
        dim.show()
        dim.raise_()

    def _guide_pixmap(self, key, w, h):
        pm = QPixmap(w, h)
        pm.fill(Qt.transparent)
        kind, data = guide.illustration(key, BASE_DIR)
        try:
            if kind == "file" and Path(data).suffix.lower() == ".png":
                src = QPixmap(str(data))
                if not src.isNull():
                    return src.scaled(w, h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            elif kind:
                from PyQt5.QtSvg import QSvgRenderer
                r = QSvgRenderer(QByteArray(data) if kind == "svg" else str(data))
                if r.isValid():
                    p = QPainter(pm)
                    p.setRenderHint(QPainter.Antialiasing)
                    r.render(p, QRectF(0, 0, w, h))
                    p.end()
        except Exception as e:
            LOG.warning(f"[GUIDE] picture {key}: {e}")
        return pm

    def _guide_limits(self):
        t = CONFIG.get("session_timer", {}) or {}
        try:
            return float(t.get("photo_minutes", 0) or 0), float(t.get("frame_minutes", 0) or 0)
        except (TypeError, ValueError):
            return 0, 0

    def _close_guide(self):
        t = getattr(self, "_tips_timer", None)
        if t is not None:
            t.stop()
        ov = getattr(self, "_guide_overlay", None)
        self._guide_overlay = None
        self._guide_open = False
        if ov is not None:
            ov.hide()
            ov.deleteLater()

    def _show_guide(self, key=None):
        """key = one step's card (from "? Cara pakai"); None = every step (home)."""
        self._close_guide()
        host = self.centralWidget()
        acc, ink, soft = COLORS["pink"], COLORS["ink"], COLORS["ink_soft"]
        mode = "coupon" if coupon_mode() else "qris"
        seq = guide.SEQUENCE[mode]
        photo_min, frame_min = self._guide_limits()
        dim = QWidget(host)
        dim.setAttribute(Qt.WA_StyledBackground, True)
        dim.setStyleSheet("background: rgba(26, 25, 24, 175);")
        dim.setGeometry(0, 0, host.width(), host.height())
        def _tap_outside(e):          # tap outside: close (returns None, as Qt expects)
            self._close_guide()
        dim.mousePressEvent = _tap_outside
        box = QWidget(dim)
        box.setAttribute(Qt.WA_StyledBackground, True)
        box.setAttribute(Qt.WA_NoMousePropagation, True)
        box.setObjectName("guideBox")
        box.setStyleSheet(f"#guideBox {{ background: {COLORS['card']}; border-radius: 28px; }}"
                          f"QLabel {{ background: transparent; border: none; }}")
        mono = (f"font-family: '{FONT_MONO}'; font-size: 18px; letter-spacing: 4px; "
                f"color: {acc}; font-weight: 700;")

        def button(text, primary, fn):
            b = QPushButton(text)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setFixedHeight(76)
            b.setStyleSheet(
                f"QPushButton {{ background: {acc if primary else 'transparent'}; "
                f"color: {COLORS['cream'] if primary else ink}; "
                f"border: 1px solid {COLORS['pink_dk'] if primary else COLORS['lilac']}; border-radius: 6px; "
                f"font-size: 24px; font-weight: 800; padding: 0 40px; }}"
                f"QPushButton:pressed {{ background: {COLORS['pink_dk'] if primary else COLORS['pink_soft']}; }}")
            b.clicked.connect(fn)
            return b

        if key:
            key = self._guide_step_key(key)
            title, lines = guide.step_text(key, photo_min, frame_min)
            step = guide.PART_OF.get(key, key)
            n = seq.index(step) + 1 if step in seq else None
            lay = QHBoxLayout(box)
            lay.setContentsMargins(48, 44, 56, 44)
            lay.setSpacing(40)
            pic = QLabel()
            pic.setPixmap(self._guide_pixmap(key, 560, 420))
            pic.setFixedSize(560, 420)
            lay.addWidget(pic, 0, Qt.AlignVCenter)
            col = QVBoxLayout()
            col.setSpacing(14)
            eb = QLabel(f"LANGKAH {n} DARI {len(seq)}" if n else "PANDUAN")
            eb.setStyleSheet(mono)
            col.addWidget(eb)
            t = QLabel(title)
            t.setWordWrap(True)
            t.setStyleSheet(f"color: {ink}; font-size: 56px; font-weight: 700; font-family: '{FONT_DISPLAY}';")
            col.addWidget(t)
            col.addSpacing(6)
            for i, line in enumerate(lines, 1):
                row = QHBoxLayout()
                row.setSpacing(16)
                num = QLabel(f"{i:02d}")
                num.setFixedWidth(44)
                num.setAlignment(Qt.AlignRight | Qt.AlignTop)
                num.setStyleSheet(f"font-family: '{FONT_MONO}'; font-size: 20px; color: {acc}; "
                                  f"font-weight: 700; padding-top: 5px;")
                txt = QLabel(line)
                txt.setWordWrap(True)
                txt.setAlignment(Qt.AlignLeft | Qt.AlignTop)
                txt.setStyleSheet(f"color: {ink}; font-size: 26px; font-weight: 600; padding-bottom: 6px;")
                row.addWidget(num, 0, Qt.AlignTop)
                row.addWidget(txt, 1)
                col.addLayout(row)
            col.addSpacing(10)
            col.addStretch(1)
            btns = QHBoxLayout()
            btns.setSpacing(14)
            btns.addWidget(button("Oke, mengerti", True, self._close_guide))
            btns.addWidget(button("Semua langkah", False, lambda: self._show_guide(None)))
            btns.addStretch(1)
            col.addLayout(btns)
            lay.addLayout(col, 1)
            bw = min(1280, host.width() - 80)
            bh = max(520, lay.totalHeightForWidth(bw) + 24 if lay.hasHeightForWidth() else 600)
        else:
            lay = QVBoxLayout(box)
            lay.setContentsMargins(56, 48, 56, 44)
            lay.setSpacing(10)
            studio = str((CONFIG.get("ui", {}) or {}).get("studio_name") or "NEO PHOTO").upper()
            eb = QLabel(f"CARA FOTO DI {studio}")
            eb.setStyleSheet(mono)
            lay.addWidget(eb)
            t = QLabel(f"Cuma {len(seq)} langkah")
            t.setStyleSheet(f"color: {ink}; font-size: 60px; font-weight: 700; font-family: '{FONT_DISPLAY}';")
            lay.addWidget(t)
            lay.addSpacing(18)
            cards = QHBoxLayout()
            cards.setSpacing(20)
            bw = min(1780, host.width() - 80)
            cw = int((bw - 112 - 20 * (len(seq) - 1)) / len(seq))
            ph = int((cw - 32) * 0.75)
            for i, k in enumerate(seq, 1):
                k = self._guide_step_key(k)
                ttl, lns = guide.step_text(k, photo_min, frame_min)
                card = QWidget()
                card.setAttribute(Qt.WA_StyledBackground, True)
                card.setObjectName("guideCard")
                card.setStyleSheet(f"#guideCard {{ background: {COLORS['bg_mid']}; border-radius: 20px; }}")
                cl = QVBoxLayout(card)
                cl.setContentsMargins(16, 16, 16, 22)
                cl.setSpacing(8)
                pic = QLabel()
                pic.setPixmap(self._guide_pixmap(k, cw - 32, ph))
                pic.setFixedSize(cw - 32, ph)
                cl.addWidget(pic)
                nl = QLabel(f"{i:02d}")
                nl.setStyleSheet(f"font-family: '{FONT_MONO}'; font-size: 18px; color: {acc}; "
                                 f"font-weight: 700; letter-spacing: 3px; padding-left: 6px;")
                cl.addWidget(nl)
                tl = QLabel(ttl)
                tl.setAlignment(Qt.AlignLeft | Qt.AlignTop)
                px = 30                                  # one line: shrink a long title to fit
                while px > 22:
                    f = QFont(FONT_DISPLAY)
                    f.setPixelSize(px)
                    f.setWeight(QFont.Bold)
                    if QFontMetrics(f).horizontalAdvance(ttl) <= cw - 32 - 16:
                        break
                    px -= 1
                tl.setStyleSheet(f"color: {ink}; font-size: {px}px; font-weight: 700; "
                                 f"font-family: '{FONT_DISPLAY}'; padding-left: 6px;")
                cl.addWidget(tl)
                dl = QLabel(lns[0] if lns else "")
                dl.setWordWrap(True)
                dl.setAlignment(Qt.AlignLeft | Qt.AlignTop)
                dl.setStyleSheet(f"color: {soft}; font-size: 21px; font-weight: 600; padding-left: 6px;")
                cl.addWidget(dl)
                cl.addStretch(1)
                card.setFixedWidth(cw)
                cards.addWidget(card)
            lay.addLayout(cards)
            lay.addSpacing(22)
            foot = QHBoxLayout()
            foot.setSpacing(14)
            limits = []
            if photo_min:
                limits.append(f"foto {photo_min:g} menit")
            if frame_min:
                limits.append(f"pilih foto & frame {frame_min:g} menit")
            note = QLabel(("Waktu: " + " \u00b7 ".join(limits) + ". Jam ada di pojok layar.") if limits
                          else "Tekan ? Cara pakai di tiap layar kalau bingung.")
            note.setWordWrap(True)
            note.setStyleSheet(f"color: {soft}; font-size: 21px; font-weight: 600;")
            foot.addWidget(note, 1)
            foot.addWidget(button("Tutup", False, self._close_guide))
            if self.stack.currentIndex() == self.SCREEN_HOME:
                foot.addWidget(button("Mulai Sesi", True,
                                      lambda: (self._close_guide(), self._goto_layout_picker())))
            lay.addLayout(foot)
            bh = min(host.height() - 60, lay.totalHeightForWidth(bw) if lay.hasHeightForWidth() else 760)
            bh = max(bh, ph + 420)
        box.setFixedSize(bw, min(bh, host.height() - 60))
        box.move((host.width() - bw) // 2, max(30, (host.height() - box.height()) // 2))
        self._guide_overlay = dim
        self._guide_screen = self.stack.currentIndex()
        self._guide_open = True
        LOG.info(f"[GUIDE] {'step ' + key if key else 'all steps'}")
        dim.show()
        dim.raise_()

    def _show_popup(self, parent, title, body, button="OK"):
        """Big centred notice over a screen; tap OK (or wait) to close."""
        old = getattr(self, "_popup", None)
        if old is not None:
            old.deleteLater()
        dim = QWidget(parent)
        dim.setAttribute(Qt.WA_StyledBackground, True)
        dim.setStyleSheet("background: rgba(26, 25, 24, 150);")
        dim.setGeometry(0, 0, parent.width(), parent.height())
        box = QWidget(dim)
        box.setAttribute(Qt.WA_StyledBackground, True)
        box.setStyleSheet(f"background: white; border: 4px solid {COLORS['pink']}; "
                          f"border-radius: 32px;")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(48, 36, 48, 32)
        lay.setSpacing(18)
        t = QLabel(title)
        t.setAlignment(Qt.AlignCenter)
        t.setWordWrap(True)
        t.setStyleSheet(f"color: {COLORS['pink_dk']}; font-size: 38px; font-weight: 800; "
                        f"font-family: '{FONT_DISPLAY}'; border: none;")
        b = QLabel(body)
        b.setAlignment(Qt.AlignCenter)
        b.setWordWrap(True)
        b.setStyleSheet(f"color: {COLORS['ink']}; font-size: 24px; font-weight: 600; border: none;")
        ok = QPushButton(button)
        ok.setCursor(Qt.PointingHandCursor)
        ok.setFixedHeight(72)
        ok.setStyleSheet(f"""
            QPushButton {{ background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                               stop:0 {COLORS['pink']}, stop:1 {COLORS['lilac']});
                           color: white; border: none; border-radius: 36px;
                           font-size: 24px; font-weight: 900; padding: 0 48px; }}
        """)
        lay.addWidget(t)
        lay.addWidget(b)
        lay.addWidget(ok, 0, Qt.AlignHCenter)
        bw = min(760, parent.width() - 80)
        box.setFixedWidth(bw)
        box.setFixedHeight(min(parent.height() - 40, lay.totalHeightForWidth(bw)))
        box.move((parent.width() - bw) // 2, max(20, (parent.height() - box.height()) // 2))

        def close():
            if getattr(self, "_popup", None) is dim:
                self._popup = None
            dim.deleteLater()
        ok.clicked.connect(close)
        QTimer.singleShot(15000, lambda: getattr(self, "_popup", None) is dim and close())
        self._popup = dim
        dim.show()
        dim.raise_()
        QTimer.singleShot(0, lambda: getattr(self, "_popup", None) is dim and dim.raise_())

    def _pick_max(self):
        """Most photos the user may keep. With a bonus price every shot can be
        kept (the ones above the free limit are paid); otherwise poses + bonus.
        Never more than the frame screen can show (MAX_SLOTS)."""
        N = self.shots_per_session
        if self._charges_on() and _price(self.current_layout, "bonus_price") > 0:
            return min(MAX_SLOTS, len(self.all_shots))
        return min(MAX_SLOTS, len(self.all_shots), N + max(0, int(getattr(self, "extra_shots", 0) or 0)))

    def _pick_paid_count(self):
        """(paid photos, amount) for the current pick, minus already-paid ones."""
        if not self._charges_on():
            return 0, 0
        lay = self.current_layout or {}
        n = max(0, len(self._pick_order) - _free_photos(lay, self.shots_per_session)
                - self._bonus_paid_n)
        return n, n * _price(lay, "bonus_price")

    def _goto_pick_screen(self):
        N = self.shots_per_session
        M = self._pick_max()
        kept = list(getattr(self, "kept_shot_idx", []) or range(len(self.all_shots)))
        self._pick_order = kept[:N]
        self._populate_pick_grid()
        rng = f"{N}" if M <= N else f"{N}\u2013{M}"
        lay = self.current_layout or {}
        bp = _price(lay, "bonus_price") if self._charges_on() else 0
        free = _free_photos(lay, N)
        bonus_txt = (f"  \u00b7  gratis {free} foto, foto ke-{free + 1} dst {_rp(bp)}/foto"
                     if bp and M > free else "")
        self._pick_sub.setText(
            f"{N} pertama masuk frame{bonus_txt}" if bonus_txt else
            f"Pilih {rng} dari {len(self.all_shots)} foto  \u00b7  {N} pertama masuk frame"
            + ("  \u00b7  sisanya masih bisa ditukar saat edit"
               if (CONFIG.get("individual_photos", {}) or {}).get("edit_all_photos", True) else ""))
        self.pick_scroll.verticalScrollBar().setValue(0)
        self.stack.setCurrentIndex(self.SCREEN_PICK)
        QTimer.singleShot(0, self._fit_pick_layout)
        self._auto_tips("pick")

    def _populate_pick_grid(self):
        for c in self.pick_cards:
            c.deleteLater()
        self.pick_cards = []
        self._pick_pix = []
        N = self.shots_per_session
        for i, frame in enumerate(self.all_shots):
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            h, w = rgb.shape[:2]
            sc = 560.0 / max(h, w)
            if sc < 1:
                rgb = cv2.resize(rgb, (max(1, int(w * sc)), max(1, int(h * sc))),
                                 interpolation=cv2.INTER_AREA)
            rgb = np.ascontiguousarray(rgb)
            qimg = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0],
                          QImage.Format_RGB888).copy()
            self._pick_pix.append(QPixmap.fromImage(qimg))
            card = QPushButton(self.pick_host)
            card.setCursor(Qt.PointingHandCursor)
            card.clicked.connect(partial(self._on_pick_card, i))
            img = QLabel(card)
            img.setAlignment(Qt.AlignCenter)
            img.setAttribute(Qt.WA_TransparentForMouseEvents)
            img.setStyleSheet("background: transparent; border: none;")
            labels = getattr(self, "shot_labels", None) or []
            cap = QLabel(labels[i] if i < len(labels) else f"#{i + 1}", card)
            cap.setAlignment(Qt.AlignCenter)
            cap.setAttribute(Qt.WA_TransparentForMouseEvents)
            cap.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 16px; font-weight: 400; "
                              f"font-family: '{FONT_MONO}'; background: transparent; border: none;")
            badge = QLabel("", card)
            badge.setAlignment(Qt.AlignCenter)
            badge.setAttribute(Qt.WA_TransparentForMouseEvents)
            badge.setFixedSize(48, 48)
            badge.setStyleSheet(f"background: {COLORS['pink']}; color: white; font-size: 24px; "
                                f"font-weight: 900; border-radius: 24px; border: 3px solid white;")
            card.img_label, card.cap_label, card.badge = img, cap, badge
            self._add_shadow(card, blur=22, y_offset=6, alpha=110)
            card.show()
            self.pick_cards.append(card)

    def _fit_pick_layout(self):
        if not hasattr(self, "pick_screen"):
            return
        sw, sh = self.pick_screen.width(), self.pick_screen.height()
        if sw < 10 or sh < 10:
            return
        self._pick_title.setGeometry(0, 30, sw, 68)
        self._pick_sub.setGeometry(0, 100, sw, 30)
        cnt_w = 380
        self._pick_counter.setGeometry((sw - cnt_w) // 2, 140, cnt_w, 44)
        nav_h, bottom = 68, 30
        nav_y = sh - nav_h - bottom
        self.btn_pick_reset.resize(240, nav_h)
        self.btn_pick_next.resize(280, nav_h)
        self.btn_pick_reset.move(sw // 2 - 240 - 14, nav_y)
        self.btn_pick_next.move(sw // 2 + 14, nav_y)
        notice_h = max(52, self._pick_notice.heightForWidth(sw - 120) + 6)
        self._pick_notice.setGeometry(60, nav_y - notice_h - 12, sw - 120, notice_h)
        n = len(self.pick_cards)
        if n == 0:
            return
        top = 200
        view_h = nav_y - top - 16 - notice_h - 12
        self.pick_scroll.setGeometry(40, top, sw - 80, view_h)
        bar_w = 16
        avail_w = sw - 80 - bar_w
        f0 = self.all_shots[0]
        aspect = f0.shape[1] / max(1, f0.shape[0])
        gap, pad, cap_h, margin = 26, 14, 46, 18
        # Big cards in a fixed column count; extra rows scroll vertically.
        # A card is capped a bit shorter than the viewport so the next row
        # peeks in and hints that the list scrolls.
        cols = min(n, 3 if n <= 6 else 4)
        rows = -(-n // cols)
        cw = (avail_w - 2 * margin - gap * (cols - 1)) / cols
        max_card_h = view_h - 2 * margin - (60 if rows > 1 else 0)
        pw = min(cw - 2 * pad, (max_card_h - pad - cap_h) * aspect)
        if pw <= 20:
            return
        pw = int(pw)
        ph = int(pw / aspect)
        card_w, card_h = pw + 2 * pad, ph + pad + cap_h
        grid_h = rows * card_h + (rows - 1) * gap + 2 * margin
        self.pick_host.resize(avail_w, max(grid_h, view_h))
        y0 = margin + max(0, (view_h - grid_h) // 2)
        for i, card in enumerate(self.pick_cards):
            r, c = divmod(i, cols)
            in_row = min(cols, n - r * cols)
            row_w = in_row * card_w + (in_row - 1) * gap
            x = (avail_w - row_w) // 2 + c * (card_w + gap)
            y = y0 + r * (card_h + gap)
            card.setGeometry(x, y, card_w, card_h)
            pix = self._pick_pix[i].scaled(pw, ph, Qt.KeepAspectRatioByExpanding,
                                           Qt.SmoothTransformation)
            if pix.width() > pw or pix.height() > ph:
                pix = pix.copy((pix.width() - pw) // 2, (pix.height() - ph) // 2, pw, ph)
            # Unselected = photo washed toward white. A pre-dimmed pixmap, not
            # QGraphicsOpacityEffect: effects nested inside the card's drop
            # shadow get mispositioned by Qt.
            dim = QPixmap(pix)
            dp = QPainter(dim)
            dp.fillRect(dim.rect(), QColor(255, 255, 255, 140))
            dp.end()
            card.pix_on, card.pix_off = pix, dim
            card.img_label.setGeometry(pad, pad, pw, ph)
            card.img_label.setPixmap(pix)
            card.cap_label.setGeometry(0, pad + ph + 2, card_w, cap_h - 4)
            card.badge.move(card_w - card.badge.width() - 10, 10)
        self._refresh_pick_cards()

    def _refresh_pick_cards(self):
        N = self.shots_per_session
        for i, card in enumerate(self.pick_cards):
            sel = i in self._pick_order
            card.setStyleSheet(self._pick_card_style(sel))
            if sel:
                card.badge.setText(str(self._pick_order.index(i) + 1))
                card.badge.show()
                card.badge.raise_()
            else:
                card.badge.hide()
            on = getattr(card, "pix_on", None)
            if on is not None:
                card.img_label.setPixmap(on if sel else card.pix_off)
        k = len(self._pick_order)
        M = self._pick_max()
        extra = f"  (maks {M})" if M > N else ""
        self._pick_counter.setText(f"{k} dipilih  \u00b7  min {N}{extra}")
        paid_n, amount = self._pick_paid_count()
        if amount > 0:
            free = _free_photos(self.current_layout, N)
            self._pick_notice.setText(
                f"Foto tambahan: {paid_n} x "
                f"{_rp(_price(self.current_layout, 'bonus_price'))} = {_rp(amount)}"
                f"  \u00b7  bayar QRIS setelah Lanjut")
            if not self._pick_notice.isVisible():
                self._pick_notice.show()
                self._fit_pick_layout()
            if getattr(self, "_popup", None) is None:
                self._pick_notice.raise_()
            if not self._bonus_warned:
                self._bonus_warned = True
                bp = _price(self.current_layout, "bonus_price")
                self._show_popup(
                    self.pick_screen, "Wah, fotonya cakep semua ya, Kak!",
                    f"Paket Kakak sudah termasuk {free} foto.\n"
                    f"Mau simpan lebih banyak? Bisa banget!\n"
                    f"Foto ke-{free + 1} dan seterusnya cukup {_rp(bp)} per foto.\n\n"
                    f"Pembayarannya pakai QRIS setelah tekan Lanjut ya.",
                    button="Oke, lanjut pilih")
        else:
            self._pick_notice.hide()
        ready = (N <= k <= M)
        self.btn_pick_next.setEnabled(ready)
        if ready:
            self.btn_pick_next.setStyleSheet(f"""
                QPushButton {{
                    background: qlineargradient(x1:0, y1:0, x2:1, y2:0,
                        stop:0 {COLORS['pink']}, stop:1 {COLORS['lilac']});
                    color: white; border: 3px solid white;
                    border-radius: 34px; font-size: 22px; font-weight: 900;
                }}
                QPushButton:hover {{ background: {COLORS['pink_dk']}; }}
            """)
        else:
            self.btn_pick_next.setStyleSheet("""
                QPushButton { background: #EFE3EA; color: #C4B2C0; border: 3px solid white;
                              border-radius: 34px; font-size: 22px; font-weight: 900; }
            """)

    def _on_pick_card(self, i):
        M = self._pick_max()
        if i in self._pick_order:
            self._pick_order.remove(i)
        elif len(self._pick_order) < M:
            self._pick_order.append(i)
        else:
            # Already full: swap out the most recent pick so a tap always
            # does something visible.
            self._pick_order[-1] = i
        self._refresh_pick_cards()

    def _pick_reset(self):
        self._pick_order = []
        self._refresh_pick_cards()

    def _confirm_pick(self):
        if not (self.shots_per_session <= len(self._pick_order) <= self._pick_max()):
            return
        # Bonus photos (kept above the package's free photos) are paid here,
        # before the frame screen. Only photos not paid for yet are charged.
        if self._charges_on():
            bonus_n, amount = self._pick_paid_count()
            if amount > 0:
                self._begin_payment(amount, f"Foto bonus: {bonus_n} foto",
                                    on_paid=lambda n=bonus_n: self._bonus_paid(n),
                                    on_abort=self._back_to_pick, kind="bonus")
                return
        self._confirm_pick_now()

    def _bonus_paid(self, n):
        self._bonus_paid_n += n
        self._confirm_pick_now()

    def _back_to_pick(self):
        self.stack.setCurrentIndex(self.SCREEN_PICK)
        QTimer.singleShot(0, self._fit_pick_layout)

    def _set_pool(self, picks):
        """Frame screen order: the picks first (the first N fill the frame);
        with "edit_all_photos" the shots not picked come after them, so any
        photo can still be swapped into the frame. A swap moves the photo, not
        the count: the number of kept (paid) photos stays the same."""
        picks = [i for i in picks if 0 <= i < len(self.all_shots)]
        rest = []
        if bool((CONFIG.get("individual_photos", {}) or {}).get("edit_all_photos", True)):
            rest = [i for i in range(len(self.all_shots)) if i not in picks]
        self.pick_pool = picks + rest
        self.pick_keep = len(picks)
        self._apply_pool_order()

    def _confirm_pick_now(self):
        self._set_pool(self._pick_order)
        LOG.info(f"[PICK] kept shots {[i + 1 for i in self.picked_indices]} of {len(self.all_shots)}")
        self._goto_frame_picker()

    def _update_captured_previews(self):
        title = getattr(self, "cap_thumbs_title", None)
        if title is not None:
            n = max(1, min(MAX_SLOTS, self.total_shots))
            title.setText(f"FOTO KAMU ({min(len(self.captured_frames), n)}/{n})")
        for idx, slot in enumerate(self.slot_widgets):
            if slot.image_label is not None:
                slot.image_label.deleteLater()
                slot.image_label = None
            if idx < len(self.captured_frames):
                frame = self.captured_frames[idx]
                slot.placeholder_text.hide()
                slot.setStyleSheet("background: white; border: 2px solid white; border-radius: 14px;")
                sw_s = max(slot.width() - 4, 10)
                sh_s = max(slot.height() - 4, 10)
                cache_key = f"{idx}_{sw_s}x{sh_s}"
                if cache_key not in self.thumbnail_cache:
                    rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
                    qimg = QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format_RGB888)
                    pix = QPixmap.fromImage(qimg).scaled(sw_s, sh_s, Qt.KeepAspectRatioByExpanding, Qt.SmoothTransformation)
                    if pix.width() > sw_s or pix.height() > sh_s:
                        cx = (pix.width() - sw_s) // 2
                        cy = (pix.height() - sh_s) // 2
                        pix = pix.copy(cx, cy, sw_s, sh_s)
                    self.thumbnail_cache[cache_key] = pix
                img_lbl = QLabel(slot)
                img_lbl.setAlignment(Qt.AlignCenter)
                img_lbl.setStyleSheet("background: transparent; border-radius: 12px;")
                img_lbl.setPixmap(self.thumbnail_cache[cache_key])
                img_lbl.setGeometry(2, 2, sw_s, sh_s)
                img_lbl.setScaledContents(False)
                img_lbl.show()
                slot.image_label = img_lbl
            else:
                slot.setStyleSheet("""
                    background: rgba(255, 255, 255, 0.85);
                    border: 3px dashed #FFB3CD;
                    border-radius: 14px;
                """)
                slot.placeholder_text.setText(f"{idx+1}")
                slot.placeholder_text.show()

    def _detect_slot_rects(self, overlay_pil, target_count=None, path=None):
        if target_count is None:
            target_count = self.shots_per_session
        try:
            order_key = (self.current_layout or {}).get("slot_order") or CONFIG.get("slot_order", "legacy")
        except Exception:
            order_key = CONFIG.get("slot_order", "legacy")
        # Cache by the frame actually measured (not whichever frame is selected).
        src = path or self.overlay_path or ""
        path_key = f"{src}|{target_count}|{order_key}"
        if path_key in self._slot_rect_cache:
            return self._slot_rect_cache[path_key]
        arr = np.array(overlay_pil)
        h, w = arr.shape[:2]
        alpha = arr[:, :, 3]
        rgb = arr[:, :, :3]
        # Photo holes: mostly transparent (alpha < 128). Frames exported from
        # Canva/Photoshop often leave holes slightly opaque instead of 0.
        transparent_mask = (alpha < SLOT_ALPHA_MAX)
        if transparent_mask.any():
            slot_mask = transparent_mask
        else:
            brightness = rgb.mean(axis=2)
            slot_mask = brightness < 25
        if not slot_mask.any():
            self._slot_rect_cache[path_key] = None
            return None
        mask_u8 = slot_mask.astype(np.uint8) * 255
        num_labels, _, stats, _ = cv2.connectedComponentsWithStats(mask_u8, connectivity=4)
        if num_labels <= 1:
            self._slot_rect_cache[path_key] = None
            return None
        min_area = 0.01 * w * h
        candidates = []
        for lbl in range(1, num_labels):
            x, y, cw, ch, area = stats[lbl]
            if area < min_area: continue
            if cw > 0.95 * w and ch > 0.95 * h: continue
            candidates.append((x, y, cw, ch, area))
        candidates.sort(key=lambda r: r[4], reverse=True)
        fname = Path(str(src)).name
        if len(candidates) < target_count:
            if not candidates:
                self._slot_rect_cache[path_key] = None
                return None
            # Use the frame's own holes rather than a generic grid that ignores it.
            LOG.warning(f"[FRAME] {fname}: {len(candidates)} photo slots but layout "
                        f"has {target_count} poses - extra photos are left out")
        elif len(candidates) > target_count:
            # Extra holes the same size as real slots are slots too (frame made
            # for more poses than the layout): fill them instead of leaving
            # them empty. Much smaller holes stay decoration.
            nth = candidates[target_count - 1][4]
            extra = [c for c in candidates[target_count:] if c[4] >= 0.8 * nth]
            if extra:
                LOG.warning(f"[FRAME] {fname}: {target_count + len(extra)} photo slots "
                            f"but layout has {target_count} poses - repeating photos "
                            f"(set \"poses\": {target_count + len(extra)} for this layout)")
            candidates = candidates[:target_count] + extra
        rects = [(x, y, cw, ch) for (x, y, cw, ch, _) in candidates]
        order = None
        try:
            order = (self.current_layout or {}).get("slot_order")
        except Exception:
            order = None
        if not order:
            order = CONFIG.get("slot_order", "legacy")
        ordered = self._order_slots(rects, order, w, h, target_count)
        self._slot_rect_cache[path_key] = ordered
        return ordered

    @staticmethod
    def _order_slots(rects, order, w, h, target_count):
        rects_sorted = sorted(rects, key=lambda r: (r[1] + r[3] / 2))
        rows = []
        row_threshold = h * 0.05
        for r in rects_sorted:
            cy = r[1] + r[3] / 2
            placed = False
            for row in rows:
                row_cy = sum(rr[1] + rr[3] / 2 for rr in row) / len(row)
                if abs(cy - row_cy) < row_threshold:
                    row.append(r)
                    placed = True
                    break
            if not placed:
                rows.append([r])
        if order == "row_lr_tb":
            out = []
            for row in rows:
                row.sort(key=lambda r: r[0])
                out.extend(row)
            return out
        if order == "row_rl_tb":
            out = []
            for row in rows:
                row.sort(key=lambda r: r[0], reverse=True)
                out.extend(row)
            return out
        if order in ("col_tb_lr", "col_tb_rl"):
            rects_x = sorted(rects, key=lambda r: (r[0] + r[2] / 2))
            cols = []
            col_threshold = w * 0.05
            for r in rects_x:
                cx = r[0] + r[2] / 2
                placed = False
                for col in cols:
                    col_cx = sum(rr[0] + rr[2] / 2 for rr in col) / len(col)
                    if abs(cx - col_cx) < col_threshold:
                        col.append(r)
                        placed = True
                        break
                if not placed:
                    cols.append([r])
            if order == "col_tb_rl":
                cols = list(reversed(cols))
            out = []
            for col in cols:
                col.sort(key=lambda r: r[1])
                out.extend(col)
            return out
        out = []
        for row in rows:
            row.sort(key=lambda r: r[0])
            out.extend(row)
        if target_count == 4 and len(out) == 4:
            x_median = sorted(r[0] + r[2] / 2 for r in out)[len(out) // 2]
            left  = sorted([r for r in out if r[0] + r[2] / 2 <= x_median], key=lambda r: r[1])
            right = sorted([r for r in out if r[0] + r[2] / 2 >  x_median], key=lambda r: r[1])
            if len(left) == 2 and len(right) == 2:
                out = left + right
        return out

    def _build_final_canvas(self, with_stickers=True, with_decos=True):
        """The print: photos in the frame. with_stickers=False leaves out the face
        stickers and the added stickers (soft file without stickers);
        with_decos=False leaves out only the added ones (the frame screen draws
        those itself so they can be dragged)."""
        if not self.overlay_path:
            return None
        overlay = Image.open(self.overlay_path).convert("RGBA")
        ow, oh = overlay.size
        slot_to_pose = self._slot_to_pose_mapping()
        slot_count = len(slot_to_pose) if slot_to_pose else self.shots_per_session
        rects = self._detect_slot_rects(overlay, target_count=slot_count, path=self.overlay_path)
        if rects is None:
            LOG.warning(f"[FRAME] {Path(str(self.overlay_path)).name}: no photo holes "
                        f"found - using a plain grid")
            rects = fallback_slot_rects(ow, oh, slot_count)
        ov = np.array(overlay)
        alpha_arr = ov[:, :, 3]
        has_transparent_slots = bool((alpha_arr < SLOT_ALPHA_MAX).any())
        if has_transparent_slots:
            # Make the holes fully clear so a half-opaque hole can't wash the
            # photo out with white; anti-aliased edges (alpha >= 128) stay.
            ov[:, :, 3] = np.where(alpha_arr < SLOT_ALPHA_MAX, 0, alpha_arr)
            overlay = Image.fromarray(ov, "RGBA")
        slot_pose_pairs = []
        for slot_idx, rect in enumerate(rects):
            if slot_to_pose:
                pose_idx = slot_to_pose[slot_idx] if slot_idx < len(slot_to_pose) else slot_idx
            else:
                pose_idx = slot_idx
            if pose_idx >= len(self.captured_frames) and self.captured_frames:
                pose_idx %= len(self.captured_frames)   # more slots than photos
            if 0 <= pose_idx < len(self.captured_frames):
                slot_pose_pairs.append((rect, pose_idx))
        canvas = Image.new("RGBA", (ow, oh), (255, 255, 255, 255))
        self._fp_hits = list(slot_pose_pairs)      # hole rects, for taps on the preview
        self._fp_canvas_wh = (ow, oh)
        flt = getattr(self, "current_filter", "none")
        if has_transparent_slots:
            masks = _hole_masks(np.array(overlay)[:, :, 3], [r for r, _ in slot_pose_pairs])
            for (rect, pose_idx), mask in zip(slot_pose_pairs, masks):
                x, y, cw, ch = rect
                if cw < 1 or ch < 1: continue
                f = self._with_sticker(self.captured_frames[pose_idx], with_stickers)
                adj = self._adjust_for(pose_idx)
                if adj is not None:
                    # Placed by the guest on the frame screen.
                    img_bgr = crop_adjusted(f, int(cw), int(ch), adj)
                    img_bgr = apply_filter(img_bgr, flt)
                    img = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))
                    if mask is None:
                        canvas.paste(img, (int(x), int(y)))
                    else:
                        canvas.paste(img, (int(x), int(y)), Image.fromarray(mask, "L"))
                    continue
                # Filter at about the size it will be placed, then position it.
                if mask is None:
                    img_bgr = crop_center_to_aspect(f, cw, ch, fit_mode=getattr(self, "fit_mode", "cover"))
                else:
                    sc = 2.0 * max(cw, ch) / float(max(f.shape[:2]))
                    img_bgr = cv2.resize(f, None, fx=sc, fy=sc, interpolation=cv2.INTER_AREA) \
                        if sc < 1.0 else f
                img_bgr = apply_filter(img_bgr, flt)
                place_photo_in_hole(canvas, img_bgr, rect, mask,
                                    fit_mode=getattr(self, "fit_mode", "cover"))
            canvas.paste(overlay, (0, 0), overlay)
        else:
            canvas.paste(overlay, (0, 0), overlay)
            for (rect, pose_idx) in slot_pose_pairs:
                x, y, cw, ch = rect
                if cw < 1 or ch < 1: continue
                f = self._with_sticker(self.captured_frames[pose_idx], with_stickers)
                adj = self._adjust_for(pose_idx)
                if adj is not None:
                    img_bgr = crop_adjusted(f, int(cw), int(ch), adj)
                else:
                    img_bgr = crop_center_to_aspect(f, cw, ch, fit_mode=getattr(self, "fit_mode", "cover"))
                img_bgr = apply_filter(img_bgr, flt)
                img = Image.fromarray(cv2.cvtColor(img_bgr, cv2.COLOR_BGR2RGB))
                canvas.paste(img, (x, y))
        if with_stickers and with_decos:
            self._paste_decos(canvas)
        return canvas

    def _paste_decos(self, canvas):
        """Stickers added on the frame screen, on top of everything (PIL)."""
        ow, oh = canvas.size
        for d in list(getattr(self, "decos", []) or []):
            try:
                im = Image.open(stickers.file_path(d["file"])).convert("RGBA")
                tw = max(2, int(round(d["w"] * ow)))
                th = max(2, int(round(tw * im.height / float(im.width))))
                im = im.resize((tw, th), Image.LANCZOS)
                if d.get("rot"):
                    im = im.rotate(-d["rot"], resample=Image.BICUBIC, expand=True)
                layer = Image.new("RGBA", (ow, oh), (0, 0, 0, 0))
                layer.paste(im, (int(round(d["x"] * ow - im.width / 2.0)),
                                 int(round(d["y"] * oh - im.height / 2.0))))   # may stick out: clipped
                canvas.alpha_composite(layer)
            except Exception as e:
                LOG.warning(f"[DECO] {d.get('file')}: {e}")

    def _retouched(self, frame, retouch):
        """The photo at <= RETOUCH_MAX_SIDE px with the beauty retouch (cached per
        photo, independent of the sticker, so changing stickers is quick)."""
        cache = self.__dict__.setdefault("_bty_cache", {})
        key = (id(frame), retouch)
        hit = cache.get(key)
        if hit is not None and hit[0] is frame:
            return hit[1]
        h, w = frame.shape[:2]
        s = min(1.0, RETOUCH_MAX_SIDE / float(max(h, w)))
        img = cv2.resize(frame, (max(1, int(w * s)), max(1, int(h * s))),
                         interpolation=cv2.INTER_AREA) if s < 1.0 else frame
        if retouch > 0:
            img = beauty.beautify(img, retouch)
        if len(cache) >= 24:                       # one session never has this many photos
            cache.pop(next(iter(cache)))
        cache[key] = (frame, img)
        return img

    def _sticker_of(self, frame):
        """Face sticker the photo was taken with ("" = none)."""
        hit = (getattr(self, "_shot_sticker", None) or {}).get(id(frame))
        return hit[1] if hit is not None and hit[0] is frame else ""

    def _with_sticker(self, frame, with_stickers=True):
        """The photo as the guest took it: beauty retouch, then its face sticker.
        A copy of at most RETOUCH_MAX_SIDE px (plenty for the print holes); the
        stored photo stays untouched. Cached per photo."""
        sid = self._sticker_of(frame) if (with_stickers and _stickers_on()) else ""
        retouch = _beauty_level() if (getattr(self, "beauty_on", False) and _beauty_on()) else 0.0
        costar = self._costar_of(frame) if frame is not None else None
        if (not sid and retouch <= 0 and not costar) or frame is None:
            return frame
        base = self._retouched(frame, retouch)
        if not sid and not costar:
            return base
        cache = self.__dict__.setdefault("_stk_cache", {})
        key = (id(frame), sid, retouch, costar)
        hit = cache.get(key)
        if hit is None or hit[0] is not frame:
            if len(cache) >= 24:
                cache.pop(next(iter(cache)))
            fcache = self.__dict__.setdefault("_face_cache", {})
            fhit = fcache.get(id(frame)) if sid else (base, [])
            if fhit is None or fhit[0] is not base:
                try:
                    fhit = (base, stickers.find_faces(base))   # once per photo, not per sticker
                except Exception as e:
                    LOG.warning(f"[STICKER] face detection failed: {e}")
                    fhit = (base, [])
                fcache[id(frame)] = fhit
            img = stickers.draw(base, sid, fhit[1]) if sid else base
            if costar:
                img = fotobareng.apply(img, *costar)     # co-star on top of everything
            hit = (frame, img)
            cache[key] = hit
        return hit[1]

    @staticmethod
    def _face_sticker_items():
        """Face stickers for the live-view picker: [{id, label, file, category}]."""
        return [{"id": st["id"], "label": st["label"], "file": st["parts"][0]["file"],
                 "category": st.get("category") or "Lainnya"} for st in stickers.catalog()]

    @staticmethod
    def _deco_items():
        """Every sticker picture once, for adding anywhere on the print."""
        out, seen = [], set()
        for st in stickers.catalog():
            for p in st["parts"]:
                if p["file"] not in seen:
                    seen.add(p["file"])
                    out.append({"id": p["file"], "label": "", "file": p["file"],
                                "category": st.get("category") or "Lainnya"})
        return out

    def _sticker_buttons(self, parent, icon, on_pick, items=None, none_label="Tanpa", checkable=True):
        """Buttons for "no sticker" (none_label) + every item: [(id, button)]."""
        out = []
        items = self._face_sticker_items() if items is None else items
        rows = ([("", none_label, None)] if none_label else []) + [
            (it["id"], it["label"], it.get("pixmap") or it["file"]) for it in items]
        for sid, label, file in rows:
            b = QToolButton(parent)
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon if label else Qt.ToolButtonIconOnly)
            b.setCheckable(checkable)
            b.setAutoExclusive(checkable)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setText(label)
            b.setFixedSize(icon + 30, icon + 40)
            if file:
                pm = file if isinstance(file, QPixmap) else QPixmap(stickers.file_path(file))
                if not pm.isNull():
                    b.setIcon(QIcon(pm.scaled(icon, icon, Qt.KeepAspectRatio, Qt.SmoothTransformation)))
                    b.setIconSize(QSize(icon, icon))
            b.setStyleSheet(f"""
                QToolButton {{ background: {COLORS['card']}; color: {COLORS['ink']};
                               border: 1px solid {COLORS['border']}; border-radius: 6px;
                               font-size: 14px; font-weight: 700; padding: 4px; }}
                QToolButton:checked {{ border: 3px solid {COLORS['pink']}; }}""")
            b.clicked.connect(partial(on_pick, sid))
            out.append((sid, b))
        return out

    def _sticker_picker(self, parent, col_layout, icon, btn_w, btn_h, cols, scroll,
                        items=None, on_pick=None, none_label="Tanpa", checkable=True):
        """Category tabs + a grid of sticker buttons (one category at a time).
        Adds itself to col_layout; returns the picker dict."""
        items = self._face_sticker_items() if items is None else items
        btns = self._sticker_buttons(parent, icon, on_pick or self._pick_sticker, items,
                                     none_label, checkable)
        for _, b in btns:
            b.setFixedSize(btn_w, btn_h)
            if btn_w < 90:
                b.setStyleSheet(b.styleSheet().replace("font-size: 14px", "font-size: 12px"))
        cats = []
        for it in items:
            if it["category"] not in cats:
                cats.append(it["category"])
        picker = {"btns": btns, "cols": cols, "cat": cats[0] if cats else "", "chips": {},
                  "cat_of": {it["id"]: it["category"] for it in items}}
        if len(cats) > 1:
            chips = QWidget(parent)
            chips.setStyleSheet("background: transparent;")
            cg = QGridLayout(chips)
            cg.setContentsMargins(0, 0, 0, 0)
            cg.setSpacing(6)
            per_row = 3
            for i, cat in enumerate(cats):
                c = QPushButton(cat, chips)
                c.setCheckable(True)
                c.setFocusPolicy(Qt.NoFocus)
                c.setCursor(Qt.PointingHandCursor)
                c.setFixedHeight(36)
                c.setMinimumWidth(10)
                c.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
                c.setStyleSheet(f"""
                    QPushButton {{ background: {COLORS['card']}; color: {COLORS['ink']};
                                   border: 1px solid {COLORS['border']}; border-radius: 18px;
                                   font-size: 13px; font-weight: 800; padding: 0 6px; }}
                    QPushButton:checked {{ background: {COLORS['pink']}; color: white;
                                           border: 1px solid {COLORS['pink']}; }}""")
                c.clicked.connect(partial(self._show_sticker_cat, picker, cat))
                cg.addWidget(c, i // per_row, i % per_row)
                picker["chips"][cat] = c
            col_layout.addWidget(chips)
        host = QWidget()
        host.setStyleSheet("background: transparent;")
        grid = QGridLayout(host)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(8)
        grid.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        for _, b in btns:
            b.setParent(host)
        picker["grid"] = grid
        if scroll:
            area = QScrollArea(parent)
            area.setWidgetResizable(True)
            area.setFrameShape(QFrame.NoFrame)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            area.setStyleSheet("QScrollArea { border: none; background: transparent; }")
            area.viewport().setStyleSheet("background: transparent;")
            area.setWidget(host)
            enable_touch_scroll(area)
            col_layout.addWidget(area, 1)
            picker["area"] = area
        else:
            col_layout.addWidget(host)
        self._show_sticker_cat(picker, picker["cat"])
        return picker

    def _show_sticker_cat(self, picker, cat):
        """Show "Tanpa" + the stickers of one category in the picker's grid."""
        picker["cat"] = cat
        for c_name, chip in picker["chips"].items():
            chip.setChecked(c_name == cat)
        grid = picker["grid"]
        for _, b in picker["btns"]:
            grid.removeWidget(b)
            b.hide()
        shown = [b for sid, b in picker["btns"]
                 if not sid or not picker["chips"] or picker["cat_of"].get(sid) == cat]
        cols = max(1, picker["cols"])
        for i, b in enumerate(shown):
            grid.addWidget(b, i // cols, i % cols)
            b.show()
        area = picker.get("area")
        if area is not None:
            area.verticalScrollBar().setValue(0)

    # ---- Foto bareng ---------------------------------------------------------
    @staticmethod
    def _fb_items():
        out = []
        for st in fotobareng.sets():
            pm = None
            th = fotobareng.thumbnail(st["id"])
            if th is not None and th.size:
                rgba = cv2.cvtColor(th, cv2.COLOR_BGRA2RGBA)
                pm = QPixmap.fromImage(QImage(rgba.data, rgba.shape[1], rgba.shape[0],
                                              rgba.strides[0], QImage.Format_RGBA8888).copy())
            out.append({"id": st["id"], "label": st["label"][:10], "file": None, "pixmap": pm,
                        "category": "Foto Bareng"})
        return out

    def _show_side_tab(self, key):
        if key == "bareng" and not _fb_on():
            key = "sticker"
        if key == "sticker" and not _stickers_on("live") and _fb_on():
            key = "bareng"
        self._side_tab = key
        self._side_pages.setCurrentIndex(0 if key == "sticker" else 1)
        for k, t in self._side_tabs.items():
            t.setChecked(k == key)

    def _sync_side_tabs(self):
        both = _stickers_on("live") and _fb_on()
        self._side_tab_row.setVisible(both)
        self._cap_title.setVisible(not both)
        self._cap_title.setText("FOTO BARENG" if (_fb_on() and not _stickers_on("live")) else "STICKER")
        self._show_side_tab(getattr(self, "_side_tab", "sticker"))

    def _pick_costar(self, cid):
        self.costar_id = cid
        LOG.info(f"[FOTOBARENG] {cid or 'none'}")
        for c_id, b in getattr(self, "_fb_btns", []):
            b.setChecked(c_id == cid)

    def _costar_of(self, frame):
        """(set, pose index, hole aspect) the photo was taken with, or None."""
        hit = (getattr(self, "_shot_costar", None) or {}).get(id(frame))
        return hit[1] if hit is not None and hit[0] is frame else None

    def _live_costar(self, frame, is_cropped):
        cid = getattr(self, "costar_id", "") if _fb_on() else ""
        if not cid:
            return frame
        pose_idx = (self.current_step - 1) % max(1, self.shots_per_session)
        aspect = None
        if _full_frame() and not is_cropped and pose_idx < len(self.pose_aspects):
            aspect = self.pose_aspects[pose_idx]
        return fotobareng.apply(frame, cid, self.current_step - 1, aspect)

    def _pick_sticker(self, sid):
        self.sticker_id = sid
        LOG.info(f"[STICKER] {sid or 'none'}")
        self._sync_sticker_buttons()       # photos already taken keep their own sticker

    def _sync_sticker_buttons(self):
        sid = getattr(self, "sticker_id", "")
        for picker in (getattr(self, "_cap_picker", None),):
            if picker and sid and picker["chips"] and picker["cat_of"].get(sid, picker["cat"]) != picker["cat"]:
                self._show_sticker_cat(picker, picker["cat_of"][sid])   # show the picked one
        for group in (getattr(self, "_cap_sticker_btns", []),):
            for s_id, b in group:
                b.setChecked(s_id == sid)
        bar = getattr(self, "cap_sticker_bar", None)
        if bar is not None:
            bar.setVisible(_side_panel_on())
            self._sync_side_tabs()
        cid = getattr(self, "costar_id", "")
        for c_id, b in getattr(self, "_fb_btns", []):
            b.setChecked(c_id == cid)
        box = getattr(self, "fp_sticker_box", None)
        if box is not None:
            box.setVisible(_stickers_on())

    def _photo_key(self, idx):
        """Same key as the frame-screen thumbnails: the photo, not its slot, so a
        placement follows the photo when two photos swap places."""
        if self.pick_pool and self.all_shots and idx < len(self.pick_pool):
            return self.pick_pool[idx]
        return f"c{idx}"

    def _adjust_for(self, pose_idx):
        return (getattr(self, "_adjust", None) or {}).get(self._photo_key(pose_idx))

    def _open_adjust(self, pose_idx, rect):
        """Editor over the frame screen: move / zoom one photo inside its hole."""
        if pose_idx >= len(self.captured_frames):
            return
        host = self.frames_screen
        dim = QWidget(host)
        dim.setAttribute(Qt.WA_StyledBackground, True)
        dim.setStyleSheet("background: rgba(26, 25, 24, 200);")
        dim.setGeometry(0, 0, host.width(), host.height())
        _, _, rw, rh = rect
        aspect = rw / float(max(1, rh))
        vh = int(host.height() * 0.62)
        vw = int(vh * aspect)
        if vw > host.width() * 0.7:
            vw = int(host.width() * 0.7)
            vh = int(vw / aspect)
        title = QLabel(f"Atur foto {pose_idx + 1}", dim)
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet("color: white; font-size: 34px; font-weight: 800; background: transparent;")
        title.setGeometry(0, 30, host.width(), 50)
        hint = QLabel("Geser foto dengan jari  \u00b7  perbesar dengan + / \u2212", dim)
        hint.setAlignment(Qt.AlignCenter)
        hint.setStyleSheet("color: rgba(255,255,255,0.8); font-size: 18px; font-weight: 600; "
                           "background: transparent;")
        hint.setGeometry(0, 82, host.width(), 30)
        view = AdjustView(dim)
        view.setStyleSheet("background: black; border: 2px solid white;")
        top = 124
        view.setGeometry((host.width() - vw) // 2, top, vw, vh)
        f = self._with_sticker(self.captured_frames[pose_idx])
        view.set_photo(f, aspect, self._adjust_for(pose_idx) or (1.0, 0.5, 0.5))
        row_y = top + vh + 24
        btn_css = ("QPushButton { background: white; color: #1A1918; border: 1px solid white; "
                   "border-radius: 6px; font-size: 24px; font-weight: 800; }"
                   "QPushButton:pressed { padding-top: 2px; }")
        specs = (("\u2212", 90, lambda: view.zoom_by(1 / 1.15)),
                 ("+", 90, lambda: view.zoom_by(1.15)),
                 ("Reset", 160, lambda: (setattr(view, "adj", (1.0, 0.5, 0.5)), view.render())),
                 ("Selesai", 220, None))
        total = sum(w for _, w, _ in specs) + 16 * (len(specs) - 1)
        x = (host.width() - total) // 2
        for text, w, fn in specs:
            b = QPushButton(text, dim)
            b.setGeometry(x, row_y, w, 70)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setStyleSheet(btn_css if fn else btn_css.replace("background: white; color: #1A1918",
                                                               f"background: {COLORS['pink']}; color: white")
                            .replace("border: 1px solid white", f"border: 1px solid {COLORS['pink']}"))
            if fn:
                b.clicked.connect(fn)
            else:
                def done():
                    if not hasattr(self, "_adjust") or self._adjust is None:
                        self._adjust = {}
                    key = self._photo_key(pose_idx)
                    self._adjust[key] = view.adj
                    LOG.info(f"[FRAME] photo {pose_idx + 1} placed: zoom {view.adj[0]:.2f} "
                             f"centre {view.adj[1]:.2f},{view.adj[2]:.2f}")
                    dim.deleteLater()
                    self._adjust_close = None
                    self._fp_thumb_cache = {k: v for k, v in self._fp_thumb_cache.items()
                                            if k[0] != key}
                    self._populate_fp_slots()
                    self._render_fp_preview()
                b.clicked.connect(done)
                self._adjust_close = done          # the frame timer closes it, keeping the change
            x += w + 16
        dim.show()
        dim.raise_()

    def _slot_to_pose_mapping(self):
        m = self.current_layout.get("slot_to_pose") if self.current_layout else None
        if not m or not isinstance(m, list):
            return None
        N = self.shots_per_session
        try:
            m = [int(x) for x in m]
        except (TypeError, ValueError):
            return None
        if not all(0 <= x < N for x in m):
            return None
        return m

    # ============= NEW FLOW: PRINT → DONE → BG (BTS + LIVE + UPLOAD) =============
    def _extras_charge(self):
        """(amount, description) for extra printed copies (bonus photos are
        paid separately on the pick screen)."""
        prints_n = max(0, int(getattr(self, "extra_prints", 0) or 0))
        return prints_n * _price(self.current_layout, "extra_print_price"), \
            f"Cetak tambahan: {prints_n} lembar"

    def _extras_paid(self):
        self._extras_cleared = True
        self._goto_print()

    def _back_to_frames(self):
        self.stack.setCurrentIndex(self.SCREEN_FRAMES)
        QTimer.singleShot(0, self._fit_fp_layout)

    def _goto_print(self):
        # Extra prints cost extra: pay that first (QRIS),
        # then continue. Cancel/timeout returns to the frame screen.
        if self._charges_on() and not self._extras_cleared:
            amount, desc = self._extras_charge()
            if amount > 0:
                self._begin_payment(amount, desc, on_paid=self._extras_paid,
                                    on_abort=self._back_to_frames, kind="extras")
                return
        self._extras_cleared = False
        self._goto_print_now()

    def _goto_print_now(self):
        """LANJUT from frame picker. New flow:
          1. Build final canvas (in memory)
          2. Show 'Menyiapkan folder...' screen
          3. Create GDrive subfolder + upload thank-you message (SYNC)
          4. Get folder URL → use for QR stamp
          5. Print STAMPED copy (in-memory, never saved)
          6. Save CLEAN PNG to disk
          7. Show Done screen
          8. Background: gen BTS + LIVE videos → upload photo + videos
        """
        self._stop_phase()
        try:
            self.temp_canvas = self._build_final_canvas()
            # Saved / uploaded copy without stickers when the admin says so.
            self._soft_canvas = None
            if not _sticker_soft_file() and (self.decos or any(
                    self._sticker_of(f) for f in (self.captured_frames or []))):
                self._soft_canvas = self._build_final_canvas(with_stickers=False)
        except Exception as e:
            QMessageBox.critical(self, "Error", f"Gagal komposit: {e}")
            self._reset_to_home()
            return
        if self.temp_canvas is None:
            QMessageBox.critical(self, "Error", "Canvas final kosong")
            self._reset_to_home()
            return

        self._release_camera()   # end the camera session; next session reopens it
        self.stack.setCurrentIndex(self.SCREEN_PRINT)
        self.print_progress.setValue(0)
        self.print_pct.setText("0%")
        self.print_title.setText("Menyiapkan folder…")
        self.print_status.setText("Membuat folder GDrive & upload pesan ucapan…")

        # Per-session identity.
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        self._session_password = f"{random.randint(0, 999999):06d}"
        rand_suffix = f"{random.randint(0, 0xFFFF):04x}"
        gd_cfg = _load_gdrive_config()
        event_name = (gd_cfg.get("event_name") or "Session").strip().replace(" ", "-")
        if not getattr(self, "_session_id", None):     # normally set right after payment
            self._session_id = f"{event_name}-{ts}-{rand_suffix}"

        self._pending_ts = ts
        self._pending_layout = dict(self.current_layout) if self.current_layout else None
        self._pending_folder_id = None
        self._pending_folder_url = None
        self._pending_share_url = None          # website soft file page (QR target)
        self._pending_share_item = None
        self._pending_uploader = None
        self._pending_upload_reason = None
        self._pending_all_shots = list(self.all_shots or self.captured_frames)
        self._pending_picked = list(self.picked_indices or range(len(self._pending_all_shots)))
        self._pending_frame_n = self.shots_per_session
        self._pending_filter = getattr(self, "current_filter", "none")
        self._pending_sticker = getattr(self, "sticker_id", "") if _stickers_on() else ""
        self._pending_shot_stickers = [self._sticker_of(f) for f in self._pending_all_shots]
        self._pending_shot_costars = [self._costar_of(f) for f in self._pending_all_shots]
        self._pending_beauty = bool(getattr(self, "beauty_on", False)) and _beauty_on()
        self._pending_indiv_fx = self.chk_indiv_fx.isChecked()
        coupon = getattr(self, "_coupon", None)
        self._pending_coupon = dict(coupon) if coupon else None
        self._pending_copies = (max(1, int(coupon.get("print_count") or 1)) if coupon else
                                1 + max(0, int(getattr(self, "extra_prints", 0) or 0)))
        self._pending_frame = Path(self.overlay_path).stem if getattr(self, "overlay_path", None) else ""
        self._pending_customer = dict(getattr(self, "_customer", {}) or {})
        self._pending_promo = dict(getattr(self, "_promo", None) or {})
        self._pending_bonus_n = int(getattr(self, "_bonus_paid_n", 0) or 0)
        self._pending_access_code = getattr(self, "_session_access_code", None)
        self._pending_pay = {"package": getattr(self, "_payment_info", None),
                             "bonus": getattr(self, "_bonus_payment_info", None),
                             "extras": getattr(self, "_extras_payment_info", None)}

        # Run folder-prep in BG thread; when done, continue to print step.
        threading.Thread(target=self._prep_folder_then_print, daemon=True).start()

    def _prep_folder_then_print(self):
        """BG step 1: Create GDrive subfolder + upload thank-you.
        Then trigger print on UI thread."""
        cfg = _load_gdrive_config()
        folder_url = None
        folder_id  = None
        uploader   = None
        reason     = None

        if cfg.get("enabled"):
            folder_cfg_id = (cfg.get("folder_id") or "").strip()     # empty: the app's own folder
            if True:
                try:
                    uploader = GDriveUploader(
                        cfg["client_secrets_path"], folder_cfg_id,
                        token_path=cfg.get("token_path", "oauth_token.json"))
                    sub = uploader.create_folder(self._session_id)
                    if sub:
                        folder_id  = sub["id"]
                        folder_url = sub["url"]
                        LOG.info(f"[GDRIVE] subfolder created: {folder_url}")
                        # Upload thank-you message (PNG preferred, else TXT).
                        thanks_path = self._find_thank_you_file()
                        if thanks_path:
                            try:
                                uploader.upload_file(
                                    thanks_path,
                                    remote_name=thanks_path.name,
                                    parent_id=folder_id)
                                LOG.info(f"[GDRIVE] thank-you uploaded: {thanks_path.name}")
                            except Exception as e:
                                LOG.warning(f"[GDRIVE] thank-you upload failed: {e}")
                        else:
                            LOG.info("[GDRIVE] no thank_you.png / thank_you.txt found")
                    else:
                        reason = (getattr(uploader, "_error", None)
                                  or getattr(uploader, "last_error", None)
                                  or "gagal membuat folder Drive")
                        LOG.warning(f"[GDRIVE] subfolder creation returned None: {reason}")
                except Exception as e:
                    reason = f"Drive error: {e}"
                    LOG.error(f"[GDRIVE] folder prep failed: {e}")
        else:
            reason = "upload Drive dimatikan di config"
            LOG.info("[GDRIVE] disabled in config")

        # QR to the website's soft file page (photos, time left, member hold) rather
        # than the bare Drive folder. The page link goes to the website right after.
        share_url = share_item = None
        if folder_id and _softfile_page_on() and getattr(self, "web_bridge", None) is not None:
            code = _softfile_code()
            share_url = f"{self._active_site()}/s/{code}"
            share_item = {"code": code, "folder_id": folder_id, "session_id": self._session_id,
                          "booth_name": str(CONFIG.get("booth_name", "") or "").strip(),
                          "outlet": str(CONFIG.get("outlet", "") or "").strip(),
                          "created_ts": int(time.time())}

        # Store results (BG thread → main thread access ok since we only
        # read after this thread signals via QTimer).
        self._pending_folder_id = folder_id
        self._pending_folder_url = folder_url
        self._pending_share_url = share_url
        self._pending_share_item = share_item
        self._pending_uploader = uploader
        self._pending_upload_reason = reason

        # Continue on UI thread.
        QTimer.singleShot(0, self._after_folder_prep)

    def _find_thank_you_file(self):
        """Look for thank_you.png first, then thank_you.txt, in BASE_DIR."""
        png = BASE_DIR / "thank_you.png"
        if png.exists():
            return png
        txt = BASE_DIR / "thank_you.txt"
        if txt.exists():
            return txt
        return None

    def _after_folder_prep(self):
        """UI step: now we have (maybe) folder_url. Stamp + print + save."""
        ts = self._pending_ts
        # The QR on the print: the soft file page, or the Drive folder without one.
        folder_url = getattr(self, "_pending_share_url", None) or self._pending_folder_url
        item = getattr(self, "_pending_share_item", None)
        if item:
            self._pending_share_item = None
            _softfile_queue_edit(lambda q: q["register"].append(item))
            self._softfile_retry = 0
            self._flush_softfile()
            LOG.info(f"[SOFTFILE] QR -> {self._pending_share_url}")
        canvas_for_print = self.temp_canvas
        password = self._session_password
        layout_snap = self._pending_layout
        print_enabled = bool(CONFIG.get("printing", {}).get("enabled", True))
        copies = max(1, int(getattr(self, "_pending_copies", 1) or 1))
        up_reason = getattr(self, "_pending_upload_reason", None) or "periksa koneksi internet"

        # Update print screen.
        if print_enabled:
            self.print_title.setText(f"Mencetak {copies} lembar…" if copies > 1 else "Mencetak foto…")
            if folder_url:
                self.print_status.setText("Foto sedang dicetak — QR siap discan setelah cetak")
            else:
                self.print_status.setText(f"Soft file tidak ter-upload ({up_reason}). Foto tetap dicetak & disimpan.")
        else:
            self.print_title.setText("Menyimpan foto…")
            self.print_status.setText("Print dimatikan — foto disimpan dengan QR + kode sesi")

        # ---- Print STAMPED in-memory copy (only when print enabled) ----
        if print_enabled:
            def _do_print(copies=copies):
                for n in range(copies):
                    try:
                        ok = print_session_image(canvas_for_print, layout=layout_snap,
                                                 password=password, qr_url=folder_url)
                        if ok:
                            LOG.info(f"[PRINT] copy {n + 1}/{copies} sent")
                        else:
                            LOG.error(f"[PRINT] copy {n + 1}/{copies} NOT printed")
                    except Exception as e:
                        LOG.error(f"[PRINT] copy {n + 1}/{copies} uncaught: {e}")
            def _print_then_refresh():
                _do_print()
                if self.dnp:
                    self.dnp.refresh_soon()
            threading.Thread(target=_print_then_refresh, daemon=True).start()

        # ---- Save PNG ----
        # When printing is ENABLED  → save CLEAN (printed copy carries the stamp).
        # When printing is DISABLED → save the STAMPED copy locally (QR + password),
        #   since there's no printout to carry it.
        try:
            png_path = SAVE_DIR / f"FINAL_{ts}.png"
            soft = getattr(self, "_soft_canvas", None) or self.temp_canvas
            if soft is not self.temp_canvas:
                LOG.info("[SAVE] soft file without stickers (stickers.soft_file off)")
            if print_enabled:
                soft.convert("RGB").save(png_path)
                LOG.info(f"[SAVE] clean PNG: {png_path}")
            else:
                stamped = stamp_password_on_image(soft, password, qr_url=folder_url)
                stamped.convert("RGB").save(png_path)
                LOG.info(f"[SAVE] stamped PNG (print disabled): {png_path}")
            self._final_png_path = png_path
            self._pending_png_path = png_path
        except Exception as e:
            LOG.error(f"[SAVE] PNG failed: {e}")
            self._pending_png_path = None

        # Every shot as its own JPG (BG); upload step waits on this job.
        self._indiv_job = self._start_individuals_job(ts)

        # Start progress bar → Done screen.
        self._print_done_target = 100
        self.print_timer.start()

    def _start_individuals_job(self, ts):
        """Save every shot of the session (kept + bonus) as its own JPG under
        captures/SESSION_<ts>/ off the UI thread. Returns a job the upload
        step waits on: {"done": Event, "files": [(name, path)]}."""
        # files: every shot saved locally (backup). upload: only the photos the
        # customer picked on the pick screen go to Google Drive.
        job = {"done": threading.Event(), "files": [], "upload": []}
        icfg = CONFIG.get("individual_photos", {}) or {}
        shots = list(getattr(self, "_pending_all_shots", []) or [])
        if not icfg.get("save", True) or not shots:
            job["done"].set()
            return job
        picked = list(getattr(self, "_pending_picked", []) or [])
        frame_n = int(getattr(self, "_pending_frame_n", len(picked)) or len(picked))
        # Customer's checkbox on the frame screen (default: config apply_filter).
        styled = bool(getattr(self, "_pending_indiv_fx", icfg.get("apply_filter", True)))
        flt = getattr(self, "_pending_filter", "none") if styled else "none"
        shot_stickers = list(getattr(self, "_pending_shot_stickers", []) or [])
        shot_costars = list(getattr(self, "_pending_shot_costars", []) or [])
        if not (styled and _sticker_soft_file()):
            shot_stickers = []
        retouch = _beauty_level() if getattr(self, "_pending_beauty", False) else 0.0
        quality = int(icfg.get("jpeg_quality", 95))
        upload_all = bool(icfg.get("upload_all", True))
        out_dir = SAVE_DIR / f"SESSION_{ts}"

        def _work():
            try:
                out_dir.mkdir(parents=True, exist_ok=True)
                for i, frame in enumerate(shots):
                    try:
                        img = beauty.beautify(frame, retouch) if retouch > 0 else frame
                        sticker = shot_stickers[i] if i < len(shot_stickers) else ""
                        img = stickers.draw(img, sticker) if sticker else img
                        costar = shot_costars[i] if i < len(shot_costars) else None
                        img = fotobareng.apply(img, *costar) if costar else img
                        img = apply_filter(img, flt)
                        name = f"foto_{i + 1:02d}"
                        if i in picked:
                            rank = picked.index(i)
                            name += (f"_dipilih-{rank + 1}" if rank < frame_n else "_favorit")
                        name += ".jpg"
                        ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
                        if not ok:
                            LOG.warning(f"[INDIV] encode failed for shot {i + 1}")
                            continue
                        path = out_dir / name
                        path.write_bytes(buf.tobytes())
                        job["files"].append((name, path))
                        if upload_all or i in picked:
                            job["upload"].append((name, path))
                    except Exception as e:
                        LOG.error(f"[INDIV] shot {i + 1} failed: {e}")
                LOG.info(f"[INDIV] saved {len(job['files'])}/{len(shots)} to {out_dir}; "
                         f"{len(job['upload'])} for Drive ({'all' if upload_all else 'picked'})")
            finally:
                job["done"].set()

        threading.Thread(target=_work, daemon=True).start()
        return job

    def _tick_print(self):
        cur = self.print_progress.value()
        if cur < self._print_done_target:
            cur = min(cur + CONFIG["print_bar_step"], self._print_done_target)
            self.print_progress.setValue(cur)
            self.print_pct.setText(f"{cur}%")
        else:
            self.print_timer.stop()
            QTimer.singleShot(300, self._goto_done)

    def _render_done_qr(self, folder_url):
        """Render the GDrive folder URL as a QR code into done_qr_label.
        If url is None (upload failed), show a placeholder + status text."""
        if not folder_url:
            self.done_qr_label.clear()
            self.done_qr_label.setText("")
            self.done_qr_label.setStyleSheet(
                "background: rgba(255,255,255,0.7); color: #FFB3CD; "
                "border: 3px dashed #FFC2D8; border-radius: 22px; font-size: 72px; font-weight: 900;")
            reason = getattr(self, "_pending_upload_reason", None) or "periksa koneksi internet"
            self.done_qr_status.setText(f"Soft file belum tersedia ({reason}). "
                                        "Foto tetap dicetak & disimpan di komputer.")
            return
        try:
            import qrcode
            qr = qrcode.QRCode(
                version=None,
                error_correction=qrcode.constants.ERROR_CORRECT_M,
                box_size=10, border=2,
            )
            qr.add_data(folder_url)
            qr.make(fit=True)
            qr_img = qr.make_image(fill_color="black", back_color="white").convert("RGB")
            qsize = self.done_qr_label.width() - 32
            qr_img = qr_img.resize((qsize, qsize), Image.NEAREST)
            # Bypass PIL.ImageQt (broken on Python 3.13) — convert via raw bytes.
            data = qr_img.tobytes("raw", "RGB")
            qimg = QImage(data, qr_img.width, qr_img.height, qr_img.width * 3, QImage.Format_RGB888)
            qpix = QPixmap.fromImage(qimg.copy())
            self.done_qr_label.setStyleSheet(f"background: white; border: 4px solid {COLORS['pink_soft']}; border-radius: 22px; padding: 16px;")
            self.done_qr_label.setPixmap(qpix)
            if "/s/" in folder_url:
                sf = _softfile_cfg()
                days = int(sf.get("days", 3) or 3)
                hold = str(sf.get("hold_label", "") or "3 bulan")
                self.done_qr_status.setText(
                    f"Scan untuk lihat & download foto + video. Disimpan {days} hari — "
                    f"daftar member biar aman {hold}.")
            else:
                self.done_qr_status.setText("Scan QR ini untuk download foto & video. "
                                            "Video mungkin masih diupload — tunggu sebentar lalu refresh.")
        except Exception as e:
            LOG.error(f"[DONE] QR render failed: {e}")
            self.done_qr_label.clear()
            self.done_qr_label.setText("QR")
            self.done_qr_status.setText(f"QR gagal dirender: {e}")

    def _goto_done(self):
        self._last_session_done = time.time()
        QTimer.singleShot(20000, self._send_heartbeat)     # paper count after this print
        # Foto thumb.
        if self.temp_canvas is not None:
            rgb = self.temp_canvas.convert("RGB")
            data = rgb.tobytes("raw", "RGB")
            qimg = QImage(data, rgb.width, rgb.height, rgb.width * 3, QImage.Format_RGB888)
            pix = QPixmap.fromImage(qimg).scaled(
                self.done_thumb.contentsRect().width(), self.done_thumb.contentsRect().height(),
                Qt.KeepAspectRatio, Qt.SmoothTransformation)
            self.done_thumb.setPixmap(pix)
        # Password.
        self.done_password_label.setText(getattr(self, "_session_password", "------"))
        # QR — only if folder URL was successfully created during prep.
        folder_url = getattr(self, "_pending_folder_url", None)
        self._render_done_qr(getattr(self, "_pending_share_url", None) or folder_url)

        self.done_status.setText("GENERATE VIDEO…")
        self.stack.setCurrentIndex(self.SCREEN_DONE)

        # Record the session count (local persistent append-only log).
        try:
            stats = _record_session(extra={
                "session_id": getattr(self, "_session_id", None),
                "layout": (self._pending_layout or {}).get("id") if self._pending_layout else None,
                "folder_url": getattr(self, "_pending_folder_url", None),
                "shots_total": len(getattr(self, "_pending_all_shots", []) or []),
                "picked": [i + 1 for i in (getattr(self, "_pending_picked", []) or [])],
                "copies": getattr(self, "_pending_copies", 1),
                "coupon": (getattr(self, "_pending_coupon", None) or {}).get("code"),
                "frame": (f"{Path(self.overlay_path).parent.name}/{Path(self.overlay_path).stem}"
                          if getattr(self, "overlay_path", None) else ""),
                "payment": getattr(self, "_payment_info", None),
                "payment_bonus": getattr(self, "_bonus_payment_info", None),
                "payment_extras": getattr(self, "_extras_payment_info", None),
            })
            self._payment_info = None
            self._bonus_payment_info = None
            self._extras_payment_info = None
            self._last_stats = stats
        except Exception as e:
            LOG.error(f"[STATS] record failed: {e}")
            stats = None
        if not getattr(self, "_pending_coupon", None):
            try:
                queue_session_upload(self._session_db_record("done"))
            except Exception as e:
                LOG.error(f"[DB] session record failed: {e}")
        else:
            self._report_coupon_done(self._pending_coupon)
            if int(self._pending_coupon.get("site") or 0) != 0:
                self._err_count_add(int(getattr(self, "_pending_copies", 1) or 1),
                                    f"code {self._pending_coupon.get('code')} from the backup site")
        self._customer = {}
        self._coupon = None

        # Upload the stats file to the GDrive ROOT folder (overwrite each time)
        # so the owner can check session count remotely from a phone.
        uploader = getattr(self, "_pending_uploader", None)
        if uploader is not None and STATS_FILE.exists():
            def _upload_stats():
                try:
                    if uploader.upload_file(
                            STATS_FILE,
                            remote_name="_SESSION_STATS.json",
                            parent_id=None):  # None = the sessions folder
                        LOG.info("[STATS] uploaded to GDrive root")
                except Exception as e:
                    LOG.warning(f"[STATS] upload failed: {e}")
            threading.Thread(target=_upload_stats, daemon=True).start()

        # ---- Kick off background: BTS + LIVE → upload ----
        ts = self._pending_ts
        png_path = self._pending_png_path
        layout_snap = self._pending_layout
        has_bts = bool(self.bts_buffer)
        has_moving = any(c is not None and len(c) > 0 for c in self.moving_clips)
        bts_mp4 = SAVE_DIR / f"BTS_{ts}.mp4"
        mov_mp4 = SAVE_DIR / f"LIVE_{ts}.mp4"
        slot_to_pose = self._slot_to_pose_mapping()
        slot_count = len(slot_to_pose) if slot_to_pose else self.shots_per_session
        slot_rects = None
        if self.overlay_path:
            try:
                ov = Image.open(self.overlay_path).convert("RGBA")
                slot_rects = self._detect_slot_rects(ov, target_count=slot_count, path=self.overlay_path)
            except Exception:
                slot_rects = None

        if has_bts or has_moving:
            self._bg_saver = BackgroundSaverThread(
                self, bts_mp4, mov_mp4,
                self.bts_buffer, self.moving_clips, self.captured_frames,
                self.video_fps, self.bts_speed, self.bts_max_duration_s,
                self.moving_speed, self.overlay_path, slot_rects,
                slot_to_pose=slot_to_pose,
                fit_mode=getattr(self, "fit_mode", "cover"),
                moving_clip_s=self.moving_clip_s,
                sticker_id=(getattr(self, "_pending_sticker", "")
                            if _stickers_on("video") else ""),
            )
            self._bg_saver.finished_save.connect(
                partial(self._on_videos_done, png_path=png_path,
                        bts_mp4=bts_mp4 if has_bts else None,
                        mov_mp4=mov_mp4 if has_moving else None))
            self._bg_saver.start()
        else:
            # No videos to encode — go straight to upload.
            self._on_videos_done([], [], png_path=png_path, bts_mp4=None, mov_mp4=None)

    def _on_videos_done(self, paths, errors, png_path=None, bts_mp4=None, mov_mp4=None):
        _log_memory("session done")
        if errors:
            LOG.warning(f"[SAVE] video errors: {errors}")
        self.done_status.setText("UPLOADING TO DRIVE…")
        files_to_upload = []
        if png_path is not None and Path(png_path).exists():
            files_to_upload.append(("foto.png", Path(png_path)))
        if bts_mp4 is not None and Path(bts_mp4).exists():
            files_to_upload.append(("behind-the-scene.mp4", Path(bts_mp4)))
        if mov_mp4 is not None and Path(mov_mp4).exists():
            files_to_upload.append(("moving-picture.mp4", Path(mov_mp4)))
        indiv_job = getattr(self, "_indiv_job", None)
        upload_indiv = bool((CONFIG.get("individual_photos", {}) or {}).get("upload", True))
        if not files_to_upload and not (indiv_job and upload_indiv):
            self.done_status.setText("DONE")
            return

        # Reuse the subfolder + uploader created during the prep step.
        # If prep failed (no creds / no internet), skip upload entirely; the
        # files are still saved locally under captures/.
        folder_id = getattr(self, "_pending_folder_id", None)
        uploader  = getattr(self, "_pending_uploader", None)
        if not folder_id or uploader is None:
            reason = getattr(self, "_pending_upload_reason", None) or "periksa koneksi internet"
            LOG.warning(f"[GDRIVE] no folder/uploader from prep \u2014 skipping upload ({reason})")
            self.done_status.setText(f"SOFT FILE TIDAK TER-UPLOAD \u2014 {reason}")
            return
        folder_url = self._pending_folder_url

        def _upload_session():
            queue = [(n, p, folder_id) for n, p in files_to_upload]
            if indiv_job is not None and upload_indiv:
                self._ui(lambda: self.done_status.setText(
                    "MENYIAPKAN FOTO INDIVIDU\u2026"))
                indiv_job["done"].wait(timeout=180)
                if indiv_job["upload"]:
                    sub = uploader.create_folder("foto-individu", parent_id=folder_id)
                    target = sub["id"] if sub else folder_id
                    queue += [(n, p, target) for n, p in indiv_job["upload"]]
            total = len(queue)
            failed = 0
            for i, (remote_name, local, parent) in enumerate(queue, 1):
                self._ui(lambda i=i, t=total, n=remote_name:
                    self.done_status.setText(f"UPLOADING {n}  ({i}/{t})"))
                if uploader.upload_file(local, remote_name=remote_name, parent_id=parent) is None:
                    failed += 1
            if failed:
                self._ui(lambda f=failed, t=total: self.done_status.setText(
                    f"{f}/{t} FILE GAGAL UPLOAD"))
            else:
                self._ui(lambda: self.done_status.setText("ALL FILES UPLOADED"))
            (LOG.warning if failed else LOG.info)(
                f"[GDRIVE] session done: {folder_url} ({total - failed}/{total} ok)")

        threading.Thread(target=_upload_session, daemon=True).start()

    def _reset_to_home(self):
        self._coupon_choose = False
        self._admin_level = None            # admin rights end with the settings / editor screen
        if hasattr(self, "_phase_timer"):
            self._stop_phase()
            self._photo_time_up = False
        self._tips_seen = set()                 # next customer sees the tips again
        self._close_guide()
        self._remote_close()
        self._customer = {}
        self._promo = None
        self._coupon = None
        if hasattr(self, "_ready_tick"):
            self._ready_tick.stop()
            self._ready_job = None
            self._ready_mode = False
            self.ready_panel.hide()
        self._session_id = None
        self.is_reviewing = False
        self.is_reviewing_final = False
        self.session_started = False
        self.temp_canvas = None
        self.captured_frames = []
        self._release_camera()
        self.bts_buffer = []
        self.rolling_buffer = []
        self.moving_clips = [None] * self.shots_per_session
        self._pending_moving_clip = None
        self.all_shots = []
        self._bonus_paid_n = 0
        self._bonus_warned = False
        self.all_clips = []
        self.picked_indices = []
        self.pick_pool = []
        self.pick_keep = 0
        self.retake_shots = []
        self.shot_labels = []
        self.kept_shot_idx = []
        self.extra_prints = 0
        if self.print_timer.isActive():
            self.print_timer.stop()
        if self._rec_blink_timer.isActive():
            self._rec_blink_timer.stop()
        self.preview_label.setStyleSheet(self._preview_style_live)
        self.preview_label.setPixmap(QPixmap())
        self._reset_slots()
        self.stack.setCurrentIndex(self.SCREEN_HOME)
        self._free_last_session()

    def _free_last_session(self):
        """Let go of the last session's photos once the booth is back home. They used to stay
        until the next session saved, so a session ran with two sessions' photos in memory
        (full size: ~70 MB each from a DSLR). Rebound, not cleared in place: the saver and
        individual-photo jobs still running keep their own copies and finish normally."""
        self._pending_all_shots = []
        self._pending_picked = []
        self._pending_shot_stickers = []
        self._pending_shot_costars = []
        self._shot_sticker = {}
        self._shot_costar = {}
        self._bty_cache = {}
        self._face_cache = {}
        self._stk_cache = {}
        self.thumbnail_cache = {}
        self._fp_thumb_cache = {}
        self._pick_pix = []
        self._fp_base_pix = None
        gc.collect()
        _log_memory("home")

    def closeEvent(self, event):
        self._shutdown()
        event.accept()
        QTimer.singleShot(0, QApplication.instance().quit)

    def _shutdown(self):
        """Stop everything that keeps running in the background, so closing the
        window really ends the app (timers, printer monitor, hidden browser,
        camera, video encoding)."""
        if getattr(self, "_shut_down", False):
            return
        self._shut_down = True
        LOG.info("[EXIT] shutting down")
        self._remote_close()
        for t in self.findChildren(QTimer):
            t.stop()
        if getattr(self, "dnp", None) is not None:
            try:
                self.dnp.stop()
            except Exception as e:
                LOG.warning(f"[EXIT] printer monitor stop: {e}")
        if getattr(self, "web_bridge", None) is not None:
            self.web_bridge.shutdown()
            self.web_bridge = None
        try:
            self._release_camera()
            self._wait_old_cameras()
        except Exception as e:
            LOG.warning(f"[EXIT] camera release failed: {e}")
        saver = getattr(self, "_bg_saver", None)
        if saver is not None and saver.isRunning():
            LOG.info("[EXIT] waiting for video encoding (max 10 s)")
            if not saver.wait(10000):
                LOG.warning("[EXIT] video encoding still running, stopped with the app")
        for w in QApplication.topLevelWidgets():   # stray windows keep Qt alive
            if w is not self:
                w.close()

    def _ask_exit(self):
        """Admin password (gear on the home screen, corner taps or Esc), then the
        admin menu: settings or quit."""
        if self._exit_overlay is not None:
            return
        acfg = CONFIG.get("admin", {}) or {}
        pw = str(acfg.get("exit_password", "") or "")
        spw = str(acfg.get("super_password", "") or "")
        if not pw and not spw:
            self._admin_level = "super"
            self._admin_menu()
            return
        host = self.centralWidget()
        dim = QWidget(host)
        dim.setAttribute(Qt.WA_StyledBackground, True)
        dim.setStyleSheet("background: rgba(26, 25, 24, 170);")
        dim.setGeometry(0, 0, host.width(), host.height())
        box = QWidget(dim)
        box.setAttribute(Qt.WA_StyledBackground, True)
        box.setStyleSheet(f"background: white; border: 4px solid {COLORS['pink']}; border-radius: 32px;")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(40, 30, 40, 30)
        lay.setSpacing(16)
        title = QLabel("Menu Admin")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(f"color: {COLORS['ink']}; font-size: 36px; font-weight: 800; "
                            f"font-family: '{FONT_DISPLAY}'; border: none;")
        lay.addWidget(title)
        ed = None
        kb = None
        if pw or spw:
            ed = QLineEdit()
            ed.setEchoMode(QLineEdit.Password)
            ed.setPlaceholderText("Password admin")
            ed.setFixedHeight(60)
            ed.setAlignment(Qt.AlignCenter)
            ed.setStyleSheet(f"QLineEdit {{ border: 3px solid {COLORS['pink_soft']}; border-radius: 16px; "
                             f"font-size: 28px; font-weight: 700; color: {COLORS['ink']}; }}")
            lay.addWidget(ed)
            kb = OnScreenKeyboard()
            kb.target = ed
            lay.addWidget(kb, 0, Qt.AlignHCenter)
        err = QLabel(" ")
        err.setAlignment(Qt.AlignCenter)
        err.setStyleSheet(f"color: {COLORS['danger']}; font-size: 20px; font-weight: 800; border: none;")
        lay.addWidget(err)
        row = QHBoxLayout()
        row.setSpacing(24)
        row.addStretch(1)
        btn_cancel = QPushButton("Batal")
        btn_exit = QPushButton("Masuk")
        for b, primary in ((btn_cancel, False), (btn_exit, True)):
            b.setFixedSize(220, 66)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setStyleSheet(
                f"QPushButton {{ background: {COLORS['pink'] if primary else 'white'}; "
                f"color: {'white' if primary else COLORS['ink']}; border: 2px solid {COLORS['pink']}; "
                f"border-radius: 33px; font-size: 22px; font-weight: 900; }}")
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        bw = min(1100, host.width() - 60)
        box.setFixedWidth(bw)
        bh = lay.totalHeightForWidth(bw)
        if bh <= 0:
            bh = lay.sizeHint().height()
        box.setFixedHeight(min(host.height() - 40, bh))
        box.move((host.width() - bw) // 2, max(20, (host.height() - box.height()) // 2))

        def close_overlay():
            self._exit_overlay = None
            dim.deleteLater()

        def try_exit():
            typed = ed.text() if ed is not None else ""
            if spw and typed == spw:
                level = "super"
            elif not pw or typed == pw:
                level = "staff" if spw else "super"      # no superadmin password: as before
            else:
                err.setText("Password salah")
                ed.clear()
                LOG.warning("[ADMIN] wrong admin password")
                return
            self._admin_level = level
            LOG.info(f"[ADMIN] menu opened ({'superadmin' if level == 'super' else 'karyawan'})")
            close_overlay()
            self._admin_menu()

        btn_cancel.clicked.connect(close_overlay)
        btn_exit.clicked.connect(try_exit)
        if ed is not None:
            ed.returnPressed.connect(try_exit)
        self._exit_overlay = dim
        dim.show()
        dim.raise_()
        if ed is not None:
            ed.setFocus()
        # Nobody there? Close the prompt by itself.
        QTimer.singleShot(30000, lambda: self._exit_overlay is dim and close_overlay())

    # =============== SETTINGS (admin menu) ===============
    def _build_settings_screen(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        root = QVBoxLayout(screen)
        root.setContentsMargins(60, 24, 60, 16)
        root.setSpacing(10)
        head = QHBoxLayout()
        title = QLabel("Setting")
        title.setStyleSheet(f"color: {COLORS['ink']}; font-size: 44px; font-weight: 800; "
                            f"font-family: '{FONT_DISPLAY}'; background: transparent;")
        head.addWidget(title)
        head.addSpacing(18)
        ver = QLabel(f"versi {APP_VERSION}")
        ver.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 18px; font-weight: 700; "
                          f"font-family: '{FONT_MONO}'; background: transparent;")
        head.addWidget(ver, 0, Qt.AlignBottom)
        head.addStretch(1)
        self.st_status = QLabel("")
        self.st_status.setStyleSheet(f"color: {COLORS['danger']}; font-size: 20px; font-weight: 800; "
                                     f"background: transparent;")
        head.addWidget(self.st_status)
        head.addSpacing(20)
        btn_cancel = QPushButton("Batal")
        btn_save = QPushButton("Simpan")
        for b, primary in ((btn_cancel, False), (btn_save, True)):
            b.setFixedSize(200, 64)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setStyleSheet(
                f"QPushButton {{ background: {COLORS['pink'] if primary else 'white'}; "
                f"color: {'white' if primary else COLORS['ink']}; border: 2px solid {COLORS['pink']}; "
                f"border-radius: 32px; font-size: 22px; font-weight: 900; }}")
            head.addWidget(b)
        btn_cancel.clicked.connect(self._reset_to_home)
        btn_save.clicked.connect(self._save_settings)
        root.addLayout(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setStyleSheet(
            "QScrollArea { border: none; background: transparent; }"
            "QScrollArea > QWidget > QWidget { background: transparent; }"
            "QScrollBar:vertical { width: 14px; background: #FFE1EC; border-radius: 7px; }"
            "QScrollBar::handle:vertical { background: #FF9CC0; border-radius: 7px; min-height: 40px; }"
            "QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }")
        host = QWidget()
        form = QVBoxLayout(host)
        form.setContentsMargins(0, 0, 12, 0)
        form.setSpacing(14)
        field_css = f"""
            QLineEdit {{ background: white; color: {COLORS['ink']}; border: 2px solid {COLORS['pink_soft']};
                         border-radius: 12px; padding: 0 14px; font-size: 22px; font-weight: 600; }}
            QLineEdit:focus {{ border: 3px solid {COLORS['pink']}; }}"""
        choice_css = f"""
            QPushButton {{ background: white; color: {COLORS['ink']}; border: 2px solid {COLORS['pink_soft']};
                           border-radius: 26px; font-size: 20px; font-weight: 800; padding: 0 22px; }}
            QPushButton:checked {{ background: {COLORS['pink']}; color: white; border-color: {COLORS['pink']}; }}"""
        self._st_widgets = {}
        self._st_line_edits = set()
        self._st_cards = {}             # section -> card (hidden for staff when sensitive)
        self._st_section = {}           # config key -> section
        for section, fields in SETTINGS_SPEC:
            card = QWidget()
            self._st_cards[section] = card
            for key, *_ in fields:
                self._st_section[key] = section
            card.setAttribute(Qt.WA_StyledBackground, True)
            card.setStyleSheet("background: rgba(255,255,255,0.85); border-radius: 22px;")
            grid = QGridLayout(card)
            grid.setContentsMargins(28, 18, 28, 18)
            grid.setHorizontalSpacing(24)
            grid.setVerticalSpacing(10)
            head_lbl = QLabel(section.upper())
            head_lbl.setStyleSheet(f"color: {COLORS['pink_dk']}; font-size: 16px; font-weight: 800; "
                                   f"letter-spacing: 4px; background: transparent;")
            grid.addWidget(head_lbl, 0, 0, 1, 2)
            for row, (key, label, kind, choices) in enumerate(fields, start=1):
                lab = QLabel(label)
                lab.setWordWrap(True)
                lab.setStyleSheet(f"color: {COLORS['ink']}; font-size: 20px; font-weight: 700; "
                                  f"background: transparent;")
                lab.setFixedWidth(420)
                grid.addWidget(lab, row, 0)
                if kind in ("text", "int"):
                    w = QLineEdit()
                    w.setFixedHeight(54)
                    w.setStyleSheet(field_css)
                    if kind == "int":
                        w.setValidator(QRegExpValidator(QRegExp(r"[0-9]{0,9}")))
                        w.setMaximumWidth(260)
                    w.installEventFilter(self)
                    self._st_line_edits.add(w)
                    grid.addWidget(w, row, 1)
                    self._st_widgets[key] = (kind, w)
                elif kind == "choice":
                    box = QWidget()
                    box.setStyleSheet("background: transparent;")
                    hl = QHBoxLayout(box)
                    hl.setContentsMargins(0, 0, 0, 0)
                    hl.setSpacing(10)
                    btns = []
                    for value, text in choices:
                        b = QPushButton(text)
                        b.setCheckable(True)
                        b.setAutoExclusive(True)
                        b.setFixedHeight(52)
                        b.setFocusPolicy(Qt.NoFocus)
                        b.setCursor(Qt.PointingHandCursor)
                        b.setStyleSheet(choice_css)
                        hl.addWidget(b)
                        btns.append((value, b))
                    hl.addStretch(1)
                    grid.addWidget(box, row, 1)
                    self._st_widgets[key] = (kind, btns)
                elif kind == "background":
                    wrap = QWidget()
                    wrap.setProperty("bg_key", key)
                    wrap.setStyleSheet("background: transparent;")
                    vl = QVBoxLayout(wrap)
                    vl.setContentsMargins(0, 0, 0, 0)
                    vl.setSpacing(6)
                    strip = QScrollArea()
                    strip.setWidgetResizable(True)
                    strip.setFixedHeight(170)
                    strip.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                    strip.setStyleSheet("QScrollArea { border: none; background: transparent; }"
                                        "QScrollArea > QWidget > QWidget { background: transparent; }")
                    strip_host = QWidget()
                    bg_row = QHBoxLayout(strip_host)
                    bg_row.setContentsMargins(0, 0, 0, 0)
                    bg_row.setSpacing(12)
                    strip.setWidget(strip_host)
                    enable_touch_scroll(strip)
                    vl.addWidget(strip)
                    if key.endswith(".home"):
                        hint = QLabel(f"Taruh gambar .jpg / .png di folder: {BACKGROUND_DIR}")
                        hint.setWordWrap(True)
                        hint.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 15px; font-weight: 600; "
                                           f"background: transparent;")
                        vl.addWidget(hint)
                    grid.addWidget(wrap, row, 1)
                    self._st_widgets[key] = (kind, {"row": bg_row, "buttons": []})
            form.addWidget(card)
        form.addStretch(1)
        scroll.setWidget(host)
        enable_touch_scroll(scroll)
        root.addWidget(scroll, 1)
        self.st_keyboard = OnScreenKeyboard()
        root.addWidget(self.st_keyboard, 0, Qt.AlignHCenter)
        self.stack.addWidget(screen)
        self.SCREEN_SETTINGS = self.stack.indexOf(screen)

    def _fill_background_choices(self, slot, current):
        """Thumbnails of the pictures in backgrounds/, plus the pastel default."""
        row = slot["row"]
        while row.count():
            item = row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        try:
            BACKGROUND_DIR.mkdir(parents=True, exist_ok=True)
        except Exception as e:
            LOG.warning(f"[SETTINGS] cannot create {BACKGROUND_DIR}: {e}")
        files = sorted(p for p in BACKGROUND_DIR.glob("*")
                       if p.suffix.lower() in (".jpg", ".jpeg", ".png", ".bmp", ".webp"))
        slot["buttons"] = []
        options = [("", "Default")] + [(f"{BACKGROUND_DIR.name}/{p.name}", p.name) for p in files]
        cur = (current or "").replace("\\", "/")
        for value, name in options:
            b = QToolButton()
            b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setFixedSize(200, 160)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setToolTip(name)
            if value:
                pm = QPixmap(str(BASE_DIR / value))
                if not pm.isNull():
                    b.setIcon(QIcon(pm.scaled(180, 110, Qt.KeepAspectRatioByExpanding,
                                              Qt.SmoothTransformation)))
                    b.setIconSize(QSize(180, 110))
            b.setText(name if len(name) <= 22 else name[:20] + "\u2026")
            b.setStyleSheet(f"""
                QToolButton {{ background: white; color: {COLORS['ink']}; border: 3px solid {COLORS['pink_soft']};
                               border-radius: 16px; font-size: 14px; font-weight: 700; padding: 6px; }}
                QToolButton:checked {{ border: 5px solid {COLORS['pink']}; }}""")
            b.setChecked(value == cur)
            row.addWidget(b)
            slot["buttons"].append((value, b))
        if not any(b.isChecked() for _, b in slot["buttons"]):
            slot["buttons"][0][1].setChecked(True)
        row.addStretch(1)

    def _is_super(self):
        """Superadmin rights: the superadmin password was typed, or none is set."""
        if not str((CONFIG.get("admin", {}) or {}).get("super_password", "") or ""):
            return True
        return getattr(self, "_admin_level", None) == "super"

    def _setting_allowed(self, key):
        return self._is_super() or self._st_section.get(key) not in SUPER_SECTIONS

    def _open_settings(self):
        if not hasattr(self, "SCREEN_SETTINGS"):
            self._build_settings_screen()
        sup = self._is_super()
        for section, card in self._st_cards.items():
            card.setVisible(sup or section not in SUPER_SECTIONS)
        for key, (kind, w) in self._st_widgets.items():
            val = cfg_get(key, "")
            if kind in ("text", "int"):
                w.setText("" if val is None else str(val))
            elif kind == "choice":
                for value, b in w:
                    b.setChecked(value == val or str(value) == str(val))
            elif kind == "background":
                self._fill_background_choices(w, val)
        self.st_status.setText("")
        first = next((w for key, (kind, w) in self._st_widgets.items()
                      if kind in ("text", "int") and self._setting_allowed(key)), None)
        self.st_keyboard.target = first
        LOG.info("[ADMIN] settings opened")
        self.stack.setCurrentIndex(self.SCREEN_SETTINGS)

    def _save_settings(self):
        labels = {key: label for _, fields in SETTINGS_SPEC for key, label, _, _ in fields}
        values = {}
        for key, (kind, w) in self._st_widgets.items():
            if not self._setting_allowed(key):
                continue                        # hidden from staff: keep what is saved
            if kind == "text":
                values[key] = w.text().strip()
            elif kind == "int":
                txt = w.text().strip()
                if not txt:
                    self.st_status.setText(f"{labels[key]} belum diisi")
                    w.setFocus()
                    return
                values[key] = int(txt)
            elif kind == "choice":
                picked = [value for value, b in w if b.isChecked()]
                if picked:
                    values[key] = picked[0]
            elif kind == "background":
                picked = [value for value, b in w["buttons"] if b.isChecked()]
                values[key] = picked[0] if picked else ""
                values["ui.background_image"] = ""      # per-step pictures replace the old single one
        try:
            save_config_values(values)
        except Exception as e:
            LOG.error(f"[SETTINGS] save failed: {e}")
            self.st_status.setText(f"Gagal simpan: {e}")
            return
        # Most settings are read when used; refresh the ones kept on screen / in memory.
        self._refresh_home_texts()
        self.max_retakes_per_shot = int(cfg_get("max_retakes_per_shot", 2) or 0)
        self.qris = make_qris_client()
        self._sync_sticker_buttons()
        self._reset_to_home()
        self._apply_screen_background()
        self._show_popup(self.stack.widget(self.SCREEN_HOME), "Tersimpan",
                         "Setting baru langsung dipakai mulai sesi berikutnya.")

    def _screen_step(self, index):
        groups = (("payment", ("SCREEN_PAYMENT", "SCREEN_CODE", "SCREEN_COUPON")),
                  ("capture", ("SCREEN_CAPTURE",)),
                  ("edit", ("SCREEN_PICK", "SCREEN_FRAMES")),
                  ("print", ("SCREEN_PRINT", "SCREEN_DONE")))
        for step, names in groups:
            if index in [getattr(self, n, -1) for n in names]:
                return step
        return "home"                       # home, layout picker, contact form, settings

    def _apply_screen_background(self, index=None):
        if index is None:
            index = self.stack.currentIndex()
        self._bg.set_image(screen_background(self._screen_step(index)))

    def _admin_menu(self):
        """Choice after the admin password: open settings or quit the app."""
        host = self.centralWidget()
        dim = QWidget(host)
        dim.setAttribute(Qt.WA_StyledBackground, True)
        dim.setStyleSheet("background: rgba(26, 25, 24, 170);")
        dim.setGeometry(0, 0, host.width(), host.height())
        box = QWidget(dim)
        box.setAttribute(Qt.WA_StyledBackground, True)
        box.setStyleSheet(f"background: white; border: 4px solid {COLORS['pink']}; border-radius: 32px;")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(48, 36, 48, 36)
        lay.setSpacing(18)
        title = QLabel("Menu Admin")
        title.setAlignment(Qt.AlignCenter)
        title.setStyleSheet(f"color: {COLORS['ink']}; font-size: 36px; font-weight: 800; "
                            f"font-family: '{FONT_DISPLAY}'; border: none;")
        lay.addWidget(title)
        ver = QLabel(f"Versi aplikasi {APP_VERSION}")
        ver.setAlignment(Qt.AlignCenter)
        ver.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 18px; font-weight: 700; "
                          f"font-family: '{FONT_MONO}'; border: none;")
        lay.addWidget(ver)
        at_home = self.stack.currentIndex() == self.SCREEN_HOME

        def close_overlay():
            if self._exit_overlay is dim:
                self._exit_overlay = None
            dim.deleteLater()

        def open_settings():
            close_overlay()
            self._open_settings()

        def quit_app():
            LOG.info("[ADMIN] exit by operator")
            close_overlay()
            self.close()

        def gdrive_login():
            close_overlay()
            self._gdrive_login()

        def sync_now():
            close_overlay()
            self._drive_sync(manual=True)

        def products():
            close_overlay()
            self._open_products()

        def app_update():
            close_overlay()
            self._app_update()

        info = getattr(self, "_update_info", None)
        upd_text = (f"Update Aplikasi ({info.get('version')} tersedia)" if info else "Update Aplikasi")
        sup = self._is_super()
        who = QLabel("Superadmin" if sup else "Karyawan")
        who.setAlignment(Qt.AlignCenter)
        who.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 18px; font-weight: 700; border: none;")
        lay.addWidget(who)
        buttons = [("\u2699  Buka Setting", open_settings, True, at_home)]
        if sup:
            buttons.append(("Atur Produk", products, False, at_home))
        buttons += [("Update Frame && Produk", sync_now, False, at_home),
                    (upd_text, app_update, bool(info), at_home)]
        if sup:
            buttons.append(("Login Google Drive", gdrive_login, False, at_home))
        for text, fn, primary, enabled in tuple(buttons) + (
                ("Keluar Aplikasi", quit_app, False, True),
                ("Batal", close_overlay, False, True)):
            b = QPushButton(text)
            b.setFixedSize(480, 64)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setEnabled(enabled)
            b.setStyleSheet(
                f"QPushButton {{ background: {COLORS['pink'] if primary else 'white'}; "
                f"color: {'white' if primary else COLORS['ink']}; border: 2px solid {COLORS['pink']}; "
                f"border-radius: 36px; font-size: 24px; font-weight: 900; }}"
                f"QPushButton:disabled {{ background: {COLORS['pink_soft']}; color: white; }}")
            b.clicked.connect(fn)
            lay.addWidget(b, 0, Qt.AlignHCenter)
        if not at_home:
            note = QLabel("Setting hanya bisa dibuka dari halaman awal")
            note.setAlignment(Qt.AlignCenter)
            note.setStyleSheet(f"color: {COLORS['ink_soft']}; font-size: 18px; font-weight: 600; border: none;")
            lay.addWidget(note)
        bw = min(640, host.width() - 60)
        box.setFixedWidth(bw)
        bh = lay.totalHeightForWidth(bw)
        if bh <= 0:
            bh = lay.sizeHint().height()
        box.setFixedHeight(min(host.height() - 40, bh))
        box.move((host.width() - bw) // 2, max(20, (host.height() - box.height()) // 2))
        self._exit_overlay = dim
        dim.show()
        dim.raise_()
        QTimer.singleShot(30000, lambda: self._exit_overlay is dim and close_overlay())

    # ================= REMOTE: FRAMES, PRODUCTS, APP UPDATES =================
    def _start_drive_sync(self):
        """Check frames / products / updates now and then, only while the home screen is idle."""
        self._update_info = None
        self._drive_sync_busy = False
        self._drive_sync_timer = QTimer(self)
        self._drive_sync_timer.timeout.connect(lambda: self._drive_sync(manual=False))
        try:
            mins = int(cfg_get("remote.sync_minutes", 30) or 0)
        except (TypeError, ValueError):
            mins = 30
        if mins > 0:
            self._drive_sync_timer.start(mins * 60 * 1000)
            QTimer.singleShot(20000, lambda: self._drive_sync(manual=False))

    def _drive_uploader(self):
        """Drive access with the saved login, or None (never opens a sign-in)."""
        cfg = _load_gdrive_config()
        tok = Path(cfg.get("token_path", "oauth_token.json"))
        tok = tok if tok.is_absolute() else BASE_DIR / tok
        if not tok.exists():
            return None
        return GDriveUploader(cfg.get("client_secrets_path", "client_secret.json"),
                              cfg.get("folder_id", ""), cfg.get("token_path", "oauth_token.json"))

    def _drive_sync(self, manual=False):
        home = self.stack.widget(self.SCREEN_HOME)
        if self._drive_sync_busy:
            if manual:
                self._show_popup(home, "Update frame & produk", "Masih berjalan, tunggu sebentar.")
            return
        if not manual and self.stack.currentIndex() != self.SCREEN_HOME:
            return
        self._drive_sync_busy = True
        if manual:
            self._show_popup(home, "Update frame & produk", "Mengecek Google Drive…")

        def work():
            lines = []
            synced_folders = []
            fid = str(cfg_get("remote.frames_folder_id", "") or "").strip()
            key = str(cfg_get("remote.drive_api_key", "") or "").strip()
            if fid and key:
                try:
                    r = remote_sync.sync_frames(fid, key, BASE_DIR / "frames")
                    line = (f"Frame: {r['added']} baru, {r['updated']} diperbarui, {r['removed']} dihapus "
                            f"({len(r['folders'])} folder)")
                    if r["errors"]:
                        line += f", {len(r['errors'])} gagal"
                    lines.append(line)
                    lines.append(f"  \u2022 Lokasi: {(BASE_DIR / 'frames').resolve()}")
                    changed = r.get("changed") or []
                    if changed:
                        lines.append("  \u2022 Masuk: " + ", ".join(changed[:6])
                                     + (f" (+{len(changed) - 6} lagi)" if len(changed) > 6 else ""))
                    counts = r.get("counts") or {}
                    if counts:
                        on_drive = sum(c[0] for c in counts.values())
                        here = sum(c[1] for c in counts.values())
                        lines.append(f"  \u2022 Jumlah: Drive {on_drive} frame, mesin {here} frame"
                                     + ("" if on_drive == here else " (beda!)"))
                        lines.append("  \u2022 Per folder: " + ", ".join(
                            f"{folder} {m}" + ("" if d == m else f" (Drive {d}!)")
                            for folder, (d, m) in sorted(counts.items(), key=lambda kv: kv[0].lower())))
                    for dup in (r.get("duplicates") or [])[:3]:
                        lines.append(f"  \u2022 {dup}")
                    for item in (r.get("skipped") or [])[:3]:
                        lines.append(f"  \u2022 {item}")
                    if len(r.get("skipped") or []) > 3:
                        lines.append(f"  \u2022 \u2026 {len(r['skipped']) - 3} file lain dilewati (lihat log)")
                    synced_folders = list(r.get("folders") or [])
                    if r.get("stopped"):
                        lines.append(f"  \u2022 Berhenti: {r['stopped']}")
                    elif not r["folders"]:
                        # Google answers an empty list (no error) for a folder that isn't public.
                        if r.get("loose_png"):
                            hint = (f"{r['loose_png']} file ada langsung di folder utama: pindahkan ke "
                                    f"sub-folder per paket (mis. 101/nama.png)")
                        elif r.get("listed"):
                            hint = "folder ini tidak punya sub-folder frame (mis. 101/nama.png)"
                        else:
                            hint = ("folder kosong menurut Google: cek ID folder di Setting, dan folder "
                                    "harus dibagikan 'Siapa saja yang memiliki link'")
                        lines.append(f"  \u2022 Tidak ada folder frame: {hint}")
                        LOG.warning(f"[FRAMES] no frame folders in {fid}: {hint}")
                    for err in r["errors"][:3]:
                        lines.append(f"  \u2022 {err}")
                    if len(r["errors"]) > 3:
                        lines.append(f"  \u2022 \u2026 dan {len(r['errors']) - 3} lagi (lihat log)")
                except Exception as e:
                    lines.append(f"Frame gagal: {e}")
            else:
                lines.append("Frame: ID folder / API key belum diisi (Setting)")
            up = self._drive_uploader()
            if up is None:
                lines.append("Produk & update: Google Drive belum login")
            else:
                try:
                    data = up.read_json(PRODUCTS_CENTRAL_NAME)
                    rows = (data or {}).get("products") if isinstance(data, dict) else data
                    if rows:
                        store_central_products(rows)
                        lines.append(f"Produk: {len(rows)} dari daftar pusat")
                    else:
                        lines.append("Produk: belum ada daftar pusat, pakai daftar mesin ini")
                except Exception as e:
                    lines.append(f"Produk gagal: {e}")
                try:
                    info = up.read_json(UPDATE_INFO_NAME)
                    if info and remote_sync.is_newer(info.get("version"), APP_VERSION):
                        self._update_info = info
                        lines.append(f"Update: versi {info.get('version')} tersedia "
                                     f"(Menu Admin > Update Aplikasi)")
                    else:
                        lines.append(f"Aplikasi: sudah versi terbaru ({APP_VERSION})")
                except Exception as e:
                    lines.append(f"Cek update gagal: {e}")
            try:
                lines += frame_product_check(load_products(), synced_folders)
            except Exception as e:
                LOG.warning(f"[FRAMES] cek paket gagal: {e}")

            def done():
                self._drive_sync_busy = False
                LOG.info("[REMOTE] " + " | ".join(lines))
                self._apply_products(load_products())
                if manual:
                    self._show_popup(home, "Update frame & produk", "\n".join(lines))
            self._ui(done)
        threading.Thread(target=work, daemon=True).start()

    def _confirm(self, title, body, yes_text, on_yes):
        """Two-button question over the current screen."""
        host = self.centralWidget()
        dim = QWidget(host)
        dim.setAttribute(Qt.WA_StyledBackground, True)
        dim.setStyleSheet("background: rgba(26, 25, 24, 170);")
        dim.setGeometry(0, 0, host.width(), host.height())
        box = QWidget(dim)
        box.setAttribute(Qt.WA_StyledBackground, True)
        box.setStyleSheet(f"background: white; border: 4px solid {COLORS['pink']}; border-radius: 32px;")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(48, 36, 48, 36)
        lay.setSpacing(18)
        for text, css in ((title, f"color: {COLORS['pink_dk']}; font-size: 36px; font-weight: 800; "
                                  f"font-family: '{FONT_DISPLAY}'; border: none;"),
                          (body, f"color: {COLORS['ink']}; font-size: 22px; font-weight: 600; border: none;")):
            lab = QLabel(text)
            lab.setAlignment(Qt.AlignCenter)
            lab.setWordWrap(True)
            lab.setStyleSheet(css)
            lay.addWidget(lab)
        row = QHBoxLayout()
        row.setSpacing(16)

        def close():
            dim.deleteLater()

        def yes():
            close()
            on_yes()
        for text, fn, primary in (("Batal", close, False), (yes_text, yes, True)):
            b = QPushButton(text)
            b.setFixedHeight(72)
            b.setMinimumWidth(240)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setStyleSheet(
                f"QPushButton {{ background: {COLORS['pink'] if primary else 'white'}; "
                f"color: {'white' if primary else COLORS['ink']}; border: 2px solid {COLORS['pink']}; "
                f"border-radius: 36px; font-size: 22px; font-weight: 900; padding: 0 28px; }}")
            b.clicked.connect(fn)
            row.addWidget(b)
        lay.addLayout(row)
        bw = min(760, host.width() - 60)
        box.setFixedWidth(bw)
        box.setFixedHeight(min(host.height() - 40, lay.totalHeightForWidth(bw)))
        box.move((host.width() - bw) // 2, max(20, (host.height() - box.height()) // 2))
        dim.show()
        dim.raise_()

    def _app_update(self):
        """Menu Admin > Update Aplikasi: newest version from the app's Drive folder."""
        home = self.stack.widget(self.SCREEN_HOME)
        if not getattr(sys, "frozen", False):
            self._show_popup(home, "Update aplikasi",
                             "Update otomatis hanya untuk NeoPhoto.exe. Sekarang aplikasi jalan dari file .py.")
            return
        up = self._drive_uploader()
        if up is None:
            self._show_popup(home, "Update aplikasi", "Google Drive belum login (Menu Admin > Login Google Drive).")
            return
        self._show_popup(home, "Update aplikasi", f"Versi sekarang {APP_VERSION}. Mengecek versi terbaru…")

        def work():
            try:
                info = up.read_json(UPDATE_INFO_NAME)
            except Exception as e:
                self._ui(lambda m=f"Gagal cek update: {e}": self._show_popup(home, "Update aplikasi", m))
                return
            if not info or not remote_sync.is_newer(info.get("version"), APP_VERSION):
                self._ui(lambda: self._show_popup(home, "Update aplikasi",
                                                  f"Sudah versi terbaru ({APP_VERSION})."))
                return
            self._update_info = info
            notes = str(info.get("notes") or "").strip()

            def ask():
                if getattr(self, "_popup", None) is not None:
                    self._popup.deleteLater()
                    self._popup = None
                self._confirm(f"Update ke versi {info.get('version')}?",
                              (notes + "\n\n" if notes else "") +
                              f"Versi sekarang {APP_VERSION}. Aplikasi akan tertutup sebentar lalu "
                              f"terbuka lagi. Jangan lakukan saat ada customer.",
                              "Update sekarang", lambda: self._app_update_install(up, info))
            self._ui(ask)
        threading.Thread(target=work, daemon=True).start()

    def _report_update_result(self):
        """First start after Menu Admin > Update Aplikasi: tell the staff it worked."""
        if not _UPDATED_FROM:
            return
        LOG.info(f"[UPDATE] now running {APP_VERSION} (updated from {_UPDATED_FROM})")
        self._show_popup(self.stack.widget(self.SCREEN_HOME), "Update berhasil",
                         f"Aplikasi sekarang versi {APP_VERSION} (sebelumnya {_UPDATED_FROM}).")

    def _app_update_install(self, up, info):
        """Download, check and put the new exe in place, start it, then close this app.
        The steps and why each is safe: remote_sync (above install_exe)."""
        home = self.stack.widget(self.SCREEN_HOME)
        want_version = str(info.get("version") or "").strip()
        self._show_popup(home, "Update aplikasi", "Mengunduh update…")
        shown = {"pct": -10, "done": False}

        def progress(frac):
            pct = int(frac * 100)
            if pct - shown["pct"] >= 10:
                shown["pct"] = pct
                self._ui(lambda: shown["done"] or
                         self._show_popup(home, "Update aplikasi", f"Mengunduh update… {pct}%"))

        def say(text):
            self._ui(lambda: self._show_popup(home, "Update aplikasi", text))

        def work():
            import os as _o, shutil
            exe_name = Path(sys.executable).name
            upd = BASE_DIR / remote_sync.UPDATE_DIR
            prev = proc = None
            try:
                zpath = upd / Path(str(info.get("file") or "update.zip")).name
                LOG.info(f"[UPDATE] downloading {zpath.name} ({want_version})")
                up.download(info["file_id"], zpath, progress)
                shown["done"] = True
                want_sha = str(info.get("sha256") or "").lower()
                if want_sha and remote_sync.sha256_file(zpath) != want_sha:
                    raise remote_sync.UpdateError("file update rusak (checksum beda), coba lagi")
                new_dir = upd / "new"
                shutil.rmtree(new_dir, ignore_errors=True)
                new_dir.mkdir(parents=True)
                new_exe = new_dir / exe_name
                with zipfile.ZipFile(zpath) as z:
                    member = next((n for n in z.namelist()
                                   if Path(n).name.lower() == exe_name.lower()), None)
                    if member is None:
                        member = next((n for n in z.namelist() if n.lower().endswith(".exe")), None)
                    if member is None:
                        raise remote_sync.UpdateError("tidak ada file .exe di dalam update")
                    with z.open(member) as src, open(new_exe, "wb") as dst:
                        shutil.copyfileobj(src, dst)

                say("Memasang update… aplikasi baru sedang dibuka (bisa 1–2 menit).")
                prev = remote_sync.install_exe(BASE_DIR, new_exe, exe_name, APP_VERSION)
                pids = [_o.getpid()]
                mei = getattr(sys, "_MEIPASS", "")
                if mei and Path(mei).resolve() != Path(sys.executable).resolve().parent:
                    pids.append(_o.getppid())   # one-file exe: wait for its launcher too
                ready = upd / f"ready-{_o.getpid()}.txt"
                ready.unlink(missing_ok=True)
                proc = remote_sync.start_updated(BASE_DIR / exe_name, pids, APP_VERSION, ready,
                                                 keep_args=sys.argv[1:])
                LOG.info(f"[UPDATE] new exe started (pid {proc.pid}), waiting until it is ready")
                got = remote_sync.wait_ready(proc, ready, timeout=240)
                LOG.info(f"[UPDATE] new app is ready and reports version {got}")
                if want_version and got != want_version:
                    raise remote_sync.UpdateError(
                        f"file update berisi versi {got}, bukan {want_version}. Naikkan APP_VERSION, "
                        f"build ulang, lalu publish lagi")
                ready.unlink(missing_ok=True)
                LOG.info(f"[UPDATE] {APP_VERSION} -> {got}: closing this app, the new one takes over")
            except Exception as e:
                LOG.error(f"[UPDATE] failed: {e}")
                if proc is not None:
                    remote_sync.end_process_tree(proc)
                tail = f"Aplikasi tetap versi {APP_VERSION}, tidak ada yang berubah."
                if prev is not None:
                    try:
                        remote_sync.restore_exe(BASE_DIR, exe_name, prev)
                    except Exception as e2:
                        tail = (f"EXE LAMA BELUM KEMBALI ({e2}). Sebelum menutup aplikasi, copy "
                                f"_update\\{prev.name} menjadi {exe_name}.")
                shown["done"] = True
                self._ui(lambda m=f"{e}\n\n{tail}": self._show_popup(home, "Update gagal", m))
                return
            try:
                zpath.unlink()
            except OSError:
                pass
            self._ui(self.close)
        threading.Thread(target=work, daemon=True).start()

    # ---- Menu Admin > Atur Produk
    PE_FIELDS = (
        ("name", "Nama paket", "text", None),
        ("id", "ID produk (unik, jangan diganti kalau sudah dipakai)", "text", None),
        ("poses", "Jumlah pose", "int", None),
        ("frame_dir", "Folder frame", "frames", None),
        ("cut", "Potong kertas", "choice", [("none", "Tidak"), ("2inch", "Potong 2 inch")]),
        ("paper_name", "Nama kertas printer (boleh kosong)", "text", None),
        ("price", "Harga paket (Rp)", "int", None),
        ("free_photos", "Foto gratis (0 = sama dengan pose)", "int", None),
        ("bonus_price", "Harga foto bonus (Rp)", "int", None),
        ("extra_print_price", "Harga cetak tambahan (Rp)", "int", None),
        ("active", "Tampil di mesin", "choice", [(True, "Ya"), (False, "Tidak")]),
        ("booth_sale", "Bisa dibeli di mesin (QRIS)", "choice",
         [(True, "Ya"), (False, "Tidak, hanya kode dari kasir")]),
    )

    def _frame_dirs(self):
        root = BASE_DIR / "frames"
        dirs = sorted(d for d in root.iterdir() if d.is_dir() and any(d.glob("*.png"))) if root.exists() else []
        return [f"frames/{d.name}" for d in dirs]

    def _pe_button_css(self):
        return (f"QPushButton {{ background: white; color: {COLORS['ink']}; border: 2px solid {COLORS['pink_soft']}; "
                f"border-radius: 26px; font-size: 20px; font-weight: 800; padding: 0 22px; }}"
                f"QPushButton:checked {{ background: {COLORS['pink']}; color: white; border-color: {COLORS['pink']}; }}")

    def _build_products_screen(self):
        screen = QWidget()
        screen.setStyleSheet("background: transparent;")
        root = QVBoxLayout(screen)
        root.setContentsMargins(60, 24, 60, 16)
        root.setSpacing(12)
        head = QHBoxLayout()
        title = QLabel("Atur Produk")
        title.setStyleSheet(f"color: {COLORS['ink']}; font-size: 44px; font-weight: 800; "
                            f"font-family: '{FONT_DISPLAY}'; background: transparent;")
        head.addWidget(title)
        head.addStretch(1)
        self.pe_status = QLabel("")
        self.pe_status.setWordWrap(True)
        self.pe_status.setMaximumWidth(520)
        self.pe_status.setStyleSheet(f"color: {COLORS['danger']}; font-size: 20px; font-weight: 800; "
                                     f"background: transparent;")
        head.addWidget(self.pe_status)
        head.addSpacing(16)
        for text, fn, primary, w in (("Kembali", self._reset_to_home, False, 170),
                                     ("Simpan di mesin ini", self._pe_save_local, False, 290),
                                     ("Simpan ke semua mesin", self._pe_save_all, True, 320)):
            b = QPushButton(text)
            b.setFixedSize(w, 64)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setStyleSheet(
                f"QPushButton {{ background: {COLORS['pink'] if primary else 'white'}; "
                f"color: {'white' if primary else COLORS['ink']}; border: 2px solid {COLORS['pink']}; "
                f"border-radius: 32px; font-size: 21px; font-weight: 900; }}")
            b.clicked.connect(fn)
            head.addWidget(b)
        root.addLayout(head)

        body = QHBoxLayout()
        body.setSpacing(24)
        # left: the products
        left = QVBoxLayout()
        left.setSpacing(10)
        lscroll = QScrollArea()
        lscroll.setWidgetResizable(True)
        lscroll.setFixedWidth(400)
        lscroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        lscroll.setStyleSheet("QScrollArea { border: none; background: transparent; }"
                              "QScrollArea > QWidget > QWidget { background: transparent; }")
        lhost = QWidget()
        self.pe_list = QVBoxLayout(lhost)
        self.pe_list.setContentsMargins(0, 0, 0, 0)
        self.pe_list.setSpacing(10)
        lscroll.setWidget(lhost)
        enable_touch_scroll(lscroll)
        left.addWidget(lscroll, 1)
        for text, fn in (("+ Produk baru", self._pe_add), ("Hapus produk ini", self._pe_delete)):
            b = QPushButton(text)
            b.setFixedSize(400, 60)
            b.setCursor(Qt.PointingHandCursor)
            b.setFocusPolicy(Qt.NoFocus)
            b.setStyleSheet(f"QPushButton {{ background: white; color: {COLORS['ink']}; "
                            f"border: 2px dashed {COLORS['pink']}; border-radius: 30px; "
                            f"font-size: 20px; font-weight: 900; }}")
            b.clicked.connect(fn)
            left.addWidget(b)
        body.addLayout(left)
        # right: the form
        card = QWidget()
        card.setAttribute(Qt.WA_StyledBackground, True)
        card.setStyleSheet("background: rgba(255,255,255,0.85); border-radius: 22px;")
        grid = QGridLayout(card)
        grid.setContentsMargins(28, 18, 28, 18)
        grid.setHorizontalSpacing(24)
        grid.setVerticalSpacing(8)
        field_css = f"""
            QLineEdit {{ background: white; color: {COLORS['ink']}; border: 2px solid {COLORS['pink_soft']};
                         border-radius: 12px; padding: 0 14px; font-size: 22px; font-weight: 600; }}
            QLineEdit:focus {{ border: 3px solid {COLORS['pink']}; }}"""
        self._pe_widgets = {}
        self._pe_line_edits = set()
        for row, (key, label, kind, choices) in enumerate(self.PE_FIELDS):
            lab = QLabel(label)
            lab.setWordWrap(True)
            lab.setFixedWidth(340)
            lab.setStyleSheet(f"color: {COLORS['ink']}; font-size: 20px; font-weight: 700; background: transparent;")
            grid.addWidget(lab, row, 0)
            if kind in ("text", "int"):
                w = QLineEdit()
                w.setFixedHeight(50)
                w.setStyleSheet(field_css)
                if kind == "int":
                    w.setValidator(QRegExpValidator(QRegExp(r"[0-9]{0,9}")))
                    w.setMaximumWidth(260)
                w.installEventFilter(self)
                self._pe_line_edits.add(w)
                grid.addWidget(w, row, 1)
                self._pe_widgets[key] = (kind, w)
            else:
                strip = QScrollArea()
                strip.setWidgetResizable(True)
                strip.setFixedHeight(64)
                strip.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
                strip.setStyleSheet("QScrollArea { border: none; background: transparent; }"
                                    "QScrollArea > QWidget > QWidget { background: transparent; }")
                host = QWidget()
                hl = QHBoxLayout(host)
                hl.setContentsMargins(0, 0, 0, 0)
                hl.setSpacing(10)
                strip.setWidget(host)
                enable_touch_scroll(strip)
                grid.addWidget(strip, row, 1)
                slot = {"row": hl, "buttons": []}
                if kind == "choice":
                    self._pe_fill_choices(slot, choices)
                self._pe_widgets[key] = (kind, slot)
        body.addWidget(card, 1)
        root.addLayout(body, 1)
        self.pe_keyboard = OnScreenKeyboard()
        root.addWidget(self.pe_keyboard, 0, Qt.AlignHCenter)
        self.stack.addWidget(screen)
        self.SCREEN_PRODUCTS = self.stack.indexOf(screen)

    def _pe_fill_choices(self, slot, choices):
        row = slot["row"]
        while row.count():
            item = row.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        slot["buttons"] = []
        for value, text in choices:
            b = QPushButton(text)
            b.setCheckable(True)
            b.setAutoExclusive(True)
            b.setFixedHeight(52)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(self._pe_button_css())
            row.addWidget(b)
            slot["buttons"].append((value, b))
        row.addStretch(1)

    def _open_products(self):
        if not self._is_super():
            return
        if not hasattr(self, "SCREEN_PRODUCTS"):
            self._build_products_screen()
        dirs = self._frame_dirs()
        self._pe_fill_choices(self._pe_widgets["frame_dir"][1], [(d, d.split("/", 1)[-1]) for d in dirs])
        self._pe_items = [self._pe_filled(p) for p in apply_product_overrides(base_products())]
        self._pe_sel = 0 if self._pe_items else -1
        self.pe_status.setText("")
        self._pe_refresh_list()
        self._pe_load_form()
        LOG.info("[ADMIN] product editor opened")
        self.stack.setCurrentIndex(self.SCREEN_PRODUCTS)

    @staticmethod
    def _pe_filled(p):
        """Product with the values it really uses filled in (prices from config "pricing"
        when the product has none), so the form shows them and unchanged ones compare equal."""
        q = dict(p)
        for k in ("price", "free_photos", "bonus_price", "extra_print_price"):
            q[k] = _price(p, k)
        q["cut"] = p.get("cut") or "none"
        q["paper_name"] = p.get("paper_name") or ""
        q["active"] = _is_active(p)
        q["booth_sale"] = sold_at_booth(p)
        return q

    def _pe_refresh_list(self):
        while self.pe_list.count():
            item = self.pe_list.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for i, p in enumerate(self._pe_items):
            text = str(p.get("name") or p.get("id") or "?")
            if not p.get("active", True):
                text += "  (disembunyikan)"
            elif not sold_at_booth(p):
                text += "  (kasir saja)"
            b = QPushButton(text)
            b.setCheckable(True)
            b.setChecked(i == self._pe_sel)
            b.setFixedHeight(64)
            b.setFocusPolicy(Qt.NoFocus)
            b.setCursor(Qt.PointingHandCursor)
            b.setStyleSheet(self._pe_button_css().replace("border-radius: 26px", "border-radius: 16px"))
            b.clicked.connect(partial(self._pe_select, i))
            self.pe_list.addWidget(b)
        self.pe_list.addStretch(1)

    def _pe_select(self, i):
        self._pe_commit_form()
        self._pe_sel = i
        self._pe_refresh_list()
        self._pe_load_form()

    def _pe_load_form(self):
        p = self._pe_items[self._pe_sel] if 0 <= self._pe_sel < len(self._pe_items) else {}
        first = None
        for key, (kind, w) in self._pe_widgets.items():
            val = p.get(key, "")
            if kind in ("text", "int"):
                w.setText("" if val is None else str(val))
                w.setEnabled(bool(p))
                first = first or w
            else:
                if key == "active":
                    val = _is_active(p) if p else True
                elif key == "booth_sale":
                    val = sold_at_booth(p) if p else True
                matched = False
                for value, b in w["buttons"]:
                    on = str(value) == str(val)
                    b.setChecked(on)
                    matched = matched or on
                    b.setEnabled(bool(p))
                if not matched and w["buttons"] and key == "cut":
                    w["buttons"][0][1].setChecked(True)
        self.pe_keyboard.target = first

    def _pe_commit_form(self):
        if not (0 <= self._pe_sel < len(self._pe_items)):
            return
        p = self._pe_items[self._pe_sel]
        for key, (kind, w) in self._pe_widgets.items():
            if kind == "text":
                p[key] = w.text().strip()
            elif kind == "int":
                txt = w.text().strip()
                p[key] = int(txt) if txt.isdigit() else 0
            else:
                picked = [value for value, b in w["buttons"] if b.isChecked()]
                if picked:
                    p[key] = picked[0]

    def _pe_add(self):
        self._pe_commit_form()
        ids = {str(p.get("id")) for p in self._pe_items}
        n = 1
        while f"produk{n}" in ids:
            n += 1
        dirs = self._frame_dirs()
        self._pe_items.append({"id": f"produk{n}", "name": f"Produk {n}", "poses": 4,
                               "frame_dir": dirs[0] if dirs else "frames", "cut": "none", "paper_name": "",
                               "price": _price({}, "price"), "free_photos": 0,
                               "bonus_price": _price({}, "bonus_price"),
                               "extra_print_price": _price({}, "extra_print_price"), "active": True})
        self._pe_sel = len(self._pe_items) - 1
        self._pe_refresh_list()
        self._pe_load_form()

    def _pe_delete(self):
        if not (0 <= self._pe_sel < len(self._pe_items)):
            return
        gone = self._pe_items.pop(self._pe_sel)
        self._pe_sel = min(self._pe_sel, len(self._pe_items) - 1)
        self._pe_refresh_list()
        self._pe_load_form()
        self.pe_status.setText(f"{gone.get('name') or gone.get('id')} dihapus (belum disimpan)")

    def _pe_validate(self):
        self._pe_commit_form()
        seen = set()
        for i, p in enumerate(self._pe_items):
            pid = str(p.get("id") or "").strip()
            if not pid or len(pid) > 60 or re.search(r"[\\/\"']", pid):
                return i, "ID belum diisi, atau berisi tanda / \\ \" '"
            if pid in seen:
                return i, f"ID {pid} dipakai dua kali"
            seen.add(pid)
            if not str(p.get("name") or "").strip():
                return i, "Nama paket belum diisi"
            if int(p.get("poses") or 0) < 1:
                return i, "Jumlah pose minimal 1"
        if not any(p.get("active", True) for p in self._pe_items):
            return -1, "Minimal satu produk harus tampil"
        return None, ""

    def _pe_check(self):
        i, why = self._pe_validate()
        if why:
            if i is not None and i >= 0:
                self._pe_sel = i
                self._pe_refresh_list()
                self._pe_load_form()
            self.pe_status.setText(why)
            return False
        return True

    def _pe_done(self, msg):
        self._reset_to_home()
        self._apply_products(load_products())
        self._show_popup(self.stack.widget(self.SCREEN_HOME), "Produk tersimpan", msg)

    def _pe_save_local(self):
        """Only this booth: the differences from the shared list go into config.json."""
        if not self._pe_check():
            return
        norm = lambda v: str(v).strip().lower()
        base = {str(p.get("id")): p for p in base_products()}
        over = {}
        for p in self._pe_items:
            pid = str(p["id"])
            b = base.get(pid)
            if b is None:
                over[pid] = {k: v for k, v in p.items() if k != "id"}
                continue
            b = self._pe_filled(b)
            diff = {k: p.get(k) for k in PRODUCT_FIELDS if norm(p.get(k, "")) != norm(b.get(k, ""))}
            if diff:
                over[pid] = diff
        kept = {str(p["id"]) for p in self._pe_items}
        for pid in base:
            if pid not in kept:
                over[pid] = {"active": False}
        try:
            save_config_values({"product_overrides": over})
        except Exception as e:
            self.pe_status.setText(f"Gagal simpan: {e}")
            return
        LOG.info(f"[PRODUCTS] booth-only changes saved for {len(over)} product(s)")
        self._pe_done("Perubahan hanya berlaku di mesin ini.")

    def _pe_save_all(self):
        """Every booth: the whole list goes to products.json in the app's Drive folder."""
        if not self._pe_check():
            return
        up = self._drive_uploader()
        if up is None:
            self.pe_status.setText("Google Drive belum login (Menu Admin > Login Google Drive)")
            return
        rows = [dict(p) for p in self._pe_items]
        self.pe_status.setText("Menyimpan ke Google Drive…")

        def work():
            try:
                up.write_json(PRODUCTS_CENTRAL_NAME, {
                    "products": rows, "updated_by": str(cfg_get("booth_name", "") or ""),
                    "updated_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")})
                store_central_products(rows)
                save_config_values({"product_overrides": {}})
            except Exception as e:
                LOG.error(f"[PRODUCTS] shared list save failed: {e}")
                self._ui(lambda m=f"Gagal simpan ke Drive: {e}": self.pe_status.setText(m))
                return
            LOG.info(f"[PRODUCTS] shared list saved ({len(rows)} product(s))")
            self._ui(lambda: self._pe_done(
                "Daftar produk tersimpan untuk semua mesin. Mesin lain ikut berubah saat cek berikutnya "
                "(atau Menu Admin > Update Frame & Produk)."))
        threading.Thread(target=work, daemon=True).start()

    def _gdrive_login(self):
        """Menu Admin > Login Google Drive: open the browser sign-in now (on purpose,
        with nobody in a session) and save oauth_token.json."""
        if not self._is_super():
            return
        cfg = _load_gdrive_config()
        tok = Path(cfg.get("token_path", "oauth_token.json"))
        tok = tok if tok.is_absolute() else BASE_DIR / tok
        home = self.stack.widget(self.SCREEN_HOME)
        self._show_popup(home, "Login Google Drive",
                         "Browser terbuka sebentar lagi. Login dengan akun Google yang punya folder Drive, "
                         "lalu kembali ke aplikasi ini.")

        def work():
            try:
                old = tok.with_suffix(".json.old")
                if tok.exists():
                    tok.replace(old)                       # force a fresh sign-in
                up = GDriveUploader(cfg.get("client_secrets_path", "client_secret.json"),
                                    cfg.get("folder_id", ""), cfg.get("token_path", "oauth_token.json"),
                                    interactive=True)
                email = up.account()
                if up._service is None:
                    if old.exists() and not tok.exists():
                        old.replace(tok)                   # keep the previous login
                    msg = ("Login gagal", f"{up._error or 'tidak diketahui'}")
                else:
                    if old.exists():
                        old.unlink()
                    LOG.info(f"[GDRIVE] signed in as {email or '?'}; token saved to {tok}")
                    msg = ("Google Drive tersambung",
                           f"Akun: {email or '-'}\nToken tersimpan di {tok.name}. Copy file ini (dan "
                           f"client_secret.json) ke mesin lain supaya tidak perlu login lagi.")
            except Exception as e:
                msg = ("Login gagal", str(e))
            self._ui(lambda: self._show_popup(self.stack.widget(self.SCREEN_HOME), *msg))
        threading.Thread(target=work, daemon=True).start()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self._ask_exit()
        elif event.key() == Qt.Key_F12:
            # Hidden admin: show session stats popup.
            self._show_session_stats()

    def _show_session_stats(self):
        stats = {"total": 0, "first_session": "-", "last_session": "-", "sessions": []}
        if STATS_FILE.exists():
            try:
                with open(STATS_FILE, "r", encoding="utf-8-sig") as f:
                    stats = json.load(f)
            except Exception as e:
                QMessageBox.warning(self, "Stats", f"Gagal baca stats: {e}")
                return
        sessions = stats.get("sessions", [])
        # Last 15 sessions, newest first.
        recent = list(reversed(sessions))[:15]
        lines = []
        for s in recent:
            layout = s.get("layout") or "?"
            lines.append(f"   #{s.get('n')}  {s.get('timestamp')}  [{layout}]")
        log_block = "\n".join(lines) or "   (belum ada sesi)"
        snap = self.dnp.snapshot() if self.dnp else None
        if snap and snap["available"]:
            paper = (f"PRINTER: {snap['status_text']}  \u00b7  kertas sisa "
                     f"{self._paper_shown(snap['remaining'])} / {snap['initial'] or '?'} lembar\n\n")
        elif snap:
            paper = f"PRINTER: status tidak terbaca ({snap['error']})\n\n"
        else:
            paper = "PRINTER: pemantau kertas tidak aktif\n\n"
        msg = (
            paper +
            f"TOTAL SESI: {stats.get('total', 0)}\n\n"
            f"Sesi pertama: {stats.get('first_session', '-')}\n"
            f"Sesi terakhir: {stats.get('last_session', '-')}\n\n"
            f"15 sesi terakhir:\n{log_block}\n\n"
            f"File lengkap: {STATS_FILE}\n"
            f"(juga ke-upload ke GDrive sebagai _SESSION_STATS.json)"
        )
        QMessageBox.information(self, "Log Sesi (Admin)", msg)


def _apply_ui_scaling(app):
    """Auto-scale the UI for laptops with screens smaller than the 1920x1080
    design target. Monkey-patches QWidget.setStyleSheet (regex-scales every
    `Npx` value in CSS) plus the common fixed-size setters so existing
    hardcoded sizes shrink proportionally. Called once before MainWindow
    is built. On full-HD+ screens it's a no-op."""
    import re
    screen = app.primaryScreen()
    if screen is None:
        return
    geom = screen.availableGeometry()
    sw, sh = geom.width(), geom.height()
    # Reference: design was sized for 1920x1080. Pick the tighter axis.
    scale = min(sw / 1920.0, sh / 1080.0)
    # Don't upscale on big screens; don't shrink below 0.55 (gets unreadable).
    if scale >= 0.98:
        LOG.info(f"[UI] screen {sw}x{sh} — no scaling needed")
        return
    scale = max(0.55, scale)
    LOG.info(f"[UI] screen {sw}x{sh} — applying UI scale {scale:.3f}")

    _px_re = re.compile(r'(\d+)px')
    def _scale_css(css):
        if not css:
            return css
        return _px_re.sub(
            lambda m: f"{max(1, int(round(int(m.group(1)) * scale)))}px",
            css)

    # Patch setStyleSheet so every CSS string passing through gets scaled.
    _orig_setStyleSheet = QWidget.setStyleSheet
    def _patched_setStyleSheet(self, css):
        _orig_setStyleSheet(self, _scale_css(css))
    QWidget.setStyleSheet = _patched_setStyleSheet

    # Scale all fixed/min/max size setters.
    def _scale_int(n):
        try:
            return max(1, int(round(float(n) * scale)))
        except (TypeError, ValueError):
            return n

    for method_name in ("setFixedHeight", "setFixedWidth",
                        "setMinimumHeight", "setMinimumWidth",
                        "setMaximumHeight", "setMaximumWidth"):
        orig = getattr(QWidget, method_name)
        def _make(orig_fn):
            def _patched(self, n):
                return orig_fn(self, _scale_int(n))
            return _patched
        setattr(QWidget, method_name, _make(orig))

    _orig_setFixedSize = QWidget.setFixedSize
    def _patched_setFixedSize(self, *args):
        if len(args) == 1:
            sz = args[0]
            if isinstance(sz, QSize):
                sz = QSize(_scale_int(sz.width()), _scale_int(sz.height()))
            _orig_setFixedSize(self, sz)
        else:
            w, h = args
            _orig_setFixedSize(self, _scale_int(w), _scale_int(h))
    QWidget.setFixedSize = _patched_setFixedSize

    # Spacing + content margins on layouts.
    from PyQt5.QtWidgets import QLayout
    _orig_setSpacing = QLayout.setSpacing
    QLayout.setSpacing = lambda self, n, _o=_orig_setSpacing: _o(self, _scale_int(n))
    _orig_setContentsMargins = QLayout.setContentsMargins
    def _patched_setContentsMargins(self, *args):
        if len(args) == 4:
            l, t, r, b = args
            _orig_setContentsMargins(self,
                _scale_int(l), _scale_int(t), _scale_int(r), _scale_int(b))
        else:
            _orig_setContentsMargins(self, *args)
    QLayout.setContentsMargins = _patched_setContentsMargins


def _install_exit_camera_cleanup(app, win):
    """Close the camera session cleanly on every way out of the app, like
    test_canon.py's try/finally: normal quit, console window closed, Ctrl+C,
    logoff/shutdown. A session left open keeps the Canon body busy
    (EDS_ERR 0x81) until it is power-cycled."""
    def _on_quit():
        try:
            win._release_camera()
            win._wait_old_cameras()
        except Exception as e:
            LOG.warning(f"[EXIT] camera release failed: {e}")
    app.aboutToQuit.connect(_on_quit)
    if platform.system() != "Windows":
        return
    try:
        import ctypes
        from ctypes import wintypes
        HandlerRoutine = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.DWORD)

        def _console_handler(ctrl_type):
            # Runs on its own thread; Windows allows a few seconds here.
            LOG.info(f"[EXIT] console event {ctrl_type} - closing camera")
            try:
                from canon_edsdk import CanonCameraThread
                CanonCameraThread.stop_all(timeout_ms=4000)
            except Exception as e:
                LOG.warning(f"[EXIT] canon stop failed: {e}")
            return False   # continue with default handling (process exit)
        win._console_handler_ref = HandlerRoutine(_console_handler)  # keep alive
        ctypes.windll.kernel32.SetConsoleCtrlHandler(win._console_handler_ref, True)
    except Exception as e:
        LOG.warning(f"[EXIT] console handler not installed: {e}")


if __name__ == "__main__":
    _setup_qt_plugins()
    # The hidden website browser is never shown: no GPU for it (a GPU driver problem on
    # a new PC then cannot take the app down with it).
    if "--disable-gpu" not in _os_env.get("QTWEBENGINE_CHROMIUM_FLAGS", ""):
        _os_env["QTWEBENGINE_CHROMIUM_FLAGS"] = (_os_env.get("QTWEBENGINE_CHROMIUM_FLAGS", "")
                                                 + " --disable-gpu").strip()
    # QtWebEngine (hidden browser for the website) must be set up before QApplication.
    try:
        from PyQt5.QtCore import QCoreApplication
        QCoreApplication.setAttribute(Qt.AA_ShareOpenGLContexts)
        import PyQt5.QtWebEngineWidgets  # noqa: F401
    except Exception as e:
        LOG.warning(f"[WEB] PyQtWebEngine not available: {e}")
    _wait_for_old_app()
    if not _single_instance():
        LOG.warning("[APP] NeoPhoto is already running: this second start is closed")
        sys.exit(0)
    LOG.info(f"[APP] NeoPhoto versi {APP_VERSION} start (QRIS BCA: validityPeriod "
             f"{'dikirim' if getattr(BcaQrisClient, 'SEND_VALIDITY', True) else 'tidak dikirim'})")
    app = QApplication(sys.argv)
    _setup_fonts(app)
    _install_restyle()
    _apply_ui_scaling(app)
    win = MainWindow()
    _install_exit_camera_cleanup(app, win)
    code = app.exec_()
    win._shutdown()
    LOG.info(f"[EXIT] app closed (code {code})")
    logging.shutdown()
    # End the process now: an upload / encode thread still running would otherwise
    # keep it alive in the background (unsent sessions stay in pending_sessions.json).
    _os._exit(code)