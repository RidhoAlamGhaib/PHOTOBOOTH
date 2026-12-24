"""Remote content for the booth: frames from a public Google Drive folder, and
helpers for app updates (version compare, hashing, putting a new exe in place).

Frames: one Drive folder shared "Anyone with the link can view". Each sub-folder
is a frame folder (its name = the folder under frames/ on the booth, e.g.
"ST8dup"), holding the frame PNGs. The booth reads it with a Google API key (no
sign-in) and makes frames/<name>/ match it: every PNG compared by name and content,
missing / different ones downloaded, PNGs not on Drive removed from those folders.
Folders that are not on Drive are never touched.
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
SHORTCUT_MIME = "application/vnd.google-apps.shortcut"
GOOGLE_NATIVE = "application/vnd.google-apps."     # Docs, Sheets, ...: no file content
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
                  "fields": "nextPageToken, files(id, name, mimeType, md5Checksum, size, modifiedTime, "
                            "copyRequiresWriterPermission, shortcutDetails)",
                  "pageSize": "1000", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if token:
            params["pageToken"] = token
        data = _get_json(DRIVE_API + "?" + urllib.parse.urlencode(params), timeout)
        for f in data.get("files", []):
            # A shortcut to a folder counts as that folder (sync reads the target).
            sd = f.get("shortcutDetails") or {}
            if f.get("mimeType") == SHORTCUT_MIME and sd.get("targetMimeType") == FOLDER_MIME:
                f = dict(f, id=sd.get("targetId") or f.get("id"), mimeType=FOLDER_MIME)
            out.append(f)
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


class Offline(Exception):
    """No internet / DNS: the whole sync stops (nothing to gain from the next files)."""


def _fetch(url, dest_tmp, timeout):
    with open(dest_tmp, "wb") as f, urllib.request.urlopen(
            urllib.request.Request(url, headers={"User-Agent": "NeoPhoto"}), timeout=timeout) as r:
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)


def _offline(e):
    """True for errors where the PC can't reach Google at all (DNS, no route, refused)."""
    if isinstance(e, urllib.error.HTTPError):
        return False
    reason = getattr(e, "reason", e)
    return isinstance(e, (urllib.error.URLError, OSError)) and isinstance(reason, OSError) and \
        not isinstance(reason, TimeoutError)


def download_public_file(file_id, api_key, dest, timeout=60):
    """Download a public Drive file to dest (written to a temp file, then moved).
    Drive API first; when Google refuses it (403: API-key download limits), the
    public download link of the same file. Raises DownloadRefused / Offline."""
    api_url = f"{DRIVE_API}/{urllib.parse.quote(file_id)}?alt=media&key={urllib.parse.quote(api_key)}"
    alt_url = f"https://drive.usercontent.google.com/download?id={urllib.parse.quote(file_id)}&export=download"
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(dest.parent), suffix=".part")
    os.close(fd)
    try:
        try:
            _fetch(api_url, tmp, timeout)
        except urllib.error.HTTPError as e:
            refused = _refused(e)
            if e.code != 403:
                raise refused from None
            try:
                _fetch(alt_url, tmp, timeout)
            except Exception:
                raise refused from None
            if not _is_png(tmp):          # sign-in / warning page instead of the file
                raise refused from None
            LOG.info(f"[FRAMES] {dest.name}: API refused ({refused.reason or 403}), got it via the download link")
        except Exception as e:
            if _offline(e):
                raise Offline(f"tidak tersambung ke internet ({getattr(e, 'reason', e)})") from None
            raise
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


def _file_kind(path):
    """What a downloaded file really is, from its first bytes."""
    try:
        with open(path, "rb") as f:
            head = f.read(16)
    except OSError:
        return "tidak terbaca"
    for sig, kind in ((b"\xff\xd8\xff", "JPG"), (b"GIF8", "GIF"), (b"%PDF", "PDF"), (b"PK", "ZIP"),
                      (b"8BPS", "PSD Photoshop"), (b"<", "halaman web/HTML"), (b"II*\x00", "TIFF"),
                      (b"MM\x00*", "TIFF"), (b"BM", "BMP")):
        if head.startswith(sig):
            return kind
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "WEBP"
    if head[4:12] in (b"ftypheic", b"ftypheix", b"ftypmif1", b"ftypavif"):
        return "HEIC/AVIF"
    return "jenis lain"


