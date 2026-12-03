"""Customer quick guide: one illustration and a few short lines per step.

The illustrations are drawn here as small vector pictures in the app's own paper
palette (ink, terracotta, sage, butter, taupe), in the same flat, hairline style as
the polaroids on the home screen: no faces, no gradients. A designer can replace any
of them without a new build: put guide/<key>.png or guide/<key>.svg next to the app
(keys: paket, data, bayar, kode, foto, pilih, frame, selesai).
"""

from pathlib import Path

INK = "#1A1918"
TERRA = "#C85A32"
TERRA_DK = "#A8461F"
SAGE = "#9DB3A2"
SAGE_DK = "#2A5C43"
BUTTER = "#E9D9B6"
TAUPE = "#B8AA98"
CARD = "#FDFCFA"
PAPER = "#EFE8DE"
HAIR = 'stroke="#1A1918" stroke-opacity="0.35" stroke-width="1.5"'

# (title, lines) per step. {photo_min} / {frame_min} are filled from the session timer.
STEPS = {
    "paket": ("Pilih paket", [
        "Geser untuk lihat semua paket dan harganya",
        "Ketuk satu paket, lalu tekan LANJUT",
    ]),
    "data": ("Isi data singkat", [
        "Nama dan nomor HP, untuk kirim soft file",
        "Punya kode promo? Masukkan di sini",
    ]),
    "bayar": ("Bayar pakai QRIS", [
        "Scan QR pakai e-wallet atau m-banking",
        "Layar lanjut sendiri setelah pembayaran masuk",
    ]),
    "kode": ("Masukkan kode dari kasir", [
        "Ketik 9 angka dari struk atau pesan kasir",
        "Tekan Lanjut: paket dan jumlah cetak muncul sendiri",
    ]),
    "foto": ("Siap-siap, lalu foto", [
        "Pilih stiker kalau mau, lalu tekan MULAI FOTO",
        "Ikuti hitungan mundur, ganti gaya tiap foto",
        "Belum pas? Tekan Retry sebelum Next",
    ]),
    "foto_remote": ("Foto pakai HP kamu", [
        "Scan QR di layar pakai kamera HP",
        "Masuk ke ruangan, tekan FOTO di HP",
        "Sudah cukup? Tekan SELESAI",
    ]),
    "foto_cont": ("Foto beruntun", [
        "Pilih stiker kalau mau, lalu tekan MULAI FOTO",
        "Masuk ke ruangan: foto jalan sendiri",
        "Ganti gaya tiap foto, pilih yang terbaik nanti",
    ]),
    "pilih": ("Pilih foto favorit", [
        "Ketuk foto sesuai urutan masuk frame",
        "Salah pilih? Tekan Ulang Pilih, lalu Lanjut",
    ]),
    "frame": ("Pilih frame dan hias", [
        "Ketuk desain frame di bagian bawah",
        "Ketuk foto di frame untuk geser atau zoom",
        "Tambah stiker dan filter, lalu LANJUT untuk cetak",
    ]),
    "selesai": ("Ambil hasilnya", [
        "Cetakan keluar dari printer",
        "Scan QR untuk soft file dan video",
        "Simpan kode sesi untuk membuka folder",
    ]),
}

# Steps shown in the full guide, per payment mode.
SEQUENCE = {
    "qris": ["paket", "bayar", "foto", "frame", "selesai"],
    "coupon": ["kode", "foto", "frame", "selesai"],
}
# A screen's step that the full guide shows under another card.
PART_OF = {"data": "bayar", "pilih": "frame", "foto_remote": "foto", "foto_cont": "foto"}

# Fixed module pattern for the little QR pictures (not a real code).
_QR_BITS = [
    "0010110", "1101001", "0110110", "1011010", "0100111", "1110010", "0011101",
]


def _qr(x, y, s):
    """A small QR-like picture: three finder squares plus fixed modules, s px wide."""
    m = s / 21.0
    out = []

    def finder(fx, fy):
        out.append(f'<rect x="{fx:.1f}" y="{fy:.1f}" width="{7*m:.1f}" height="{7*m:.1f}" fill="{INK}"/>')
        out.append(f'<rect x="{fx+m:.1f}" y="{fy+m:.1f}" width="{5*m:.1f}" height="{5*m:.1f}" fill="{CARD}"/>')
        out.append(f'<rect x="{fx+2*m:.1f}" y="{fy+2*m:.1f}" width="{3*m:.1f}" height="{3*m:.1f}" fill="{INK}"/>')

    finder(x, y)
    finder(x + 14 * m, y)
    finder(x, y + 14 * m)
    cells = []
    for r, row in enumerate(_QR_BITS):
        for c, bit in enumerate(row):
            if bit == "1":
                cells.append((8 + c, 1 + r))           # right of the first finder column
                cells.append((1 + r, 8 + c))           # below the first finder row
                cells.append((14 + (c % 7), 8 + r))    # lower right block
                if r < 6:
                    cells.append((8 + (r + c) % 13, 14 + c % 7))
    seen = set()
    for cx, cy in cells:
        if (cx, cy) in seen or (cx < 8 and cy < 8) or (cx > 12 and cy < 8) or (cx < 8 and cy > 12):
            continue
        seen.add((cx, cy))
        out.append(f'<rect x="{x+cx*m:.1f}" y="{y+cy*m:.1f}" width="{m:.1f}" height="{m:.1f}" fill="{INK}"/>')
    return "".join(out)


