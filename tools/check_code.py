"""Checks run by build.bat before building: a method defined twice in one class
(the second silently replaces the first, as happened with _remote_sync).

    python tools\\check_code.py        -> exit 1 and the names, when something is wrong
"""

import ast
import collections
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FILES = ["NeoPhoto.py", "remote_sync.py", "stickers.py", "beauty.py", "fotobareng.py", "looks.py",
         "effects.py", "dnp_status.py", "web_bridge.py", "canon_edsdk.py", "guide.py"]


def main():
    bad = []
    for name in FILES:
        path = ROOT / name
        if not path.exists():
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=name)
        for cls in (n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)):
            defs = [f for f in cls.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
            count = collections.Counter(f.name for f in defs)
            for meth, n in count.items():
                if n > 1:
                    lines = [str(f.lineno) for f in defs if f.name == meth]
                    bad.append(f"{name}: {cls.name}.{meth} defined {n} times (lines {', '.join(lines)})")
    if bad:
        print("CODE CHECK FAILED:\n  " + "\n  ".join(bad))
        sys.exit(1)
    print("code check OK")


if __name__ == "__main__":
    main()