def _list(folder_id, api_key):
    try:
        return list_public_folder(folder_id, api_key)
    except Exception as e:
        if _offline(e):
            raise Offline(f"tidak tersambung ke internet ({getattr(e, 'reason', e)})") from None
        raise


def _md5_file(path):
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def sync_frames(folder_id, api_key, frames_root):
    """Make frames_root/<sub>/ match the Drive folder, every frame every time (not only
    new ones): each PNG on Drive is compared by name and content (MD5 of the file on
    this PC against Drive's), missing or different ones are downloaded, and PNGs in a
    folder that Drive has but that are not on Drive (old frames, renamed files, copies
    put there by hand or from git) are removed after a complete run. Folders that are
    not on Drive are left alone, except the ones synced earlier and now gone.
    Returns {"added", "updated", "removed": n, "folders": [...], "counts":
    {folder: [on Drive, on this PC]}, "duplicates": [...], "errors": [...], "skipped":
    [non-PNG files and folders inside a frame folder, which are not read],
    "stopped": "" or why it stopped early, "listed", "loose_png"}. Stops at once when
    the PC is offline, and after 5 refusals in a row (Google limiting downloads)."""
    frames_root = Path(frames_root).resolve()
    frames_root.mkdir(parents=True, exist_ok=True)
    LOG.info(f"[FRAMES] disimpan di {frames_root}")
    man_path = frames_root / MANIFEST_NAME
    try:
        manifest = json.loads(man_path.read_text(encoding="utf-8"))
    except Exception:
        manifest = {}
    res = {"added": 0, "updated": 0, "removed": 0, "folders": [], "counts": {}, "duplicates": [],
           "errors": [], "stopped": "", "listed": 0, "loose_png": 0, "skipped": [], "changed": []}
    seen = set()            # "folder/file.png" on Drive
    drive_folders = set()
    refused_in_row = 0
    try:
        top = _list(folder_id, api_key)
        res["listed"] = len(top)
        res["loose_png"] = sum(1 for f in top if f.get("mimeType") != FOLDER_MIME
                               and not (f.get("mimeType") or "").startswith(GOOGLE_NATIVE))
        LOG.info(f"[FRAMES] folder {folder_id}: {len(top)} item; sub-folder: "
                 + (", ".join(f.get("name") or "?" for f in top if f.get("mimeType") == FOLDER_MIME)
                    or "-")
                 + (f"; lain: {', '.join(sorted({(f.get('mimeType') or '?').rsplit('.', 1)[-1] for f in top if f.get('mimeType') != FOLDER_MIME}))}"
                    if any(f.get("mimeType") != FOLDER_MIME for f in top) else ""))
        subs = sorted((f for f in top if f.get("mimeType") == FOLDER_MIME),
                      key=lambda f: (f.get("name") or "").lower())
        for sub in subs:
            name = (sub.get("name") or "").strip()
            if not _SAFE_NAME.match(name) or name in (".", "..") or name.startswith("."):
                res["errors"].append(f"nama folder tidak valid: {name!r}")
                continue
            if name.lower() in {d.lower() for d in drive_folders}:
                res["duplicates"].append(f"folder {name} (dua folder bernama sama, yang kedua dilewati)")
                continue
            drive_folders.add(name)
            res["folders"].append(name)
            # One file per name (Windows ignores case): two with the same name -> the newest.
            files = {}
            for f in _list(sub["id"], api_key):
                fname = (f.get("name") or "").strip()
                if f.get("mimeType") == FOLDER_MIME:
                    res["skipped"].append(f"{name}/{fname}/ (folder di dalam folder, isinya tidak dibaca: "
                                          f"pindahkan PNG-nya langsung ke {name}/)")
                    continue
                if (f.get("mimeType") or "").startswith(GOOGLE_NATIVE):
                    res["skipped"].append(f"{name}/{fname} (file Google Docs/Sheets/dll, bukan gambar)")
                    continue
                # The name does not decide: every file is downloaded and its content checked
                # (PNG signature). One without ".png" in its name is saved as <name>.png.
                local = fname if fname.lower().endswith(".png") else fname + ".png"
                if not _SAFE_NAME.match(local):
                    res["errors"].append(f"nama file tidak valid: {name}/{fname!r}")
                    continue
                key = local.lower()
                if key in files:
                    keep = max(files[key][1], f, key=lambda x: x.get("modifiedTime") or "")
                    res["duplicates"].append(f"{name}/{local} (nama dobel, dipakai yang terbaru)")
                    files[key] = (local, keep)
                else:
                    files[key] = (local, f)
            res["counts"][name] = [0, 0]
            for local, f in sorted(files.values(), key=lambda x: x[0].lower()):
                rel = f"{name}/{local}"
                seen.add(rel)
                dest = frames_root / name / local
                md5 = f.get("md5Checksum") or ""
                mark = md5 or f.get("id")
                if manifest.get(rel) == "bad:" + mark:
                    res["skipped"].append(f"{rel} (isinya bukan PNG, dicek ulang kalau filenya berubah)")
                    continue                              # not a PNG; again only when it changes
                res["counts"][name][0] += 1
                try:
                    same = dest.exists() and (_md5_file(dest) == md5 if md5 else manifest.get(rel) == mark)
                except OSError:
                    same = False
                if same:
                    manifest[rel] = mark
                    continue
                if f.get("copyRequiresWriterPermission"):
                    msg = f"{rel}: {_DOWNLOAD_HINTS['cannotDownloadFile']}"
                    res["errors"].append(msg)
                    LOG.warning(f"[FRAMES] {msg}")
                    continue
                try:
                    existed = dest.exists()
                    download_public_file(f["id"], api_key, dest)
                    refused_in_row = 0
                    if not _is_png(dest):
                        kind = _file_kind(dest)
                        dest.unlink(missing_ok=True)
                        manifest[rel] = "bad:" + mark
                        res["counts"][name][0] -= 1
                        raise ValueError(f"isinya bukan PNG ({kind}): simpan ulang sebagai PNG")
                    manifest[rel] = mark
                    res["updated" if existed else "added"] += 1
                    res["changed"].append(rel)
                    LOG.info(f"[FRAMES] {'updated' if existed else 'added'} {rel} -> {dest} "
                             f"({dest.stat().st_size // 1024} KB)")
                except Offline:
                    raise
                except Exception as e:
                    res["errors"].append(f"{rel}: {e}")
                    LOG.warning(f"[FRAMES] {rel}: {e}")
                    if isinstance(e, DownloadRefused):
                        refused_in_row += 1
                        if refused_in_row >= 5:
                            raise Offline("Google menolak 5 frame berturut-turut (batas download), "
                                          "sisanya dicoba lagi di sinkron berikutnya")
    except Offline as e:
        res["stopped"] = str(e)
        LOG.warning(f"[FRAMES] stopped: {e}")
    if not res["stopped"]:
        # Frames to remove: synced earlier and gone from Drive, plus any PNG in a folder
        # Drive has that Drive doesn't (old / renamed frames, copies by hand or git).
        on_drive = {r.lower() for r in seen}
        extra = {r for r in manifest if r.lower() not in on_drive}
        for folder in drive_folders:
            local = frames_root / folder
            if local.is_dir():
                extra |= {f"{folder}/{p.name}" for p in local.glob("*.png")
                          if f"{folder}/{p.name}".lower() not in on_drive}
        for rel in sorted(extra):
            try:
                (frames_root / rel).unlink(missing_ok=True)
                res["removed"] += 1
                LOG.info(f"[FRAMES] removed {rel} (tidak ada di Drive)")
            except OSError as e:
                res["errors"].append(f"{rel}: {e}")
                continue
            manifest.pop(rel, None)
    for folder, counts in res["counts"].items():
        local = frames_root / folder
        counts[1] = len(list(local.glob("*.png"))) if local.is_dir() else 0
        if counts[0] != counts[1]:
            LOG.warning(f"[FRAMES] {folder}: Drive {counts[0]} frame, mesin {counts[1]}")
        else:
            LOG.info(f"[FRAMES] {folder}: {counts[0]} frame")
    for item in res["skipped"]:
        LOG.warning(f"[FRAMES] {item}")
    for d in res["duplicates"]:
        LOG.warning(f"[FRAMES] {d}")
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