def _check(cx, cy, r, fill=SAGE_DK):
    return (f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}"/>'
            f'<path d="M{cx-r*0.42:.1f} {cy+r*0.02:.1f} l{r*0.3:.1f} {r*0.3:.1f} l{r*0.58:.1f} {-r*0.62:.1f}" '
            f'fill="none" stroke="{CARD}" stroke-width="{max(3, r*0.18):.1f}" stroke-linecap="round" '
            f'stroke-linejoin="round"/>')


def _bars(x, y, widths, gap=10, h=5, alpha=0.35):
    return "".join(f'<rect x="{x}" y="{y + i*gap}" width="{w}" height="{h}" rx="{h/2}" fill="{INK}" '
                   f'fill-opacity="{alpha}"/>' for i, w in enumerate(widths))


def _blob():
    return f'<circle cx="240" cy="186" r="150" fill="{PAPER}"/>'


def _svg(body):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 480 360" width="480" height="360">'
            + body + '</svg>')


def _paket():
    def card(x, y, w, h, tone, rot, cx, cy):
        return (f'<g transform="rotate({rot} {cx} {cy})">'
                f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="4" fill="{CARD}" {HAIR}/>'
                f'<rect x="{x+12}" y="{y+12}" width="{w-24}" height="{h-58}" fill="{tone}"/>'
                + _bars(x + 12, y + h - 34, [w * 0.32, w * 0.2], gap=11) + '</g>')
    return _svg(_blob()
                + card(74, 92, 136, 178, TAUPE, -7, 142, 181)
                + card(270, 92, 136, 178, SAGE, 6, 338, 181)
                + card(164, 58, 152, 204, TERRA, -1, 240, 160)
                + _check(306, 66, 22)
                + f'<circle cx="286" cy="246" r="34" fill="none" stroke="{INK}" stroke-opacity="0.15" stroke-width="2"/>'
                + f'<circle cx="286" cy="246" r="21" fill="none" stroke="{INK}" stroke-opacity="0.3" stroke-width="2"/>'
                + f'<circle cx="286" cy="246" r="9" fill="{INK}"/>')


def _data():
    body = _blob() + f'<circle cx="372" cy="86" r="42" fill="{BUTTER}"/>'
    body += f'<rect x="110" y="48" width="260" height="268" rx="6" fill="{CARD}" {HAIR}/>'
    body += f'<rect x="132" y="72" width="96" height="9" rx="4.5" fill="{INK}" fill-opacity="0.8"/>'
    for y in (100, 158):
        body += _bars(132, y, [52])
        body += f'<rect x="132" y="{y+12}" width="216" height="32" rx="4" fill="#FAF8F5" {HAIR}/>'
    body += f'<rect x="146" y="124" width="70" height="6" rx="3" fill="{INK}" fill-opacity="0.55"/>'
    body += f'<rect x="146" y="182" width="96" height="6" rx="3" fill="{INK}" fill-opacity="0.55"/>'
    body += f'<rect x="132" y="222" width="18" height="18" rx="3" fill="{TERRA}"/>'
    body += (f'<path d="M136 231 l4 4 l7 -8" fill="none" stroke="{CARD}" stroke-width="2.6" '
             f'stroke-linecap="round" stroke-linejoin="round"/>')
    body += _bars(160, 228, [128])
    body += f'<rect x="132" y="262" width="116" height="32" rx="4" fill="{TERRA}"/>'
    body += f'<rect x="160" y="275" width="46" height="6" rx="3" fill="{CARD}"/>'
    body += (f'<path d="M216 278 h14 m-5 -5 l5 5 l-5 5" fill="none" stroke="{CARD}" stroke-width="2.4" '
             f'stroke-linecap="round" stroke-linejoin="round"/>')
    return _svg(body)


def _bayar():
    body = _blob() + f'<circle cx="318" cy="196" r="96" fill="{BUTTER}"/>'
    body += '<g transform="rotate(-6 225 185)">'
    body += f'<rect x="150" y="38" width="152" height="294" rx="24" fill="{INK}"/>'
    body += f'<rect x="160" y="60" width="132" height="250" rx="12" fill="{CARD}"/>'
    body += f'<rect x="206" y="47" width="40" height="5" rx="2.5" fill="#3A3836"/>'
    body += _bars(196, 82, [60], alpha=0.5, h=6)
    body += _qr(178, 104, 96)
    body += _bars(194, 222, [64], alpha=0.35)
    body += f'<rect x="200" y="240" width="52" height="11" rx="5.5" fill="{TERRA}"/>'
    body += f'<rect x="178" y="270" width="96" height="24" rx="12" fill="none" {HAIR}/>'
    body += '</g>'
    body += _check(330, 118, 26)
    return _svg(body)


