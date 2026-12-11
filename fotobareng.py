"""Foto bareng: a PNG "co-star" (a cat, a character, a mascot...) in the live view
and in the photos, so guests pose with it.

Sets live in foto_bareng/<set>/ next to the app: PNG files with transparency,
used in name order, one per pose (pose 1 -> first PNG, pose 2 -> second, ...,
starting again after the last). Optional foto_bareng/<set>/set.json:

    {"label": "Geng Kucing", "mode": "character", "height": 0.8, "side": "alternate"}

mode "layout" (default): the PNG is a whole layer the size of the photo; it is
    scaled to cover the part of the photo that goes into the frame hole.
mode "character": the PNG is just the co-star (cut out); it stands on the bottom
    edge of that part, "height" of its height (0..1; at most 42% of its width,
    so it stays beside the guest in a portrait hole), on the "side" given:
    "left", "right" or "alternate" (right, left, right, ...).

New sets need no code: add a folder with PNGs (and set.json), restart the app.
"""

import json
import logging
import os
import sys
import threading

import cv2
import numpy as np

LOG = logging.getLogger("fotobareng")
FOLDER = "foto_bareng"

_lock = threading.Lock()
_sets = None             # [set dict], loaded once
_imgs = {}               # path -> BGRA array
_layers = {}             # (set, idx, w, h, side) -> (bgr float32, alpha float32), live sizes only


def _base_dir():
    dirs = []
    if getattr(sys, "frozen", False):
        dirs.append(os.path.join(os.path.dirname(sys.executable), FOLDER))
        if getattr(sys, "_MEIPASS", None):
            dirs.append(os.path.join(sys._MEIPASS, FOLDER))
    dirs.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), FOLDER))
    for d in dirs:
        if os.path.isdir(d) and any(os.path.isdir(os.path.join(d, x)) for x in os.listdir(d)):
            return d
    return dirs[0]


def sets():
    """[{"id", "label", "files": [paths], "mode", "height", "side"}] with at least one PNG."""
    global _sets
    with _lock:
        if _sets is not None:
            return _sets
        out = []
        base = _base_dir()
        try:
            names = sorted(os.listdir(base))
        except OSError:
            names = []
        for name in names:
            d = os.path.join(base, name)
            if not os.path.isdir(d):
                continue
            files = [os.path.join(d, f) for f in sorted(os.listdir(d)) if f.lower().endswith(".png")]
            if not files:
                continue
            meta = {}
            try:
                with open(os.path.join(d, "set.json"), "r", encoding="utf-8-sig") as fh:
                    meta = json.load(fh) or {}
            except FileNotFoundError:
                pass
            except Exception as e:
                LOG.warning(f"[FOTOBARENG] {name}/set.json unreadable: {e}")
            out.append({"id": name,
                        "label": str(meta.get("label") or name.replace("_", " ").title()),
                        "files": files,
                        "mode": "character" if str(meta.get("mode", "")).lower() == "character" else "layout",
                        "height": min(1.0, max(0.2, float(meta.get("height", 0.8) or 0.8))),
                        "side": str(meta.get("side", "alternate")).lower()})
        _sets = out
        LOG.info(f"[FOTOBARENG] {base}: {len(out)} set(s) {', '.join(s['id'] for s in out)}")
        return out


def find(set_id):
    for s in sets():
        if s["id"] == set_id:
            return s
    return None


def _image(path):
    with _lock:
        img = _imgs.get(path)
        if img is None:
            img = cv2.imread(path, cv2.IMREAD_UNCHANGED)
            if img is not None and img.ndim == 3 and img.shape[2] == 3:
                img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
            if img is not None and img.ndim == 3 and img.shape[2] == 4:
                ys, xs = np.nonzero(img[:, :, 3] > 8)
                img = (img, (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1) if len(xs) else
                       (0, 0, img.shape[1], img.shape[0]))
            else:
                img = (None, None)
            _imgs[path] = img
        return img


def thumbnail(set_id):
    """BGRA picture of the set's first co-star, cut to its visible part (for buttons)."""
    s = find(set_id)
    if not s:
        return None
    img, (x0, y0, x1, y1) = _image(s["files"][0])
    return None if img is None else img[y0:y1, x0:x1]


def _layer(s, idx, w, h):
    """The co-star for pose idx on a w x h area: (BGR float32, alpha float32 HxWx1)."""
    img, bbox = _image(s["files"][idx % len(s["files"])])
    if img is None:
        return None
    if s["mode"] == "character":
        x0, y0, x1, y1 = bbox
        piece = img[y0:y1, x0:x1]
        ratio = piece.shape[1] / float(piece.shape[0])
        # "height" of the area, but never wider than 42% of it (portrait frame holes)
        ch = max(2, int(min(h * s["height"], w * 0.42 / ratio)))
        cw = max(2, int(ch * ratio))
        piece = cv2.resize(piece, (cw, ch), interpolation=cv2.INTER_AREA)
        side = s["side"]
        if side not in ("left", "right"):
            side = "right" if idx % 2 == 0 else "left"
        layer = np.zeros((h, w, 4), np.uint8)
        px = int(w * 0.80 - cw / 2) if side == "right" else int(w * 0.20 - cw / 2)
        px = min(max(px, -cw // 3), w - cw + cw // 3)          # may stick out a little
        py = h - ch
        sx0, sx1 = max(0, -px), min(cw, w - px)
        if sx1 > sx0:
            layer[py:py + ch, px + sx0:px + sx1] = piece[:, sx0:sx1]
    else:
        ih, iw = img.shape[:2]
        sc = max(w / float(iw), h / float(ih))                 # cover the area
        rw, rh = max(1, int(round(iw * sc))), max(1, int(round(ih * sc)))
        big = cv2.resize(img, (rw, rh), interpolation=cv2.INTER_AREA if sc < 1 else cv2.INTER_LINEAR)
        ox, oy = (rw - w) // 2, (rh - h) // 2
        layer = big[oy:oy + h, ox:ox + w]
    a = layer[:, :, 3:4].astype(np.float32) / 255.0
    return layer[:, :, :3].astype(np.float32), a


def apply(img_bgr, set_id, idx, aspect=None):
    """Copy of the photo with the co-star of pose idx. aspect: the frame hole's
    width / height; the co-star goes into the middle part of that shape (the
    part that fills the hole), else the whole photo."""
    s = find(set_id) if set_id else None
    if s is None or img_bgr is None:
        return img_bgr
    H, W = img_bgr.shape[:2]
    x0, y0, w, h = 0, 0, W, H
    if aspect and abs(W / float(H) - aspect) > 0.02:
        if W / float(H) > aspect:
            w = int(round(H * aspect)); x0 = (W - w) // 2
        else:
            h = int(round(W / aspect)); y0 = (H - h) // 2
    key = (set_id, idx % len(s["files"]), w, h)
    small = w * h <= 2_000_000                                 # live view sizes: keep ready
    lay = _layers.get(key) if small else None
    if lay is None:
        lay = _layer(s, idx, w, h)
        if lay is None:
            return img_bgr
        if small:
            if len(_layers) > 40:
                _layers.clear()
            _layers[key] = lay
    rgb, a = lay
    out = img_bgr.copy()
    part = out[y0:y0 + h, x0:x0 + w].astype(np.float32)
    out[y0:y0 + h, x0:x0 + w] = (rgb * a + part * (1.0 - a)).astype(np.uint8)
    return out
