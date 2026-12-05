"""Default "foto bareng" set: original cartoon cats in meme-like moods (drawn
here, not copied from any meme or photo).

Usage: python tools/make_foto_bareng.py foto_bareng
Writes foto_bareng/geng_kucing/01_*.png ... and set.json (character mode).
"""
import json
import math
import sys
from pathlib import Path

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "foto_bareng") / "geng_kucing"
OUT.mkdir(parents=True, exist_ok=True)
sys.argv = [sys.argv[0], str(OUT)]
sys.path.insert(0, str(Path(__file__).resolve().parent))
import make_stickers as M          # noqa: E402  Canvas, bez, cbez, ellipse_pts, star_pts
from PIL import Image              # noqa: E402

M.OUT = OUT
STICKERS = Path(__file__).resolve().parent.parent / "stickers"

LINE = (52, 40, 44)
PINK = (246, 160, 182)


def cat(name, fur, fur_dk, belly, eyes="normal", mouth="w", arms="down", extra=None, stripes=False):
    c = M.Canvas(720, 940)
    cx = 360
    # tail
    c.line(M.bez((470, 800), (650, 760), (610, 560)), LINE, 46)
    c.line(M.bez((470, 800), (650, 760), (610, 560)), fur, 32)
    # body
    body = M.ellipse_pts(cx, 720, 185, 200)
    c.poly(body, fur, LINE, 7)
    c.poly(M.ellipse_pts(cx, 760, 110, 140), belly)
    # feet
    for sx in (-1, 1):
        c.poly(M.ellipse_pts(cx + sx * 95, 905, 70, 34), fur, LINE, 6)
    # arms
    if arms == "down":
        for sx in (-1, 1):
            c.poly(M.ellipse_pts(cx + sx * 150, 700, 46, 95, sx * 0.25), fur, LINE, 6)
    elif arms == "up":                       # both paws up (shocked)
        for sx in (-1, 1):
            c.poly(M.ellipse_pts(cx + sx * 215, 470, 45, 105, -sx * 0.55), fur, LINE, 6)
            c.poly(M.ellipse_pts(cx + sx * 255, 385, 42, 38), fur, LINE, 6)
    elif arms == "wave":                      # one paw up (smug / cool)
        c.poly(M.ellipse_pts(cx - 150, 700, 46, 95, -0.25), fur, LINE, 6)
        c.poly(M.ellipse_pts(cx + 215, 520, 45, 110, -0.7), fur, LINE, 6)
        c.poly(M.ellipse_pts(cx + 265, 430, 46, 42), fur, LINE, 6)
        for k in range(3):
            c.line([(cx + 245 + k * 18, 405), (cx + 245 + k * 18, 425)], LINE, 5)
    elif arms == "hug":                       # paws together at the chest (crying)
        for sx in (-1, 1):
            c.poly(M.ellipse_pts(cx + sx * 60, 610, 52, 44), fur, LINE, 6)
    # ears
    for sx in (-1, 1):
        ear = [(cx + sx * 70, 170), (cx + sx * 205, 40), (cx + sx * 215, 230)]
        c.poly(ear, fur, LINE, 7)
        c.poly([(cx + sx * 105, 175), (cx + sx * 195, 85), (cx + sx * 200, 200)], PINK)
    # head
    c.poly(M.ellipse_pts(cx, 330, 245, 205), fur, LINE, 7)
    if stripes:
        for k, dx in enumerate((-60, 0, 60)):
            c.line(M.bez((cx + dx - 16, 140), (cx + dx, 175), (cx + dx + 4, 205)), fur_dk, 16)
    c.poly(M.ellipse_pts(cx, 420, 120, 75), belly)            # muzzle
    # eyes
    ey = 320
    for sx in (-1, 1):
        ex = cx + sx * 105
        if eyes == "normal":
            c.ell(ex, ey, 34, 42, LINE)
            c.circle(ex - 10, ey - 14, 11, (255, 255, 255))
        elif eyes == "stare":                 # wide, tiny pupils
            c.circle(ex, ey, 58, (255, 255, 255), LINE, 6)
            c.circle(ex + sx * 4, ey + 6, 9, LINE)
        elif eyes == "glossy":                # huge wet eyes
            c.ell(ex, ey, 62, 70, LINE)
            c.circle(ex - 20, ey - 26, 22, (255, 255, 255))
            c.circle(ex + 22, ey + 18, 10, (255, 255, 255))
            c.ell(ex, ey + 58, 48, 12, (150, 200, 255, 200))
        elif eyes == "smug":                  # half closed
            c.poly(M.ellipse_pts(ex, ey + 8, 44, 22), LINE)
            c.poly([(ex - 52, ey - 6), (ex + 52, ey - 6), (ex + 52, ey + 4), (ex - 52, ey + 4)], fur)
            c.line([(ex - 50, ey - 4), (ex + 50, ey - 4)], LINE, 8)
        elif eyes == "shock":
            c.circle(ex, ey, 52, (255, 255, 255), LINE, 6)
            c.circle(ex, ey, 24, LINE)
            c.circle(ex - 8, ey - 8, 8, (255, 255, 255))
    if eyes == "glossy":                      # sad brows + tears
        for sx in (-1, 1):
            c.line([(cx + sx * 60, 235), (cx + sx * 150, 255)], LINE, 9)
            c.line(M.bez((cx + sx * 120, 390), (cx + sx * 150, 470), (cx + sx * 125, 560)), (120, 185, 255, 230), 22)
    # nose
    c.poly(M.cbez((cx, 400), (cx - 26, 382), (cx - 22, 370), (cx, 372))
           + M.cbez((cx, 372), (cx + 22, 370), (cx + 26, 382), (cx, 400)), PINK, LINE, 4)
    # mouth
    if mouth == "w":
        c.line(M.bez((cx - 50, 420), (cx - 25, 448), (cx, 412)), LINE, 7)
        c.line(M.bez((cx, 412), (cx + 25, 448), (cx + 50, 420)), LINE, 7)
    elif mouth == "o":
        c.ell(cx, 440, 16, 20, LINE)
    elif mouth == "wobble":
        c.line([(cx - 55, 450), (cx - 30, 435), (cx - 5, 452), (cx + 20, 435), (cx + 45, 452)], LINE, 7)
    elif mouth == "smirk":
        c.line(M.bez((cx - 40, 430), (cx + 10, 448), (cx + 60, 418)), LINE, 8)
    elif mouth == "scream":
        c.poly(M.ellipse_pts(cx, 455, 42, 52), (120, 30, 50), LINE, 6)
        c.ell(cx, 482, 24, 14, PINK)
    # whiskers
    for sx in (-1, 1):
        for dy in (-18, 6, 30):
            c.line([(cx + sx * 135, 410 + dy * 0.4), (cx + sx * 270, 395 + dy)], LINE, 5)
    # blush
    for sx in (-1, 1):
        c.ell(cx + sx * 165, 400, 34, 18, (255, 140, 160, 120))
    if extra:
        extra(c, cx)
    c.save(name)