def _kode():
    body = _blob()
    # Ticket with side notches and a perforation.
    body += (f'<path d="M86 72 H394 V108 A14 14 0 0 0 394 136 V172 H86 V136 A14 14 0 0 0 86 108 Z" '
             f'fill="{TERRA}"/>')
    body += (f'<line x1="330" y1="80" x2="330" y2="164" stroke="{CARD}" stroke-opacity="0.7" stroke-width="2" '
             f'stroke-dasharray="5 6"/>')
    for g in range(3):
        for i in range(3):
            body += f'<circle cx="{118 + g*70 + i*18}" cy="122" r="6" fill="{CARD}"/>'
    body += f'<rect x="346" y="104" width="30" height="36" rx="3" fill="{CARD}" fill-opacity="0.85"/>'
    # Keypad.
    for r in range(3):
        for c in range(3):
            x, y = 172 + c * 50, 196 + r * 42
            hot = (r, c) == (1, 1)
            body += (f'<rect x="{x}" y="{y}" width="40" height="32" rx="5" '
                     + (f'fill="{INK}"/>' if hot else f'fill="{CARD}" {HAIR}/>'))
    body += f'<circle cx="242" cy="254" r="30" fill="none" stroke="{INK}" stroke-opacity="0.25" stroke-width="2"/>'
    return _svg(body)


def _foto():
    body = _blob()
    body += f'<circle cx="196" cy="186" r="92" fill="none" stroke="#E4DDD3" stroke-width="14"/>'
    body += (f'<path d="M196 94 A92 92 0 1 1 104 186" fill="none" stroke="{TERRA}" stroke-width="14" '
             f'stroke-linecap="round"/>')
    body += f'<rect x="178" y="140" width="40" height="18" rx="5" fill="{INK}"/>'
    body += f'<rect x="146" y="152" width="100" height="72" rx="14" fill="{INK}"/>'
    body += f'<circle cx="196" cy="188" r="25" fill="{CARD}"/>'
    body += f'<circle cx="196" cy="188" r="14" fill="{SAGE}"/>'
    body += f'<circle cx="190" cy="182" r="4" fill="{CARD}"/>'
    body += f'<circle cx="230" cy="166" r="4" fill="{BUTTER}"/>'
    for x1, y1, x2, y2 in ((292, 92, 306, 76), (304, 108, 324, 104), (280, 82, 282, 62)):
        body += (f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{INK}" stroke-width="3.5" '
                 f'stroke-linecap="round"/>')
    # Poses: two done, one to go.
    for i, (tone, rot) in enumerate(((TERRA, -5), (SAGE, 3), (None, -2))):
        x = 316 + i * 44
        y = 216 + (i % 2) * 8
        attrs = (f'fill="{CARD}" {HAIR}' if tone else
                 f'fill="none" stroke="{INK}" stroke-opacity="0.4" stroke-width="1.5" stroke-dasharray="4 4"')
        body += f'<g transform="rotate({rot} {x+24} {y+30})"><rect x="{x}" y="{y}" width="48" height="60" rx="3" {attrs}/>'
        if tone:
            body += f'<rect x="{x+6}" y="{y+6}" width="36" height="36" fill="{tone}"/>'
        body += '</g>'
    return _svg(body)


def _pilih():
    body = _blob()
    tones = [TAUPE, SAGE, TERRA, BUTTER, SAGE, TAUPE]
    for i, tone in enumerate(tones):
        r, c = divmod(i, 3)
        x, y = 72 + c * 116, 74 + r * 100
        picked = i < 4
        op = "1" if picked else "0.35"
        body += (f'<rect x="{x}" y="{y}" width="104" height="80" rx="4" fill="{CARD}" '
                 + (f'stroke="{TERRA}" stroke-width="3"' if picked else HAIR) + f' opacity="{op}"/>')
        body += f'<rect x="{x+7}" y="{y+7}" width="90" height="58" fill="{tone}" opacity="{op}"/>'
        if picked:
            body += f'<circle cx="{x+92}" cy="{y+12}" r="12" fill="{TERRA}"/>'
            for d in range(i + 1):
                body += f'<circle cx="{x+92 - i*2.5 + d*5}" cy="{y+12}" r="1.8" fill="{CARD}"/>'
    body += f'<rect x="150" y="288" width="104" height="34" rx="4" fill="{CARD}" {HAIR}/>'
    body += _bars(176, 302, [52], alpha=0.5, h=6)
    body += f'<rect x="266" y="288" width="104" height="34" rx="4" fill="{TERRA}"/>'
    body += f'<rect x="284" y="302" width="40" height="6" rx="3" fill="{CARD}"/>'
    body += (f'<path d="M334 305 h14 m-5 -5 l5 5 l-5 5" fill="none" stroke="{CARD}" stroke-width="2.4" '
             f'stroke-linecap="round" stroke-linejoin="round"/>')
    return _svg(body)


