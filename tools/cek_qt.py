"""Why does Qt say 'Could not find the Qt platform plugin "windows"'?

    .venv-build\\Scripts\\python.exe tools\\cek_qt.py        (the Python the exe is built with)
    py tools\\cek_qt.py                                      (the Python NeoPhoto.py runs with)
    py tools\\cek_qt.py C:\\NeoPhoto                         (also check a booth's exe folder)

Prints the Python + PyQt5 in use, where Qt's platforms\\qwindows.dll is (or is not),
Qt paths set in Windows by other programs, then opens a tiny Qt window as a test.
Changes nothing.
"""
import os
import sys
from pathlib import Path


def line(ok, text):
    print(("  OK    " if ok else "  MASALAH ") + text)


def main():
    print(f"Python  {sys.version.split()[0]}  {sys.executable}")
    for k in ("QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "QT_QPA_PLATFORM"):
        v = os.environ.get(k)
        line(not v, f"{k} = {v!r}" + ("  <- diset program lain di Windows; NeoPhoto baru mengabaikannya" if v else ""))
    qt_in_path = [p for p in os.environ.get("PATH", "").split(os.pathsep)
                  if p and any(Path(p, n).exists() for n in ("Qt5Core.dll", "Qt5Gui.dll"))]
    line(not qt_in_path, "Qt lain di PATH: " + (", ".join(qt_in_path) or "tidak ada"))
    try:
        import PyQt5
        from PyQt5.QtCore import PYQT_VERSION_STR, QT_VERSION_STR
    except Exception as e:
        line(False, f"PyQt5 tidak bisa di-import: {e}")
        print("\n  Perbaiki:  python -m pip install --force-reinstall pyqt5 pyqt5-qt5 PyQtWebEngine")
        return 1
    root = Path(PyQt5.__file__).parent
    print(f"PyQt5   {PYQT_VERSION_STR} (Qt {QT_VERSION_STR})  {root}")
    found = sorted(root.glob("Qt*/plugins/platforms/qwindows*.dll")) + sorted(root.glob("Qt*/plugins/platforms/*.so"))
    line(bool(found), "plugin platforms: " + (", ".join(str(f) for f in found) or "TIDAK ADA di " + str(root)))
    for p in [str(root), *map(str, found)]:
        try:
            p.encode("ascii")
        except UnicodeEncodeError:
            line(False, f"path berisi huruf non-ASCII (Qt 5 sering gagal): {p}")
            break
    try:
        from PyQt5.QtWebEngineWidgets import QWebEngineView  # noqa: F401
        line(True, "PyQtWebEngine bisa di-import")
    except Exception as e:
        line(False, f"PyQtWebEngine: {e}")
    for folder in sys.argv[1:]:
        f = Path(folder)
        exe = f / "NeoPhoto.exe"
        line(exe.exists(), f"{exe} " + ("ada" if exe.exists() else "tidak ada"))
        side = f / "platforms" / "qwindows.dll"
        line(side.exists(), f"{side} " + ("ada (cadangan di sebelah exe)" if side.exists() else "tidak ada"))
        logs = sorted((f / "logs").glob("photobooth_*.log"))
        if logs:
            last = [l for l in logs[-1].read_text(encoding="utf-8", errors="replace").splitlines()
                    if "[START]" in l or "[QT]" in l][-6:]
            print(f"  log {logs[-1].name}:")
            for l in last or ["(tidak ada baris [START] / [QT]: exe lama, sebelum versi 2026.12.23)"]:
                print("     " + l)
    if found:
        os.environ["QT_PLUGIN_PATH"] = str(found[0].parent.parent)
        os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(found[0].parent)
    print("\nTes buka jendela Qt (tutup sendiri dalam 1 detik)...")
    sys.stdout.flush()
    from PyQt5.QtCore import QTimer
    from PyQt5.QtWidgets import QApplication, QLabel
    app = QApplication(sys.argv[:1])
    w = QLabel("Qt OK")
    w.show()
    QTimer.singleShot(1000, app.quit)
    app.exec_()
    line(True, "jendela Qt terbuka: PyQt5 di Python ini sehat")
    return 0


if __name__ == "__main__":
    sys.exit(main())