def exclaim(c, cx):
    for x, ang in ((cx - 300, -0.3), (cx + 300, 0.3)):
        c.poly(M.ellipse_pts(x, 120, 14, 50, ang), (220, 50, 60))
        c.circle(x + math.sin(ang) * 70, 190, 13, (220, 50, 60))


def shades(c, cx):
    g = Image.open(STICKERS / "pixel_glasses.png").convert("RGBA")
    w = int(400 * M.SS)
    g = g.resize((w, int(g.height * w / g.width)), Image.NEAREST)
    c.im.alpha_composite(g, (int((cx - 200) * M.SS), int(270 * M.SS)))


def sparkles(c, cx):
    for x, y, r in ((cx - 290, 150, 34), (cx + 300, 240, 26), (cx - 250, 560, 22)):
        c.poly(M.star_pts(x, y, r, r * 0.28, 4), (255, 214, 90), (200, 140, 30), 3)


cat("01_bengong.png", (178, 178, 186), (140, 140, 150), (236, 236, 240), eyes="stare", mouth="o")
cat("02_nangis.png", (250, 243, 232), (220, 205, 185), (255, 255, 255), eyes="glossy", mouth="wobble", arms="hug")
cat("03_sombong.png", (246, 168, 86), (214, 120, 50), (255, 236, 210), eyes="smug", mouth="smirk",
    arms="wave", stripes=True, extra=sparkles)
cat("04_kaget.png", (60, 56, 62), (30, 28, 32), (110, 104, 112), eyes="shock", mouth="scream", arms="up",
    extra=exclaim)
cat("05_keren.png", (246, 168, 86), (214, 120, 50), (255, 236, 210), eyes="normal", mouth="smirk",
    arms="wave", stripes=True, extra=shades)
(OUT / "set.json").write_text(json.dumps(
    {"label": "Geng Kucing", "mode": "character", "height": 0.8, "side": "alternate"}, indent=1) + "\n")
print("wrote", OUT)