def _frame():
    body = _blob()
    body += f'<rect x="146" y="38" width="184" height="288" rx="3" fill="{CARD}" {HAIR}/>'
    body += f'<rect x="204" y="52" width="68" height="8" rx="4" fill="{INK}" fill-opacity="0.85"/>'
    slots = [(160, 72, SAGE), (246, 72, TAUPE), (160, 186, TERRA), (246, 186, BUTTER)]
    for x, y, tone in slots:
        body += f'<rect x="{x}" y="{y}" width="72" height="104" fill="{tone}"/>'
    body += _bars(196, 304, [84], alpha=0.3)
    # Move / zoom on the last photo.
    body += f'<rect x="246" y="186" width="72" height="104" fill="none" stroke="{INK}" stroke-width="2.5"/>'
    body += (f'<path d="M262 206 l30 30 M262 206 v12 M262 206 h12 M292 236 v-12 M292 236 h-12" fill="none" '
             f'stroke="{INK}" stroke-width="2.6" stroke-linecap="round"/>')
    body += f'<circle cx="300" cy="266" r="8" fill="{INK}"/>'
    body += f'<circle cx="300" cy="266" r="16" fill="none" stroke="{INK}" stroke-opacity="0.35" stroke-width="2"/>'
    # A sticker on the frame.
    body += ('<path d="M332 66 l6.5 13.2 14.5 2.1 -10.5 10.2 2.5 14.5 -13 -6.8 -13 6.8 2.5 -14.5 '
             f'-10.5 -10.2 14.5 -2.1 z" fill="{TERRA}" stroke="{CARD}" stroke-width="3" stroke-linejoin="round"/>')
    # Frame choices on the right.
    for i, tone in enumerate((CARD, INK, "#E9C9C0")):
        x, y = 364, 120 + i * 74
        sel = i == 0
        body += (f'<rect x="{x}" y="{y}" width="46" height="62" rx="3" fill="{tone}" '
                 + (f'stroke="{TERRA}" stroke-width="3"' if sel else HAIR) + '/>')
        body += f'<rect x="{x+7}" y="{y+8}" width="32" height="40" fill="{CARD if tone == INK else "#FAF8F5"}" fill-opacity="0.9"/>'
    body += _check(410, 120, 11)
    # Swap two photos.
    body += f'<circle cx="112" cy="128" r="26" fill="{INK}"/>'
    body += (f'<path d="M100 120 h22 m-6 -6 l6 6 l-6 6 M124 136 h-22 m6 -6 l-6 6 l6 6" fill="none" '
             f'stroke="{CARD}" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round"/>')
    return _svg(body)


def _selesai():
    body = _blob()
    body += '<g transform="rotate(3 210 250)">'
    body += f'<rect x="142" y="150" width="140" height="184" rx="3" fill="{CARD}" {HAIR}/>'
    for x, y, tone in ((154, 196, SAGE), (214, 196, TERRA), (154, 262, BUTTER), (214, 262, TAUPE)):
        body += f'<rect x="{x}" y="{y}" width="56" height="60" fill="{tone}"/>'
    body += '</g>'
    body += f'<rect x="106" y="96" width="212" height="86" rx="12" fill="{INK}"/>'
    body += f'<rect x="128" y="164" width="168" height="7" rx="3.5" fill="#3A3836"/>'
    body += f'<circle cx="294" cy="120" r="5" fill="{SAGE}"/>'
    body += _bars(128, 116, [70, 44], gap=12, alpha=0.0)
    body += f'<rect x="128" y="114" width="64" height="6" rx="3" fill="{CARD}" fill-opacity="0.25"/>'
    # QR with scan corners.
    body += f'<rect x="336" y="160" width="104" height="104" rx="8" fill="{CARD}" {HAIR}/>'
    body += _qr(348, 172, 80)
    for (x, y, dx, dy) in ((326, 150, 1, 1), (450, 150, -1, 1), (326, 274, 1, -1), (450, 274, -1, -1)):
        body += (f'<path d="M{x} {y + 18*dy} V{y} H{x + 18*dx}" fill="none" stroke="{TERRA}" '
                 f'stroke-width="4" stroke-linecap="round" stroke-linejoin="round"/>')
    body += ('<path d="M98 250 l5 11 11 5 -11 5 -5 11 -5 -11 -11 -5 11 -5 z" '
             f'fill="{BUTTER}" stroke="{INK}" stroke-opacity="0.4" stroke-width="1.2"/>')
    return _svg(body)


def _phone(x, y, w, h, rot=0):
    """Phone body + screen; returns (svg, screen x, y, w, h) without rotation applied."""
    g = f'<g transform="rotate({rot} {x + w/2} {y + h/2})">'
    g += f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{w*0.16:.0f}" fill="{INK}"/>'
    sx, sy, sw, sh = x + w * 0.07, y + h * 0.075, w * 0.86, h * 0.85
    g += f'<rect x="{sx:.1f}" y="{sy:.1f}" width="{sw:.1f}" height="{sh:.1f}" rx="{w*0.08:.0f}" fill="{CARD}"/>'
    return g, sx, sy, sw, sh


def _foto_remote():
    body = _blob()
    # The booth screen with its QR.
    body += f'<rect x="232" y="70" width="190" height="150" rx="10" fill="{INK}"/>'
    body += f'<rect x="244" y="82" width="166" height="126" rx="4" fill="#F3EFEA"/>'
    body += f'<rect x="300" y="220" width="54" height="34" fill="{INK}"/><rect x="280" y="252" width="94" height="10" rx="5" fill="{INK}"/>'
    body += _qr(290, 98, 74)
    # Connection.
    body += (f'<path d="M178 186 C210 200 230 196 262 178" fill="none" stroke="{TERRA}" stroke-width="3" '
             f'stroke-dasharray="6 7" stroke-linecap="round"/>')
    # The guest's phone with the shutter button.
    g, sx, sy, sw, sh = _phone(92, 92, 104, 200, -8)
    body += g
    body += f'<rect x="{sx+14:.0f}" y="{sy+18:.0f}" width="{sw-28:.0f}" height="{sh*0.48:.0f}" rx="4" fill="{SAGE}"/>'
    cx, cy = sx + sw / 2, sy + sh * 0.76
    body += f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="22" fill="none" stroke="{TERRA}" stroke-width="5"/>'
    body += f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="14" fill="{TERRA}"/>'
    body += '</g>'
    return _svg(body)


