"""Remote content for the booth: frames from a public Google Drive folder, and
helpers for app updates (version compare, hashing, the swap script).

Frames: one Drive folder shared "Anyone with the link can view". Each sub-folder
is a frame folder (its name = the folder under frames/ on the booth, e.g.
"ST8dup"), holding the frame PNGs. The booth reads it with a Google API key (no
sign-in), downloads new / changed PNGs into frames/<name>/ and removes PNGs it
downloaded earlier that are gone from Drive. PNGs put in frames/ by hand are
never touched.
"""

import hashlib
import json
import logging
import os
import re
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

LOG = logging.getLogger("remote")
DRIVE_API = "https://www.googleapis.com/drive/v3/files"
FOLDER_MIME = "application/vnd.google-apps.folder"
MANIFEST_NAME = ".drive_sync.json"
_SAFE_NAME = re.compile(r"^[^\\/:*?\"<>|\x00-\x1f]{1,120}$")


def _get_json(url, timeout=20):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "NeoPhoto"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def list_public_folder(folder_id, api_key, timeout=20):
    """Children of a public Drive folder: [{"id", "name", "mimeType", "md5Checksum", "size"}]."""
    out, token = [], None
    while True:
        params = {"q": f"'{folder_id}' in parents and trashed = false", "key": api_key,
                  "fields": "nextPageToken, files(id, name, mimeType, md5Checksum, size, "
                            "copyRequiresWriterPermission)",
                  "pageSize": "1000", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if token:
            params["pageToken"] = token
        data = _get_json(DRIVE_API + "?" + urllib.parse.urlencode(params), timeout)
        out.extend(data.get("files", []))
        token = data.get("nextPageToken")
        if not token:
            return out


# Google's reason for a refused download -> what to change in Drive.
_DOWNLOAD_HINTS = {
    "cannotDownloadFile": "download dimatikan untuk file ini. Di Drive: klik kanan file > Bagikan > "
                          "ikon gerigi > centang 'Pelihat dan pemberi komentar dapat melihat opsi "
                          "untuk mendownload'",
    "insufficientFilePermissions": "file ini tidak ikut terbuka untuk publik. Di Drive: klik kanan "
                                   "file > Bagikan > Akses umum > 'Siapa saja yang memiliki link'",
    "downloadQuotaExceeded": "batas download Google untuk file ini sedang habis, dicoba lagi nanti",
    "rateLimitExceeded": "terlalu banyak permintaan ke Google, dicoba lagi nanti",
    "userRateLimitExceeded": "terlalu banyak permintaan ke Google, dicoba lagi nanti",
    "forbidden": "Google menolak download file ini (cek berbagi file di Drive)",
}


class DownloadRefused(Exception):
    """A download Google refused, with its reason and a hint for Drive."""

    def __init__(self, status, reason, message):
        self.status, self.reason = status, reason
        hint = _DOWNLOAD_HINTS.get(reason, "")
        super().__init__(f"HTTP {status} {reason or ''}: {hint or message}".strip())


def _refused(e):
    """urllib HTTPError -> DownloadRefused carrying Google's error reason."""
    reason, message = "", str(e)
    try:
        err = json.loads(e.read().decode("utf-8", "replace")).get("error") or {}
        message = err.get("message") or message
        reason = ((err.get("errors") or [{}])[0] or {}).get("reason") or ""
    except Exception:
        pass
    return DownloadRefused(e.code, reason, message)


def download_public_file(file_id, api_key, dest, timeout=60):
    """Download a public Drive file to dest (written to a temp file, then moved)."""
    url = f"{DRIVE_API}/{urllib.parse.quote(file_id)}?alt=media&key={urllib.parse.quote(api_key)}"
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(dest.parent), suffix=".part")
    try:
        try:
            with os.fdopen(fd, "wb") as f, urllib.request.urlopen(
                    urllib.request.Request(url, headers={"User-Agent": "NeoPhoto"}), timeout=timeout) as r:
                while True:
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    f.write(chunk)
        except urllib.error.HTTPError as e:
            raise _refused(e) from None
        os.replace(tmp, dest)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _is_png(path):
    try:
        with open(path, "rb") as f:
            return f.read(8) == b"\x89PNG\r\n\x1a\n"
    except OSError:
        return False


