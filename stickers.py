"""Face stickers (TikTok-style): PNG stickers placed on every detected face.

Stickers live in stickers/ next to the app: PNG files with transparency plus
stickers/stickers.json, which lists each sticker as one or more parts:

    {"id": "pita", "label": "Pita",
     "parts": [{"file": "bow.png", "anchor": "head", "width": 0.8, "dy": -0.08}]}

anchor: "head" (above the forehead), "eyes", "cheeks" (drawn on both cheeks),
"nose" or "mouth". width: sticker width as a share of the face width. dy / dx:
extra shift in face widths (dy < 0 = up), along the face's own tilt. rot:
extra tilt in degrees (optional). shadow: strength of the soft shadow it casts
(default 0.22; 0 for makeup-like stickers drawn on the skin). category: group
name for the picker tabs.
New stickers need no code: add the PNG and a line in stickers.json.

App updates: the stickers folder next to the exe (copied at install) wins over the
pack built into the exe, and an update from Drive only replaces the exe. So at start,
when the built-in pack differs from the one last copied into that folder, it is copied
over (_refresh_from_app): new and redesigned stickers reach updated booths, and
stickers only that folder has (your own additions) stay.

Faces come from find_faces: YuNet boxes, eyes / nose / mouth from the MediaPipe
face mesh when available (follows a tilted head), else YuNet's own points.
LiveTracker smooths positions between camera frames so stickers don't jitter.
"""

import hashlib
import json
import logging
import math
import os
import shutil
import sys
import threading

import cv2
import numpy as np

from effects import detect_faces

LOG = logging.getLogger("stickers")

DEFAULT_SHADOW = 0.22    # soft shadow under a sticker; "shadow": 0 in a part turns it off

_lock = threading.Lock()
_catalog = None          # [sticker dict], loaded once
_images = {}             # file name -> BGRA array
_dir_lock = threading.Lock()
_dir = None              # folder chosen (and refreshed) once per run

PACK_MARKER = ".pack-from-app.json"   # in stickers\ next to the exe: the built-in pack last copied


def _pack_fingerprint(folder):
    """Content hash of a sticker pack: stickers.json and every file in the folder."""
    h = hashlib.sha1()
    for name in sorted(os.listdir(folder)):
        path = os.path.join(folder, name)
        if name.startswith(".") or not os.path.isfile(path):
            continue
        h.update(name.encode("utf-8") + b"\0")
        with open(path, "rb") as f:
            for block in iter(lambda: f.read(1 << 20), b""):
                h.update(block)
    return h.hexdigest()


def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            return json.load(f)
    except Exception:
        return default