_DRAW = {"foto_remote": _foto_remote, "foto_cont": _foto, "paket": _paket, "data": _data, "bayar": _bayar, "kode": _kode, "foto": _foto,
         "pilih": _pilih, "frame": _frame, "selesai": _selesai}


def illustration(key, base_dir=None):
    """(kind, data) for step `key`: ("file", path) when guide/<key>.png|svg exists
    next to the app, else ("svg", bytes) of the built-in picture."""
    if base_dir is not None:
        for ext in (".png", ".svg"):
            p = Path(base_dir) / "guide" / f"{key}{ext}"
            if p.is_file():
                return "file", p
    fn = _DRAW.get(key)
    return ("svg", fn().encode("utf-8")) if fn else (None, None)


def step_text(key, photo_min=0, frame_min=0):
    """(title, lines) for a step, with the session time limits mentioned when set."""
    title, lines = STEPS.get(key, (key, []))
    lines = list(lines)
    if key in ("foto", "foto_remote", "foto_cont") and photo_min:
        lines.append(f"Waktu foto {photo_min:g} menit, jam ada di pojok layar")
    if key in ("pilih", "frame") and frame_min:
        lines.append(f"Waktu pilih foto dan frame {frame_min:g} menit")
    return title, lines


# ---- Auto tips: one card of action tiles on the steps where people get stuck ----------
# Shown once per session, before the step, with a short wait before it can be closed.
# At most 4 tiles (working memory holds about four chunks); each tile is one picture
# with its words right under it: a bold verb and one short line.
# (title, numbered, [(icon, label, line), ...]); numbered = the order matters.
TIPS = {
    "ready": ("Sebelum mulai foto", True, [
        ("sticker", "Pilih stiker", "Opsional, di sebelah kanan"),
        ("start", "Tekan MULAI FOTO", "Lalu masuk ke ruangan"),
        ("countdown", "Hitung mundur", "Ganti gaya tiap foto"),
        ("retry", "Belum pas? Retry", "Sebelum tekan Next"),
    ]),
    # Remote HP (capture.remote): the guest shoots from their own phone.
    # {cd} countdown after FOTO, {min} photos the frame needs, {max} most photos.
    "ready_remote": ("Foto pakai HP kamu", True, [
        ("scanqr", "Scan QR di layar", "Pakai kamera HP"),
        ("room", "Masuk ke ruangan", "Bawa HP kamu"),
        ("phoneshutter", "Tekan FOTO di HP", "Hitung mundur {cd} detik"),
        ("phonedone", "Sudah cukup?", "Tekan SELESAI, min. {min} foto"),
    ]),
    # Foto beruntun (capture.mode continuous): every pose back to back, no review.
    # {total} photos, {cd} countdown between them.
    "ready_cont": ("Foto beruntun", True, [
        ("sticker", "Pilih stiker", "Opsional, di sebelah kanan"),
        ("start", "Tekan MULAI FOTO", "Lalu masuk ke ruangan"),
        ("burst", "{total} foto otomatis", "Tiap {cd} detik, tanpa tombol"),
        ("poses", "Ganti gaya tiap foto", "Pilih yang terbaik nanti"),
    ]),
    "pick": ("Pilih foto favorit", True, [
        ("tapnum", "Ketuk foto", "Urutan ketuk = urutan di frame"),
        ("reset", "Salah pilih?", "Tekan Ulang Pilih"),
        ("next", "Tekan Lanjut", "Setelah fotonya cukup"),
    ]),
    "edit": ("Edit sebelum cetak", False, [
        ("swap", "Tukar posisi", "Ketuk 2 foto di kiri"),
        ("zoom", "Zoom & geser", "Ketuk foto di frame"),
        ("addsticker", "Tambah stiker", "Pilih di kanan, geser di frame"),
        ("chooseframe", "Pilih frame", "Di bagian bawah layar"),
    ]),
}
# Which tips a screen's "? Cara pakai" opens instead of its step card.
TIPS_FOR_STEP = {"foto": "ready", "pilih": "pick", "frame": "edit"}


def _tsvg(body):
    return ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 240 180" width="240" height="180">'
            f'<circle cx="120" cy="92" r="80" fill="{PAPER}"/>' + body + '</svg>')


def _tap(cx, cy):
    return (f'<circle cx="{cx}" cy="{cy}" r="27" fill="none" stroke="{INK}" stroke-opacity="0.15" stroke-width="2"/>'
            f'<circle cx="{cx}" cy="{cy}" r="17" fill="none" stroke="{INK}" stroke-opacity="0.32" stroke-width="2"/>'
            f'<circle cx="{cx}" cy="{cy}" r="7.5" fill="{INK}"/>')