# How an update is put in place (Menu Admin > Update Aplikasi), without any script:
#  1. the running NeoPhoto.exe is RENAMED to _update/NeoPhoto.prev-<version>.exe
#     (Windows lets a running exe be renamed, not overwritten or deleted; the
#     PyInstaller one-file launcher and importer only open the file briefly) and
#     the new exe is moved to NeoPhoto.exe;
#  2. the new exe is started from its real place, in a clean environment (see
#     clean_env: a child of a one-file app otherwise thinks it is part of the old
#     app and uses its temp folder, which is deleted when the old app closes);
#  3. it loads everything, writes "ready <version>" to a file and then waits
#     (before the window and the camera exist) for the old app to close;
#  4. the old app sees "ready" with the right version and closes. If the new one
#     crashes, never gets ready or reports another version, it is ended, the old
#     exe is put back and the old app keeps running with the reason on screen.

UPDATE_DIR = "_update"
_UPDATE_ARGS = ("--wait-pid=", "--updated-from=", "--ready-file=")


class UpdateError(Exception):
    """An update step that failed, with a message for the staff (Indonesian)."""


def _user_environment_win():
    """The user's environment as Windows gives it to a program started from
    Explorer (CreateEnvironmentBlock), not this process's modified copy."""
    import ctypes
    from ctypes import wintypes
    k32, adv, uenv = ctypes.windll.kernel32, ctypes.windll.advapi32, ctypes.windll.userenv
    k32.GetCurrentProcess.restype = wintypes.HANDLE
    adv.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    uenv.CreateEnvironmentBlock.argtypes = [ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.BOOL]
    uenv.DestroyEnvironmentBlock.argtypes = [ctypes.c_void_p]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    token = wintypes.HANDLE()
    if not adv.OpenProcessToken(k32.GetCurrentProcess(), 0x0008 | 0x0002, ctypes.byref(token)):
        raise OSError("OpenProcessToken failed")
    block = ctypes.c_void_p()
    try:
        if not uenv.CreateEnvironmentBlock(ctypes.byref(block), token, False):
            raise OSError("CreateEnvironmentBlock failed")
        env, ptr = {}, block.value
        while True:
            entry = ctypes.wstring_at(ptr)
            if not entry:
                break
            ptr += (len(entry) + 1) * ctypes.sizeof(ctypes.c_wchar)
            if entry.startswith("=") or "=" not in entry:
                continue                     # "=C:=C:\..." per-drive entries
            k, v = entry.split("=", 1)
            env[k] = v
        return env
    finally:
        if block.value:
            uenv.DestroyEnvironmentBlock(block)
        k32.CloseHandle(token)


