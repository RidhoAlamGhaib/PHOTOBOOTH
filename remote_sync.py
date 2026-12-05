"""Remote content for the booth: frames from a public Google Drive folder, and
helpers for app updates (version compare, hashing, putting a new exe in place).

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


def _list(folder_id, api_key):
    try:
        return list_public_folder(folder_id, api_key)
    except Exception as e:
        if _offline(e):
            raise Offline(f"tidak tersambung ke internet ({getattr(e, 'reason', e)})") from None
        raise


def sync_frames(folder_id, api_key, frames_root):
    """Bring frames_root/<sub>/ up to date with the Drive folder.
    Returns {"added": n, "updated": n, "removed": n, "folders": [...], "errors": [...],
    "stopped": "" or why the run stopped early}. Stops at once when the PC is
    offline, and after 5 refusals in a row (Google limiting downloads); frames
    gone from Drive are removed only after a complete run."""
    frames_root = Path(frames_root)
    frames_root.mkdir(parents=True, exist_ok=True)
    man_path = frames_root / MANIFEST_NAME
    try:
        manifest = json.loads(man_path.read_text(encoding="utf-8"))
    except Exception:
        manifest = {}
    res = {"added": 0, "updated": 0, "removed": 0, "folders": [], "errors": [], "stopped": ""}
    seen = set()
    refused_in_row = 0
    try:
        for sub in _list(folder_id, api_key):
            if sub.get("mimeType") != FOLDER_MIME:
                continue
            name = (sub.get("name") or "").strip()
            if not _SAFE_NAME.match(name) or name in (".", ".."):
                res["errors"].append(f"nama folder tidak valid: {name!r}")
                continue
            res["folders"].append(name)
            for f in _list(sub["id"], api_key):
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
                    refused_in_row = 0
                    if not _is_png(dest):
                        dest.unlink(missing_ok=True)
                        manifest[rel] = "bad:" + md5          # not again until the file changes
                        raise ValueError("bukan file PNG")
                    manifest[rel] = md5
                    res["updated" if existed else "added"] += 1
                    LOG.info(f"[FRAMES] {'updated' if existed else 'added'} {rel}")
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


# How an update is put in place (Menu Admin > Update Aplikasi), without any script:
#  1. the new exe is run once with --print-version=<file>: it must start and report
#     the version update.json announces (a broken file or a wrong build stops here);
#  2. the running NeoPhoto.exe is RENAMED to _update/NeoPhoto.prev-<version>.exe.
#     Windows lets a running exe be renamed (not overwritten or deleted), and the
#     one-file launcher does not keep the file open;
#  3. the new exe is moved to NeoPhoto.exe and started with --wait-pid=<old pids>:
#     it waits (before opening the camera) until the old app has closed;
#  4. the old app closes. Any failure in 1-3 puts everything back and the old app
#     keeps running, with the reason on screen and in the log.

UPDATE_DIR = "_update"


class UpdateError(Exception):
    """An update step that failed, with a message for the staff (Indonesian)."""


def exe_version(exe, timeout=240):
    """Start exe with --print-version and return the version it reports.
    Proves the downloaded build runs on this PC before anything is replaced."""
    import subprocess
    exe = Path(exe)
    fd, out = tempfile.mkstemp(prefix="neophoto-version-", suffix=".txt")
    os.close(fd)
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            proc = subprocess.Popen([str(exe), f"--print-version={out}"], cwd=str(exe.parent),
                                    creationflags=flags, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except OSError as e:
            raise UpdateError(f"file update tidak bisa dijalankan ({e})") from None
        try:
            code = proc.wait(timeout)
        except subprocess.TimeoutExpired:
            # A one-file exe is a launcher plus a child: end the whole tree.
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], creationflags=flags,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            proc.kill()
            raise UpdateError(f"file update tidak selesai dicek dalam {timeout} detik "
                              f"(build lama tanpa --print-version?)") from None
        version = Path(out).read_text(encoding="ascii", errors="replace").strip()
        if not version:
            raise UpdateError(f"file update tidak bisa dijalankan (kode keluar {code})")
        return version
    finally:
        try:
            os.remove(out)
        except OSError:
            pass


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
    """Put the previous exe back as <exe_name> (the new one, if any, is removed)."""
    cur = Path(app_dir) / exe_name
    try:
        if cur.exists():
            cur.unlink()
        os.rename(prev, cur)
        LOG.info(f"[UPDATE] restored the previous exe from {prev}")
    except OSError as e:
        LOG.error(f"[UPDATE] could not restore {prev} -> {cur}: {e} (copy it back by hand)")


def start_updated(exe, wait_pids, old_version):
    """Start the freshly installed exe; it waits for wait_pids before opening the camera."""
    import subprocess
    exe = Path(exe)
    args = [str(exe), "--wait-pid=" + ",".join(str(int(p)) for p in wait_pids if p),
            f"--updated-from={old_version}"]
    if os.name != "nt":
        try:
            return subprocess.Popen(args, cwd=str(exe.parent), close_fds=True, start_new_session=True)
        except OSError as e:
            raise UpdateError(f"exe baru tidak bisa dijalankan ({e})") from None
    flags = subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        # Out of any job object, so it survives the old app closing.
        return subprocess.Popen(args, cwd=str(exe.parent), close_fds=True,
                                creationflags=flags | 0x01000000)   # CREATE_BREAKAWAY_FROM_JOB
    except OSError:
        try:
            return subprocess.Popen(args, cwd=str(exe.parent), close_fds=True, creationflags=flags)
        except OSError as e:
            raise UpdateError(f"exe baru tidak bisa dijalankan ({e})") from None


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