def _arrow_btn(x, y, w, h, primary=True):
    fill = TERRA if primary else CARD
    line = CARD if primary else INK
    out = (f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="6" fill="{fill}" '
           + ('' if primary else HAIR) + '/>')
    out += f'<rect x="{x+22}" y="{y+h/2-4}" width="{w*0.42:.0f}" height="8" rx="4" fill="{line}" fill-opacity="{1 if primary else 0.5}"/>'
    if primary:
        ax = x + w - 34
        out += (f'<path d="M{ax} {y+h/2} h16 m-6 -6 l6 6 l-6 6" fill="none" stroke="{line}" stroke-width="3" '
                f'stroke-linecap="round" stroke-linejoin="round"/>')
    return out


def _bow(cx, cy, s=1.0, fill=TERRA):
    return (f'<g transform="translate({cx} {cy}) scale({s})">'
            f'<path d="M0 0 C-14 -16 -30 -12 -28 2 C-26 16 -12 12 0 0 Z" fill="{fill}"/>'
            f'<path d="M0 0 C14 -16 30 -12 28 2 C26 16 12 12 0 0 Z" fill="{fill}"/>'
            f'<path d="M-3 3 L-10 20 M3 3 L10 20" stroke="{fill}" stroke-width="4" stroke-linecap="round"/>'
            f'<circle cx="0" cy="0" r="6" fill="{TERRA_DK}"/></g>')


def _circ_arrow(cx, cy, r, color, ccw=False):
    # Three quarters of a circle with an arrow head.
    # Both end at the side, heading up: the head is a chevron pointing up.
    ex = cx - r if not ccw else cx + r
    d = f"M{cx} {cy-r} A{r} {r} 0 1 {0 if ccw else 1} {ex} {cy}"
    head = f"M{ex-6} {cy+5} L{ex} {cy-1} L{ex+6} {cy+5}"
    return (f'<path d="{d}" fill="none" stroke="{color}" stroke-width="4" stroke-linecap="round"/>'
            f'<path d="{head}" fill="none" stroke="{color}" stroke-width="4" stroke-linecap="round" '
            f'stroke-linejoin="round"/>')


def _icon_sticker():
    b = f'<rect x="66" y="58" width="108" height="86" rx="4" fill="{CARD}" {HAIR}/>'
    b += f'<rect x="74" y="66" width="92" height="70" fill="{SAGE}"/>'
    b += _bow(120, 62, 1.0)
    b += ('<path d="M182 46 l4 9 9 4 -9 4 -4 9 -4 -9 -9 -4 9 -4 z" '
          f'fill="{BUTTER}" stroke="{INK}" stroke-opacity="0.4" stroke-width="1.2"/>')
    return _tsvg(b)


def _icon_start():
    b = f'<rect x="44" y="66" width="152" height="50" rx="6" fill="{TERRA}"/>'
    b += f'<rect x="72" y="87" width="96" height="9" rx="4.5" fill="{CARD}"/>'
    b += _tap(176, 120)
    return _tsvg(b)


def _icon_countdown():
    b = f'<circle cx="120" cy="92" r="52" fill="none" stroke="#E4DDD3" stroke-width="10"/>'
    b += (f'<path d="M120 40 A52 52 0 1 1 68 92" fill="none" stroke="{TERRA}" stroke-width="10" '
          f'stroke-linecap="round"/>')
    b += f'<rect x="110" y="72" width="20" height="10" rx="3" fill="{INK}"/>'
    b += f'<rect x="94" y="78" width="52" height="38" rx="8" fill="{INK}"/>'
    b += f'<circle cx="120" cy="97" r="13" fill="{CARD}"/><circle cx="120" cy="97" r="7" fill="{SAGE}"/>'
    return _tsvg(b)


def _icon_retry():
    b = f'<rect x="58" y="50" width="124" height="88" rx="4" fill="{CARD}" {HAIR}/>'
    b += f'<rect x="66" y="58" width="108" height="72" fill="{TAUPE}"/>'
    b += f'<circle cx="120" cy="94" r="28" fill="{INK}"/>'
    b += _circ_arrow(120, 94, 13, CARD)
    return _tsvg(b)


def _icon_poses():
    b = ""
    for i, (tone, rot) in enumerate(((TERRA, -6), (SAGE, 2), (BUTTER, 7))):
        x = 48 + i * 50
        b += (f'<g transform="rotate({rot} {x+24} 92)"><rect x="{x}" y="58" width="48" height="64" rx="3" '
              f'fill="{CARD}" {HAIR}/><rect x="{x+6}" y="64" width="36" height="40" fill="{tone}"/></g>')
    return _tsvg(b)


def _icon_tapnum():
    b = ""
    for i, (tone, dots) in enumerate(((SAGE, 1), (TERRA, 2))):
        x = 50 + i * 74
        b += (f'<rect x="{x}" y="56" width="66" height="54" rx="3" fill="{CARD}" stroke="{TERRA}" stroke-width="3"/>'
              f'<rect x="{x+5}" y="61" width="56" height="44" fill="{tone}"/>')
        b += f'<circle cx="{x+58}" cy="62" r="11" fill="{TERRA_DK}"/>'
        for d in range(dots):
            b += f'<circle cx="{x+58 - (dots-1)*2.6 + d*5.2:.1f}" cy="62" r="2" fill="{CARD}"/>'
    b += _tap(160, 96)
    return _tsvg(b)