def clean_env():
    """Environment for starting the app again: as if started from Explorer.
    This process's own one carries the old app's PyInstaller state (_PYI_*),
    its temp folder in PATH and Qt paths (QT_PLUGIN_PATH...) pointing into it."""
    import sys
    env = None
    if os.name == "nt":
        try:
            env = _user_environment_win()
        except Exception as e:
            LOG.warning(f"[UPDATE] user environment not available ({e}), cleaning this one")
    if not env:
        mei = str(getattr(sys, "_MEIPASS", "") or "").lower()
        drop = ("QT_PLUGIN_PATH", "QT_QPA_PLATFORM_PLUGIN_PATH", "QML2_IMPORT_PATH", "QTWEBENGINEPROCESS_PATH",
                "QTWEBENGINE_RESOURCES_PATH", "QTWEBENGINE_LOCALES_PATH")
        env = {k: v for k, v in os.environ.items()
               if not k.upper().startswith(("_PYI_", "_MEIPASS")) and k.upper() not in drop}
        if mei:
            for k in list(env):
                if k.upper() == "PATH":
                    env[k] = os.pathsep.join(p for p in env[k].split(os.pathsep)
                                             if p and not p.lower().startswith(mei))
    for k in ("PHOTOBOOTH_CONFIG", "SYSTEMROOT", "SystemRoot"):
        if k in os.environ and k not in env:
            env[k] = os.environ[k]
    env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"    # a new app, not a child of this one
    return env