def _refresh_from_app(local, bundled):
    """Bring the pack built into the exe into stickers\\ next to the exe when it changed
    since it was last copied there. Files with the same name are replaced; stickers.json
    becomes the built-in list plus the stickers only this folder has (not ones an earlier
    built-in pack brought and the new one dropped). True when local is up to date."""
    marker_path = os.path.join(local, PACK_MARKER)
    marker = _read_json(marker_path, {})
    fingerprint = _pack_fingerprint(bundled)
    if marker.get("fingerprint") == fingerprint:
        return True
    try:
        new = _read_json(os.path.join(bundled, "stickers.json"), None)
        if not isinstance(new, dict) or not isinstance(new.get("stickers"), list):
            raise ValueError("built-in stickers.json unreadable")
        old = _read_json(os.path.join(local, "stickers.json"), {})
        new_ids = {st.get("id") for st in new["stickers"]}
        from_app_before = set(marker.get("ids") or [])
        own = [st for st in (old.get("stickers") or []) if isinstance(st, dict)
               and st.get("id") not in new_ids and st.get("id") not in from_app_before]
        copied = 0
        for name in os.listdir(bundled):
            src = os.path.join(bundled, name)
            if name == "stickers.json" or name.startswith(".") or not os.path.isfile(src):
                continue
            shutil.copy2(src, os.path.join(local, name))
            copied += 1
        merged = dict(new, stickers=new["stickers"] + own)
        tmp = os.path.join(local, "stickers.json.tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(merged, f, ensure_ascii=False, indent=2)
        os.replace(tmp, os.path.join(local, "stickers.json"))
        with open(marker_path, "w", encoding="utf-8") as f:
            json.dump({"fingerprint": fingerprint, "ids": sorted(i for i in new_ids if i)}, f)
        LOG.info(f"[STICKER] pack from the app copied to {local}: {copied} file(s), "
                 f"{len(new['stickers'])} sticker(s)" + (f" + {len(own)} of this booth's own" if own else ""))
        return True
    except Exception as e:
        LOG.warning(f"[STICKER] cannot update {local} from the app's pack ({e}); "
                    f"using the pack inside the app")
        return False


def _sticker_dir():
    """stickers/ next to the app (your own set, kept up to date with the app's pack),
    else the copy built into the exe."""
    global _dir
    with _dir_lock:
        if _dir is not None:
            return _dir
        dirs = []
        local = bundled = None
        if getattr(sys, "frozen", False):
            local = os.path.join(os.path.dirname(sys.executable), "stickers")
            dirs.append(local)
            if getattr(sys, "_MEIPASS", None):
                bundled = os.path.join(sys._MEIPASS, "stickers")
                dirs.append(bundled)
        dirs.append(os.path.join(os.path.dirname(os.path.abspath(__file__)), "stickers"))
        has = lambda d: d is not None and os.path.exists(os.path.join(d, "stickers.json"))
        if has(local) and has(bundled) and os.path.abspath(local) != os.path.abspath(bundled):
            if not _refresh_from_app(local, bundled):
                _dir = bundled
                return _dir
        _dir = next((d for d in dirs if has(d)), dirs[0])
        return _dir


def file_path(file_name):
    return os.path.join(_sticker_dir(), file_name)


def catalog():
    """Stickers from stickers.json whose files exist: [{"id", "label", "parts"}]."""
    global _catalog
    with _lock:
        if _catalog is not None:
            return _catalog
        out = []
        path = os.path.join(_sticker_dir(), "stickers.json")
        LOG.info(f"[STICKER] reading {path}")
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                data = json.load(f)
            for st in data.get("stickers", []):
                parts = [p for p in st.get("parts", [])
                         if os.path.exists(os.path.join(_sticker_dir(), str(p.get("file", ""))))]
                if st.get("id") and parts:
                    out.append(dict(st, parts=parts))
        except Exception as e:
            LOG.warning(f"[STICKER] cannot read {path}: {e}")
        _catalog = out
        LOG.info(f"[STICKER] {len(out)} sticker(s): {', '.join(s['id'] for s in out)}")
        return out


def categories():
    """Category names in the order they first appear in stickers.json."""
    out = []
    for st in catalog():
        c = st.get("category") or "Lainnya"
        if c not in out:
            out.append(c)
    return out


def faces_from_mesh(meshes):
    """Sticker face dicts from face-mesh points (478 x 2 arrays, e.g. what the
    beauty filter already found for this frame): no second detection needed."""
    out = []
    for pts in meshes or []:
        if pts is None or len(pts) < 474:
            continue
        x0, y0 = float(pts[:, 0].min()), float(pts[:, 1].min())
        x1, y1 = float(pts[:, 0].max()), float(pts[:, 1].max())
        p = lambda i: (float(pts[i][0]), float(pts[i][1]))
        out.append(dict(box=(x0, y0, x1 - x0, y1 - y0), eyes=[p(468), p(473)], nose=p(4),
                        mouth=[p(61), p(291)]))
    out.sort(key=lambda f: -f["box"][2] * f["box"][3])
    return out


def find_faces(img):
    """Faces for stickers: YuNet finds them, then (when MediaPipe is there) the
    face mesh gives the eyes / nose / mouth, which follow a tilted head much
    better than YuNet's own points. Same dicts as effects.detect_faces."""
    faces = detect_faces(img)
    if not faces:
        return faces
    try:
        import beauty
        if not beauty.AVAILABLE:
            return faces
    except Exception:
        return faces
    out = []
    for f in faces[:8]:
        try:
            pts = beauty.mesh_for_box(img, f["box"])
        except Exception:
            pts = None
        if pts is None or len(pts) < 474:
            out.append(f)
            continue
        p = lambda i: (float(pts[i][0]), float(pts[i][1]))
        out.append(dict(f, eyes=[p(468), p(473)], nose=p(4), mouth=[p(61), p(291)]))
    return out + faces[8:]


def find(sticker_id):
    for st in catalog():
        if st["id"] == sticker_id:
            return st
    return None


def image(file_name):
    """BGRA sticker image (cached)."""
    with _lock:
        img = _images.get(file_name)
        if img is None:
            img = cv2.imread(os.path.join(_sticker_dir(), file_name), cv2.IMREAD_UNCHANGED)
            if img is not None and img.ndim == 3 and img.shape[2] == 3:
                img = cv2.cvtColor(img, cv2.COLOR_BGR2BGRA)
            _images[file_name] = img
        return img


def _geometry(face):
    """Face frame: eye centre, unit vectors along (x) and down (y) the face, width."""
    (ax, ay), (bx, by) = sorted(face["eyes"], key=lambda p: p[0])
    ex, ey = (ax + bx) / 2.0, (ay + by) / 2.0
    ang = math.atan2(by - ay, bx - ax)
    ux, uy = math.cos(ang), math.sin(ang)        # along the eye line
    vx, vy = -uy, ux                             # down the face
    fw = max(float(face["box"][2]), 2.2 * math.hypot(bx - ax, by - ay))
    return (ex, ey), (ux, uy), (vx, vy), fw, math.degrees(ang), ((ax, ay), (bx, by))


def _placements(face, part):
    """[(cx, cy, width_px, angle_deg)] for one sticker part on one face."""
    (ex, ey), (ux, uy), (vx, vy), fw, ang, (le, re) = _geometry(face)
    width = float(part.get("width", 1.0)) * fw
    dx = float(part.get("dx", 0.0)) * fw
    dy = float(part.get("dy", 0.0)) * fw
    anchor = part.get("anchor", "head")
    tilt = float(part.get("rot", 0.0))

    def at(px, py):
        return (px + ux * dx + vx * dy, py + uy * dx + vy * dy, width, ang + tilt)

    if anchor == "eyes":
        return [at(ex, ey)]
    if anchor == "nose":
        nx, ny = face.get("nose") or (ex + vx * 0.35 * fw, ey + vy * 0.35 * fw)
        return [at(nx, ny)]
    if anchor == "mouth":
        m = face.get("mouth")
        mx, my = ((m[0][0] + m[1][0]) / 2.0, (m[0][1] + m[1][1]) / 2.0) if m else \
            (ex + vx * 0.6 * fw, ey + vy * 0.6 * fw)
        return [at(mx, my)]
    if anchor == "cheeks":
        out = []
        for (px, py), side in ((le, -1), (re, 1)):
            cx = px + vx * 0.30 * fw + ux * side * 0.06 * fw
            cy = py + vy * 0.30 * fw + uy * side * 0.06 * fw
            out.append(at(cx, cy))
        return out
    # head: above the forehead, about 0.55 face widths over the eyes
    return [at(ex - vx * 0.55 * fw, ey - vy * 0.55 * fw)]


def _paste(img, rgba, cx, cy, width, angle_deg, shadow=0.0):
    """Alpha-blend a BGRA sticker onto img (BGR, in place), centred, scaled, rotated.

    The sticker is shrunk with area averaging first (smooth edges, no jaggies),
    toned to the light of the photo under it, and casts a soft shadow
    (shadow = its strength, 0 = none) down and to the right, so it sits on the
    person instead of floating over the picture."""
    sh, sw = rgba.shape[:2]
    scale = width / float(sw)
    if scale <= 0 or width < 4:
        return
    if scale < 1.0:
        rgba = cv2.resize(rgba, (max(1, int(round(sw * scale))), max(1, int(round(sh * scale)))),
                          interpolation=cv2.INTER_AREA)
        sh, sw = rgba.shape[:2]
        scale = width / float(sw)
    pad = int(width * 0.06) + 2 if shadow > 0 else 0
    m = cv2.getRotationMatrix2D((sw / 2.0, sh / 2.0), -angle_deg, scale)
    cos, sin = abs(m[0, 0]), abs(m[0, 1])
    ow, oh = int(sh * sin + sw * cos) + 2 + 2 * pad, int(sh * cos + sw * sin) + 2 + 2 * pad
    m[0, 2] += ow / 2.0 - sw / 2.0
    m[1, 2] += oh / 2.0 - sh / 2.0
    warped = cv2.warpAffine(rgba, m, (ow, oh), flags=cv2.INTER_LINEAR,
                            borderMode=cv2.BORDER_CONSTANT, borderValue=(0, 0, 0, 0))
    x0, y0 = int(round(cx - ow / 2.0)), int(round(cy - oh / 2.0))
    H, W = img.shape[:2]
    ix0, iy0, ix1, iy1 = max(0, x0), max(0, y0), min(W, x0 + ow), min(H, y0 + oh)
    if ix0 >= ix1 or iy0 >= iy1:
        return
    piece = warped[iy0 - y0:iy1 - y0, ix0 - x0:ix1 - x0]
    a = piece[:, :, 3:4].astype(np.float32) / 255.0
    dst = img[iy0:iy1, ix0:ix1].astype(np.float32)
    rgb = piece[:, :, :3].astype(np.float32)
    cover = a[:, :, 0] > 0.5
    if cover.any():
        # a dim photo dims the sticker a little (and a bright one lifts it a bit)
        lum = float(dst[cover].mean())
        rgb *= min(1.08, max(0.8, (lum / 135.0) ** 0.3))
    if shadow > 0:
        s = cv2.GaussianBlur(warped[:, :, 3], (0, 0), max(1.0, width * 0.022))
        off = np.float32([[1, 0, width * 0.012], [0, 1, width * 0.022]])
        s = cv2.warpAffine(s, off, (ow, oh))[iy0 - y0:iy1 - y0, ix0 - x0:ix1 - x0]
        dst *= 1.0 - (s[:, :, None].astype(np.float32) / 255.0) * float(shadow)
    img[iy0:iy1, ix0:ix1] = np.clip(rgb * a + dst * (1.0 - a), 0, 255).astype(np.uint8)


def draw(img_bgr, sticker_id, faces=None):
    """Copy of the photo with the sticker on every face (faces detected if not given)."""
    st = find(sticker_id) if sticker_id else None
    if st is None or img_bgr is None:
        return img_bgr
    if faces is None:
        try:
            faces = find_faces(img_bgr)
        except Exception as e:
            LOG.warning(f"[STICKER] face detection failed: {e}")
            return img_bgr
    if not faces:
        return img_bgr
    out = img_bgr.copy()
    for face in faces:
        for part in st["parts"]:
            rgba = image(part["file"])
            if rgba is None:
                continue
            shadow = float(part.get("shadow", DEFAULT_SHADOW))
            for cx, cy, width, ang in _placements(face, part):
                _paste(out, rgba, cx, cy, width, ang, shadow)
    return out


class LiveTracker:
    """Faces for a stream of frames (live view, video): detection every frame or
    every other frame, positions smoothed, a face kept for a few frames after it
    is lost so stickers don't blink."""

    def __init__(self, smooth=0.55, keep=6, every=1):
        self.smooth, self.keep, self.every = smooth, keep, max(1, every)
        self._tracks = []            # [{"face": dict, "miss": int}]
        self._n = 0

    @staticmethod
    def _center(face):
        x, y, w, h = face["box"]
        return x + w / 2.0, y + h / 2.0

    @staticmethod
    def _blend(old, new, k):
        def mix(a, b):
            if isinstance(a, (tuple, list)) and a and isinstance(a[0], (tuple, list)):
                return [mix(p, q) for p, q in zip(a, b)]
            if isinstance(a, (tuple, list)):
                return tuple(k * p + (1 - k) * q for p, q in zip(a, b))
            return k * a + (1 - k) * b
        return {key: mix(old[key], new[key]) for key in new if key in old}

    def faces(self, frame, found=None):
        """found: faces already detected for this frame (skips detection)."""
        self._n += 1
        if found is None:
            if self._n % self.every and self._tracks:
                return [t["face"] for t in self._tracks]
            try:
                found = find_faces(frame)
            except Exception:
                found = []
        used = set()
        for t in self._tracks:
            cx, cy = self._center(t["face"])
            best, best_d = None, None
            for i, f in enumerate(found):
                if i in used:
                    continue
                fx, fy = self._center(f)
                d = math.hypot(fx - cx, fy - cy)
                if d < 0.6 * t["face"]["box"][2] and (best_d is None or d < best_d):
                    best, best_d = i, d
            if best is None:
                t["miss"] += 1
            else:
                used.add(best)
                t["face"] = self._blend(t["face"], found[best], self.smooth)
                t["miss"] = 0
        # A track that just lost its face while a new face appeared elsewhere is the
        # same person who moved fast: jump there instead of leaving a ghost sticker
        # at the old spot for a few frames.
        for t in self._tracks:
            if t["miss"] == 0:
                continue
            free = [i for i in range(len(found)) if i not in used]
            if not free:
                break
            cx, cy = self._center(t["face"])
            j = min(free, key=lambda i: math.hypot(self._center(found[i])[0] - cx,
                                                   self._center(found[i])[1] - cy))
            used.add(j)
            t["face"], t["miss"] = found[j], 0
        self._tracks = [t for t in self._tracks if t["miss"] <= self.keep]
        self._tracks += [{"face": f, "miss": 0} for i, f in enumerate(found) if i not in used]
        return [t["face"] for t in self._tracks]

    def draw(self, frame, sticker_id, found=None):
        if not sticker_id:
            return frame
        return draw(frame, sticker_id, self.faces(frame, found))