def _icon_reset():
    b = f'<rect x="50" y="70" width="140" height="46" rx="6" fill="{CARD}" {HAIR}/>'
    b += _circ_arrow(80, 93, 12, INK, ccw=True)
    b += f'<rect x="102" y="89" width="68" height="8" rx="4" fill="{INK}" fill-opacity="0.5"/>'
    return _tsvg(b)


def _icon_next():
    return _tsvg(_arrow_btn(50, 70, 140, 46) + _tap(168, 112))


def _icon_swap():
    b = f'<rect x="62" y="56" width="50" height="72" fill="{SAGE}"/>'
    b += f'<rect x="128" y="56" width="50" height="72" fill="{TERRA}"/>'
    b += (f'<path d="M86 48 C96 28 144 28 154 48" fill="none" stroke="{INK}" stroke-width="3.5" stroke-linecap="round"/>'
          f'<path d="M146 44 L154 49 L157 40" fill="none" stroke="{INK}" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>'
          f'<path d="M154 136 C144 156 96 156 86 136" fill="none" stroke="{INK}" stroke-width="3.5" stroke-linecap="round"/>'
          f'<path d="M94 140 L86 135 L83 144" fill="none" stroke="{INK}" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/>')
    return _tsvg(b)


def _icon_zoom():
    b = f'<rect x="84" y="34" width="72" height="112" fill="{BUTTER}"/>'
    b += f'<rect x="84" y="34" width="72" height="112" fill="none" stroke="{INK}" stroke-width="3"/>'
    b += (f'<path d="M98 50 L142 130 M98 50 v14 M98 50 h14 M142 130 v-14 M142 130 h-14" fill="none" '
          f'stroke="{INK}" stroke-width="3" stroke-linecap="round" transform="rotate(-12 120 90)"/>')
    # Move: four little arrows.
    cx, cy = 188, 118
    b += f'<circle cx="{cx}" cy="{cy}" r="22" fill="{INK}"/>'
    for dx, dy in ((0, -1), (0, 1), (-1, 0), (1, 0)):
        x2, y2 = cx + dx * 13, cy + dy * 13
        px, py = -dy, dx
        b += (f'<path d="M{cx} {cy} L{x2} {y2} M{x2 - dx*5 + px*4} {y2 - dy*5 + py*4} L{x2} {y2} '
              f'L{x2 - dx*5 - px*4} {y2 - dy*5 - py*4}" fill="none" stroke="{CARD}" stroke-width="2.6" '
              f'stroke-linecap="round" stroke-linejoin="round"/>')
    return _tsvg(b)


def _icon_addsticker():
    b = f'<rect x="72" y="34" width="84" height="118" rx="3" fill="{CARD}" {HAIR}/>'
    for x, y, tone in ((80, 46, SAGE), (116, 46, TAUPE), (80, 96, TERRA), (116, 96, BUTTER)):
        b += f'<rect x="{x}" y="{y}" width="32" height="46" fill="{tone}"/>'
    b += ('<path d="M150 40 l5 10.2 11.2 1.6 -8.1 7.9 1.9 11.2 -10 -5.3 -10 5.3 1.9 -11.2 -8.1 -7.9 '
          f'11.2 -1.6 z" fill="{TERRA}" stroke="{CARD}" stroke-width="2.5" stroke-linejoin="round"/>')
    b += (f'<path d="M190 132 C196 100 180 78 160 66" fill="none" stroke="{INK}" stroke-opacity="0.5" '
          f'stroke-width="2.5" stroke-dasharray="5 6" stroke-linecap="round"/>')
    b += f'<circle cx="192" cy="138" r="14" fill="{INK}"/>'
    b += (f'<path d="M192 131 v14 M185 138 h14" stroke="{CARD}" stroke-width="3" stroke-linecap="round"/>')
    return _tsvg(b)


def _icon_chooseframe():
    b = ""
    for i, tone in enumerate((CARD, INK, "#E9C9C0")):
        x = 52 + i * 50
        sel = i == 0
        b += (f'<rect x="{x}" y="52" width="42" height="60" rx="3" fill="{tone}" '
              + (f'stroke="{TERRA}" stroke-width="3"' if sel else HAIR) + '/>')
        inner = CARD if tone == INK else "#F3EFEA"
        b += f'<rect x="{x+6}" y="60" width="13" height="18" fill="{inner}"/><rect x="{x+23}" y="60" width="13" height="18" fill="{inner}"/>'
        b += f'<rect x="{x+6}" y="82" width="13" height="18" fill="{inner}"/><rect x="{x+23}" y="82" width="13" height="18" fill="{inner}"/>'
    b += _check(94, 54, 11)
    b += _tap(80, 128)
    return _tsvg(b)