def _retry(fn, what, tries=12, pause=0.5):
    """Antivirus scans briefly lock a fresh exe: try a few times before giving up."""
    import time
    last = None
    for _ in range(tries):
        try:
            return fn()
        except OSError as e:
            last = e
            time.sleep(pause)
    raise UpdateError(f"{what}: {last}")


def install_exe(app_dir, new_exe, exe_name, old_version):
    """Steps 2-3 without starting anything: running exe -> _update/<name>.prev-<old>.exe,
    new_exe -> <app_dir>/<exe_name>. Returns the prev path (for rollback / going back).
    On failure nothing is left changed."""
    app_dir = Path(app_dir)
    cur = app_dir / exe_name
    upd = app_dir / UPDATE_DIR
    upd.mkdir(parents=True, exist_ok=True)
    safe_ver = re.sub(r"[^0-9A-Za-z._-]", "_", str(old_version or "old"))
    prev = upd / f"{Path(exe_name).stem}.prev-{safe_ver}.exe"
    if prev.exists():
        try:
            prev.unlink()
        except OSError:
            prev = upd / f"{Path(exe_name).stem}.prev-{safe_ver}-{os.getpid()}.exe"
    if not cur.exists():
        raise UpdateError(f"{cur} tidak ditemukan")
    _retry(lambda: os.rename(cur, prev), "NeoPhoto.exe tidak bisa diganti nama")
    try:
        _retry(lambda: os.replace(new_exe, cur), "exe baru tidak bisa dipindah ke tempatnya")
    except UpdateError:
        restore_exe(app_dir, exe_name, prev)
        raise
    LOG.info(f"[UPDATE] {cur.name} replaced; previous version kept as {prev}")
    return prev


def restore_exe(app_dir, exe_name, prev):
    """Put the previous exe back as <exe_name>; the new one is moved aside to
    _update/<name>.failed.exe (a rename works even while it is still closing)."""
    cur = Path(app_dir) / exe_name
    failed = Path(app_dir) / UPDATE_DIR / (Path(exe_name).stem + ".failed.exe")
    try:
        if cur.exists():
            if failed.exists():
                _retry(failed.unlink, "hapus exe gagal lama", tries=4)
            _retry(lambda: os.rename(cur, failed), "pindahkan exe baru yang gagal")
        _retry(lambda: os.rename(prev, cur), "kembalikan exe lama")
        LOG.info(f"[UPDATE] restored the previous exe from {prev}")
    except UpdateError as e:
        LOG.error(f"[UPDATE] could not restore {prev} -> {cur}: {e} (copy it back by hand)")
        raise


