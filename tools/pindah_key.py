"""Copy the keys / addresses filled in by hand from an old NeoPhoto.py into the
current one (from git), so updating never means typing them again.

    copy NeoPhoto.py NeoPhoto_lama.py                 (1. keep the filled-in file)
    git checkout origin/claude/zealous-shannon-iwr5sb -- NeoPhoto.py
                                                      (2. take the clean file from git)
    py tools\\pindah_key.py NeoPhoto_lama.py           (3. put the keys back)

Only the names in NAMES are copied; everything else comes from git. The values
are never printed, only which names were copied. Delete NeoPhoto_lama.py after
the exe is built (it holds the keys).
"""

import ast
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TARGET = ROOT / "NeoPhoto.py"

NAMES = [
    "MIDTRANS_SERVER_KEY", "MIDTRANS_IS_PRODUCTION", "MIDTRANS_MERCHANT_ID",
    "BCA_IS_PRODUCTION", "BCA_BASE_URL", "BCA_CLIENT_ID", "BCA_CLIENT_SECRET",
    "BCA_PARTNER_ID", "BCA_CHANNEL_ID", "BCA_MERCHANT_ID", "BCA_TERMINAL_ID",
    "BCA_PRIVATE_KEY_PEM",
    "PRODUCTS_URL", "SESSIONS_URL", "SESSIONS_API_KEY", "BOOTH_SITE_URL",
]


def values(src):
    """name -> (value node, source text of the value) for top-level NAME = value."""
    tree = ast.parse(src)
    out = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name) and node.targets[0].id in NAMES):
            out[node.targets[0].id] = (node.value, ast.get_source_segment(src, node.value))
    return out


def offset(lines, lineno, col):
    """Character offset of (1-based line, 0-based UTF-8 byte column) in the text."""
    line = lines[lineno - 1]
    return sum(len(l) for l in lines[:lineno - 1]) + len(line.encode("utf-8")[:col].decode("utf-8"))


def main():
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    old_path = Path(sys.argv[1])
    old_src = old_path.read_text(encoding="utf-8-sig")
    new_src = TARGET.read_text(encoding="utf-8-sig")
    old, new = values(old_src), values(new_src)
    lines = new_src.splitlines(keepends=True)

    edits, copied, same, missing = [], [], [], []
    for name in NAMES:
        if name not in old:
            continue
        if name not in new:
            missing.append(name)
            continue
        text = old[name][1]
        node = new[name][0]
        if text == new[name][1]:
            same.append(name)
            continue
        start = offset(lines, node.lineno, node.col_offset)
        end = offset(lines, node.end_lineno, node.end_col_offset)
        edits.append((start, end, text))
        copied.append(name)

    out = new_src
    for start, end, text in sorted(edits, reverse=True):
        out = out[:start] + text + out[end:]
    compile(out, str(TARGET), "exec")            # never leave a broken NeoPhoto.py behind
    bom = TARGET.read_bytes().startswith(b"\xef\xbb\xbf")
    TARGET.write_text(out, encoding="utf-8-sig" if bom else "utf-8")

    print(f"Disalin dari {old_path.name}: {', '.join(copied) or '-'}")
    if same:
        print(f"Sudah sama: {', '.join(same)}")
    if missing:
        print(f"Tidak ada lagi di NeoPhoto.py baru (dilewati): {', '.join(missing)}")
    print("Selesai. Hapus file lama setelah build (isinya key).")


if __name__ == "__main__":
    main()