def _icon_scanqr():
    g, sx, sy, sw, sh = _phone(86, 22, 68, 136, -6)
    b = g
    b += _qr(sx + 13, sy + 34, sw - 26)
    for (x, y, dx, dy) in ((sx + 7, sy + 28, 1, 1), (sx + sw - 7, sy + 28, -1, 1),
                           (sx + 7, sy + sw + 14, 1, -1), (sx + sw - 7, sy + sw + 14, -1, -1)):
        b += (f'<path d="M{x:.0f} {y + 10*dy:.0f} V{y:.0f} H{x + 10*dx:.0f}" fill="none" stroke="{TERRA}" '
              f'stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>')
    b += '</g>'
    return _tsvg(b)


def _icon_room():
    # A booth seen from the front: curtain half open, the way in.
    b = f'<rect x="62" y="40" width="116" height="112" fill="#F3EFEA" {HAIR}/>'
    b += f'<rect x="56" y="30" width="128" height="14" rx="3" fill="{INK}"/>'
    b += f'<path d="M62 44 H112 C104 80 104 118 112 152 H62 Z" fill="{TERRA}"/>'
    for x in (74, 88, 100):
        b += f'<path d="M{x} 46 C{x-4} 90 {x-4} 120 {x} 150" fill="none" stroke="{TERRA_DK}" stroke-width="2"/>'
    b += (f'<path d="M196 104 H146 m12 -12 l-12 12 l12 12" fill="none" stroke="{INK}" stroke-width="4" '
          f'stroke-linecap="round" stroke-linejoin="round"/>')
    return _tsvg(b)


def _icon_phoneshutter():
    g, sx, sy, sw, sh = _phone(86, 22, 68, 136, 0)
    b = g
    b += f'<rect x="{sx+8:.0f}" y="{sy+10:.0f}" width="{sw-16:.0f}" height="{sh*0.5:.0f}" rx="3" fill="{SAGE}"/>'
    cx, cy = sx + sw / 2, sy + sh * 0.76
    b += f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="15" fill="none" stroke="{TERRA}" stroke-width="4"/>'
    b += f'<circle cx="{cx:.0f}" cy="{cy:.0f}" r="9" fill="{TERRA}"/>'
    b += '</g>'
    b += _tap(cx + 30, cy + 14)
    return _tsvg(b)


def _icon_phonedone():
    g, sx, sy, sw, sh = _phone(86, 22, 68, 136, 0)
    b = g
    b += f'<rect x="{sx+8:.0f}" y="{sy+10:.0f}" width="{sw-16:.0f}" height="{sh*0.42:.0f}" rx="3" fill="{TAUPE}"/>'
    b += f'<circle cx="{sx + sw/2:.0f}" cy="{sy + sh*0.6:.0f}" r="9" fill="{TERRA}" opacity="0.45"/>'
    by = sy + sh * 0.74
    b += f'<rect x="{sx+7:.0f}" y="{by:.0f}" width="{sw-14:.0f}" height="20" rx="10" fill="{SAGE_DK}"/>'
    b += (f'<path d="M{sx + sw/2 - 7:.0f} {by + 10:.0f} l5 5 l9 -10" fill="none" stroke="{CARD}" stroke-width="3" '
          f'stroke-linecap="round" stroke-linejoin="round"/>')
    b += '</g>'
    b += _tap(sx + sw / 2 + 34, by + 22)
    return _tsvg(b)


def _icon_burst():
    # Photos coming one after another, with the pause between them.
    b = ""
    for i, (tone, rot) in enumerate(((TERRA, -4), (SAGE, 2), (BUTTER, -2))):
        x = 40 + i * 58
        b += (f'<g transform="rotate({rot} {x+22} 96)"><rect x="{x}" y="66" width="44" height="58" rx="3" '
              f'fill="{CARD}" {HAIR}/><rect x="{x+5}" y="71" width="34" height="36" fill="{tone}"/></g>')
    for x in (88, 146):
        b += (f'<path d="M{x} 96 h8 m-4 -4 l4 4 l-4 4" fill="none" stroke="{INK}" stroke-width="2.4" '
              f'stroke-linecap="round" stroke-linejoin="round"/>')
    b += f'<circle cx="212" cy="44" r="16" fill="none" stroke="#E4DDD3" stroke-width="5"/>'
    b += f'<path d="M212 28 A16 16 0 1 1 196 44" fill="none" stroke="{TERRA}" stroke-width="5" stroke-linecap="round"/>'
    return _tsvg(b)


_ICONS = {"scanqr": _icon_scanqr, "room": _icon_room, "phoneshutter": _icon_phoneshutter,
          "phonedone": _icon_phonedone, "burst": _icon_burst, "sticker": _icon_sticker, "start": _icon_start, "countdown": _icon_countdown,
          "retry": _icon_retry, "poses": _icon_poses, "tapnum": _icon_tapnum, "reset": _icon_reset,
          "next": _icon_next, "swap": _icon_swap, "zoom": _icon_zoom, "addsticker": _icon_addsticker,
          "chooseframe": _icon_chooseframe}


def tip_icon(key, base_dir=None):
    """Like illustration(), for a tip tile (guide/tip_<key>.png|svg overrides it)."""
    if base_dir is not None:
        for ext in (".png", ".svg"):
            p = Path(base_dir) / "guide" / f"tip_{key}{ext}"
            if p.is_file():
                return "file", p
    fn = _ICONS.get(key)
    return ("svg", fn().encode("utf-8")) if fn else (None, None)