def start_updated(exe, wait_pids, old_version, ready_file, keep_args=()):
    """Start the freshly installed exe from its real place, in a clean environment.
    It reports to ready_file once loaded, then waits for wait_pids before opening
    the camera. keep_args: this app's own arguments (e.g. --config=...)."""
    import subprocess
    exe = Path(exe)
    args = [str(exe)] + [a for a in keep_args if not str(a).startswith(_UPDATE_ARGS)] + [
        "--wait-pid=" + ",".join(str(int(p)) for p in wait_pids if p),
        f"--updated-from={old_version}", f"--ready-file={ready_file}"]
    env = clean_env()
    if os.name != "nt":
        try:
            return subprocess.Popen(args, cwd=str(exe.parent), env=env, close_fds=True,
                                    start_new_session=True)
        except OSError as e:
            raise UpdateError(f"exe baru tidak bisa dijalankan ({e})") from None
    flags = subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        # Out of any job object, so it survives the old app closing.
        return subprocess.Popen(args, cwd=str(exe.parent), env=env, close_fds=True,
                                creationflags=flags | 0x01000000)   # CREATE_BREAKAWAY_FROM_JOB
    except OSError:
        try:
            return subprocess.Popen(args, cwd=str(exe.parent), env=env, close_fds=True,
                                    creationflags=flags)
        except OSError as e:
            raise UpdateError(f"exe baru tidak bisa dijalankan ({e})") from None


def wait_ready(proc, ready_file, timeout=240):
    """Wait until the new app wrote "ready <version>" to ready_file; returns the
    version. Raises UpdateError when it ended (crashed) or took too long."""
    import time
    ready_file = Path(ready_file)
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            text = ready_file.read_text(encoding="ascii", errors="replace").strip()
        except OSError:
            text = ""
        if text.startswith("ready"):
            return text[5:].strip()
        code = proc.poll()
        if code is not None:
            raise UpdateError(f"aplikasi baru tertutup saat dibuka (kode keluar {code}, "
                              f"0x{code & 0xFFFFFFFF:08X})")
        time.sleep(0.5)
    raise UpdateError(f"aplikasi baru belum siap setelah {timeout} detik")


def end_process_tree(proc):
    """End a started app and everything it started (a one-file exe is a launcher
    plus its Python process)."""
    import subprocess
    if proc is None:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        elif proc.poll() is None:
            import signal
            os.killpg(proc.pid, signal.SIGKILL)
    except Exception as e:
        LOG.warning(f"[UPDATE] could not end the new app ({e})")
    try:
        proc.wait(10)
    except Exception:
        pass


def _process_name_win(handle):
    import ctypes
    from ctypes import wintypes
    buf = ctypes.create_unicode_buffer(1024)
    size = wintypes.DWORD(len(buf))
    if ctypes.windll.kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
        return Path(buf.value).name
    return ""


def wait_pid(pid, timeout_s, image_stem, terminate=False):
    """Wait until process pid has ended. Only a process whose exe name starts with
    image_stem ("NeoPhoto": also NeoPhoto.prev-*.exe once renamed) is waited for or
    ended; a recycled pid of another program is left alone.
    terminate: end it when it is still running after timeout_s. True when gone."""
    import time
    pid = int(pid)
    if pid <= 0 or pid == os.getpid():
        return True
    if os.name == "nt":
        import ctypes
        k32 = ctypes.windll.kernel32
        SYNCHRONIZE, PROCESS_TERMINATE, QUERY_LIMITED = 0x00100000, 0x0001, 0x1000
        h = k32.OpenProcess(SYNCHRONIZE | QUERY_LIMITED | (PROCESS_TERMINATE if terminate else 0), False, pid)
        if not h:
            return True                     # already gone (or not ours to touch)
        try:
            name = _process_name_win(h)
            if name and not name.lower().startswith(str(image_stem).lower()):
                return True                 # pid reused by another program
            if k32.WaitForSingleObject(h, int(timeout_s * 1000)) == 0:
                return True
            if terminate:
                LOG.warning(f"[UPDATE] old app (pid {pid}) still running after {timeout_s}s, ending it")
                k32.TerminateProcess(h, 1)
                return k32.WaitForSingleObject(h, 10000) == 0
            return False
        finally:
            k32.CloseHandle(h)
    deadline = time.time() + timeout_s
    while time.time() < deadline:
        try:
            os.kill(pid, 0)
        except OSError:
            return True
        time.sleep(0.2)
    if terminate:
        import signal
        try:
            os.kill(pid, signal.SIGKILL)
        except OSError:
            pass
        time.sleep(0.5)
        try:
            os.kill(pid, 0)
        except OSError:
            return True
    return False
