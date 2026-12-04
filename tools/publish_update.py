"""Publish a new NeoPhoto.exe to the booths (Menu Admin > Update Aplikasi).

Run on your own PC after build.bat, with the same Google login the booths use
(oauth_token.json + client_secret.json from a booth):

    py tools\\publish_update.py --notes "Frame baru, perbaikan QRIS"

It zips dist\\NeoPhoto\\NeoPhoto.exe, uploads it to the app's Drive folder (the one
the booths upload sessions to: gdrive.folder_id in config.json, else the folder
"NEO PHOTO Booth") and writes update.json there. Nothing is public: only that
Google login can read it. Older update zips are deleted (the last 2 are kept).

The version is APP_VERSION in NeoPhoto.py: raise it before building.
"""

import argparse
import datetime
import hashlib
import json
import re
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_FOLDER = "NEO PHOTO Booth"
SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def app_version():
    m = re.search(r'^APP_VERSION\s*=\s*"([^"]+)"', (ROOT / "NeoPhoto.py").read_text(encoding="utf-8-sig"), re.M)
    if not m:
        sys.exit("APP_VERSION not found in NeoPhoto.py")
    return m.group(1)


def drive(client_secret, token_path):
    from google.oauth2.credentials import Credentials
    from google.auth.transport.requests import Request
    from googleapiclient.discovery import build
    if not Path(token_path).exists():
        sys.exit(f"{token_path} not found: copy oauth_token.json from a booth (or log in there first)")
    creds = Credentials.from_authorized_user_file(str(token_path), SCOPES)
    if not creds.valid:
        creds.refresh(Request())
        Path(token_path).write_text(creds.to_json(), encoding="utf-8")
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def app_folder(svc, folder_id):
    if folder_id and folder_id != "PASTE_YOUR_FOLDER_ID_HERE":
        try:
            f = svc.files().get(fileId=folder_id, fields="id, capabilities(canAddChildren)",
                                supportsAllDrives=True).execute()
            if (f.get("capabilities") or {}).get("canAddChildren"):
                return folder_id
        except Exception as e:
            print(f"folder_id {folder_id} not usable ({e}); looking for '{APP_FOLDER}'")
    res = svc.files().list(q=f"name = '{APP_FOLDER}' and mimeType = 'application/vnd.google-apps.folder' "
                             f"and trashed = false", orderBy="createdTime", fields="files(id)").execute()
    files = res.get("files") or []
    if not files:
        sys.exit(f"Folder '{APP_FOLDER}' not found: run one session on a booth first (it makes the folder)")
    return files[0]["id"]


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--exe", default=str(ROOT / "dist" / "NeoPhoto" / "NeoPhoto.exe"))
    ap.add_argument("--version", default=None, help="must equal APP_VERSION in NeoPhoto.py (checked)")
    ap.add_argument("--notes", default="", help="short text shown on the booth before updating")
    ap.add_argument("--config", default=str(ROOT / "config.json"), help="for gdrive.folder_id")
    ap.add_argument("--client-secret", default=str(ROOT / "client_secret.json"))
    ap.add_argument("--token", default=str(ROOT / "oauth_token.json"))
    a = ap.parse_args()

    exe = Path(a.exe)
    if not exe.exists():
        sys.exit(f"{exe} not found: run build.bat first")
    version = app_version()
    if a.version and a.version != version:
        sys.exit(f"--version {a.version} but APP_VERSION in NeoPhoto.py is {version}: the booths compare "
                 f"with the version inside the exe, so set APP_VERSION = \"{a.version}\", run build.bat, "
                 f"then publish again")
    if exe.stat().st_mtime < (ROOT / "NeoPhoto.py").stat().st_mtime:
        sys.exit(f"{exe} is older than NeoPhoto.py: run build.bat first (the exe must carry APP_VERSION {version})")
    folder_id = ""
    try:
        folder_id = (json.loads(Path(a.config).read_text(encoding="utf-8-sig")).get("gdrive") or {}).get("folder_id", "")
    except Exception:
        pass

    from googleapiclient.http import MediaFileUpload, MediaInMemoryUpload
    svc = drive(a.client_secret, a.token)
    parent = app_folder(svc, folder_id)

    name = f"NeoPhoto-{version}.zip"
    tmp = Path(tempfile.mkdtemp()) / name
    with zipfile.ZipFile(tmp, "w", zipfile.ZIP_DEFLATED) as z:
        z.write(exe, "NeoPhoto.exe")
    h = hashlib.sha256()
    with open(tmp, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    size = tmp.stat().st_size
    print(f"uploading {name} ({size / 1e6:.1f} MB) ...")
    req = svc.files().create(body={"name": name, "parents": [parent]},
                             media_body=MediaFileUpload(str(tmp), mimetype="application/zip",
                                                        resumable=True, chunksize=16 * 1024 * 1024),
                             fields="id")
    done = None
    while done is None:
        status, done = req.next_chunk(num_retries=5)
        if status:
            print(f"  {int(status.progress() * 100)}%")
    file_id = done["id"]

    info = {"version": version, "file": name, "file_id": file_id, "sha256": h.hexdigest(),
            "size": size, "notes": a.notes,
            "published_at": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    media = MediaInMemoryUpload(json.dumps(info, indent=1).encode("utf-8"), mimetype="application/json")
    old = svc.files().list(q=f"name = 'update.json' and '{parent}' in parents and trashed = false",
                           fields="files(id)").execute().get("files") or []
    if old:
        svc.files().update(fileId=old[0]["id"], media_body=media).execute()
    else:
        svc.files().create(body={"name": "update.json", "parents": [parent]}, media_body=media,
                           fields="id").execute()

    zips = svc.files().list(q=f"name contains 'NeoPhoto-' and '{parent}' in parents and trashed = false",
                            orderBy="createdTime desc", fields="files(id, name)").execute().get("files") or []
    for f in [z for z in zips if z["name"].endswith(".zip")][2:]:
        svc.files().delete(fileId=f["id"]).execute()
        print(f"deleted old {f['name']}")
    print(f"published {version}: booths see it at the next check (Menu Admin > Update Aplikasi)")


if __name__ == "__main__":
    main()