def sync_frames(folder_id, api_key, frames_root):
    """Bring frames_root/<sub>/ up to date with the Drive folder.
    Returns {"added": n, "updated": n, "removed": n, "folders": [...], "errors": [...]}."""
    frames_root = Path(frames_root)
    frames_root.mkdir(parents=True, exist_ok=True)
    man_path = frames_root / MANIFEST_NAME
    try:
        manifest = json.loads(man_path.read_text(encoding="utf-8"))
    except Exception:
        manifest = {}
    res = {"added": 0, "updated": 0, "removed": 0, "folders": [], "errors": []}
    seen = set()
    for sub in list_public_folder(folder_id, api_key):
        if sub.get("mimeType") != FOLDER_MIME:
            continue
        name = (sub.get("name") or "").strip()
        if not _SAFE_NAME.match(name) or name in (".", ".."):
            res["errors"].append(f"nama folder tidak valid: {name!r}")
            continue
        res["folders"].append(name)
        for f in list_public_folder(sub["id"], api_key):
            fname = (f.get("name") or "").strip()
            if f.get("mimeType") == FOLDER_MIME or not fname.lower().endswith(".png"):
                continue
            if not _SAFE_NAME.match(fname):
                res["errors"].append(f"nama file tidak valid: {name}/{fname!r}")
                continue
            rel = f"{name}/{fname}"
            seen.add(rel)
            dest = frames_root / name / fname
            md5 = f.get("md5Checksum") or f.get("id")
            if (dest.exists() and manifest.get(rel) == md5) or manifest.get(rel) == "bad:" + md5:
                continue
            if f.get("copyRequiresWriterPermission"):
                msg = f"{rel}: {_DOWNLOAD_HINTS['cannotDownloadFile']}"
                res["errors"].append(msg)
                LOG.warning(f"[FRAMES] {msg}")
                continue
            try:
                existed = dest.exists()
                download_public_file(f["id"], api_key, dest)
                if not _is_png(dest):
                    dest.unlink(missing_ok=True)
                    manifest[rel] = "bad:" + md5          # not again until the file changes
                    raise ValueError("bukan file PNG")
                manifest[rel] = md5
                res["updated" if existed else "added"] += 1
                LOG.info(f"[FRAMES] {'updated' if existed else 'added'} {rel}")
            except Exception as e:
                res["errors"].append(f"{rel}: {e}")
                LOG.warning(f"[FRAMES] {rel}: {e}")
    for rel in [r for r in manifest if r not in seen]:
        try:
            (frames_root / rel).unlink(missing_ok=True)
            res["removed"] += 1
            LOG.info(f"[FRAMES] removed {rel} (gone from Drive)")
        except OSError as e:
            res["errors"].append(f"{rel}: {e}")
            continue
        manifest.pop(rel, None)
    tmp = man_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, man_path)
    return res


# ---------------------------------------------------------------- app updates

def version_tuple(v):
    """'2026.12.2' -> (2026, 12, 2); anything odd sorts lowest."""
    try:
        return tuple(int(x) for x in str(v).strip().lstrip("vV").split("."))
    except ValueError:
        return (0,)


def is_newer(remote, local):
    return version_tuple(remote) > version_tuple(local)


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_swap_script(app_dir, new_exe, pids, exe_name="NeoPhoto.exe", version=""):
    """A .bat that waits for the running app to end (pids: the app and, for a
    one-file exe, its launcher), keeps the old exe as _update/<name>.prev.exe,
    puts the new one in place and starts it. Every step goes to
    _update/update.log; _update/result.txt says "ok <version>" or why it failed.

    Runs without a console (detached), so it waits with ping: "timeout" quits
    at once there. The exe is replaced in a retry loop, because Windows keeps
    it locked for a few seconds after the app closes (the one-file launcher
    deletes its temp folder first). A process still there after ~25 s is
    ended with taskkill (not /T: that would end this script too). Returns the .bat path."""
    app_dir = Path(app_dir)
    upd = app_dir / "_update"
    bat = upd / "apply_update.bat"
    upd.mkdir(parents=True, exist_ok=True)
    exe = app_dir / exe_name
    prev = upd / (Path(exe_name).stem + ".prev.exe")
    log = upd / "update.log"
    result = upd / "result.txt"
    if isinstance(pids, int):
        pids = [pids]
    pids = [int(p) for p in pids if p]
    sleep = "ping -n 2 127.0.0.1 >nul"
    lines = [
        "@echo off",
        "setlocal EnableDelayedExpansion",
        f'cd /d "{app_dir}"',
        f'set "LOG={log}"',
        f'echo.>> "%LOG%"',
        f'echo [%date% %time%] update to {version or "?"}: waiting for the app to close>> "%LOG%"',
        f'del /q "{result}" 2>nul',
    ]
    for pid in pids:
        lines += [
            "set /a n=0",
            f":wait{pid}",
            f'tasklist /FI "PID eq {pid}" /NH 2>nul | find " {pid} " >nul || goto gone{pid}',
            "set /a n+=1",
            f'if !n! GEQ 25 (echo [%time%] pid {pid} still running, ending it>> "%LOG%" '
            f'& taskkill /F /PID {pid} >nul 2>&1)',
            f"if !n! GEQ 40 goto gone{pid}",
            sleep,
            f"goto wait{pid}",
            f":gone{pid}",
        ]
    lines += [
        f'copy /Y "{exe}" "{prev}" >nul 2>&1',
        "set /a n=0",
        ":swap",
        f'copy /Y "{new_exe}" "{exe}" >nul 2>&1 && goto swapped',
        "set /a n+=1",
        'if !n! GEQ 60 goto failed',
        sleep,
        "goto swap",
        ":swapped",
        f'echo [%date% %time%] NeoPhoto.exe replaced after !n! retries>> "%LOG%"',
        f'> "{result}" echo ok {version}',
        "goto start",
        ":failed",
        f'echo [%date% %time%] update gagal: NeoPhoto.exe masih dikunci, versi lama dipakai lagi>> "%LOG%"',
        f'> "{result}" echo gagal: NeoPhoto.exe masih dikunci (antivirus / aplikasi belum tertutup)',
        ":start",
        sleep,
        f'start "" "{exe}"',
        f'echo [%date% %time%] started NeoPhoto.exe>> "%LOG%"',
        "endlocal",
    ]
    bat.write_text("\r\n".join(lines) + "\r\n", encoding="ascii", errors="replace")
    return bat


def read_update_result(app_dir):
    """Result of the last update ("ok <version>" / "gagal: ...") once, then
    the file is removed. "" when there was no update."""
    path = Path(app_dir) / "_update" / "result.txt"
    try:
        text = path.read_text(encoding="ascii", errors="replace").strip()
        path.unlink()
        return text
    except OSError:
        return ""
