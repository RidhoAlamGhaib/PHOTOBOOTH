# Building NeoPhoto.exe

How to turn `NeoPhoto.py` into a Windows app folder you can copy to the booth PC.
Uses **PyInstaller** (one-file exe). `build.bat` does everything below in one go; this page explains it.

---

## 1. Before you start

- **64-bit Python.** The bundled Canon `EDSDK\Dll\EDSDK.dll` is x64, so the exe must be 64-bit too.
  Check: `py -c "import struct; print(struct.calcsize('P') * 8)"` → must print `64`.
- **Python 3.12 is required** (64-bit), for building and for running from source. `build.bat` stops
  when `.venv-build` is another version.
  - Why: on Windows, Qt itself (`PyQt5-Qt5`, `PyQtWebEngine-Qt5`) only exists as **5.15.2**. Left
    unpinned, pip pairs it with the newest bindings (PyQt5 5.15.13, PyQtWebEngine 5.15.8), the mix
    found on the new PC that crashed in QtWebEngine. The set pinned below matches Qt 5.15.2
    (PyQt5 5.15.11, PyQtWebEngine 5.15.7, PyQt5-sip 12.15.0); PyQt5-sip 12.15.0 has Windows files
    up to Python 3.12 only, so 3.13 / 3.14 / 3.15 can't install this set.
  - Get it: `py install 3.12` (Python Install Manager) or the "Windows installer (64-bit)" of the
    latest 3.12.x from python.org. Check: `py -3.12 --version`.
  - The default `py` version does not matter: the venv below is made with `py -3.12` and
    `build.bat` always uses `.venv-build\Scripts\python.exe`.
- Build on Windows (same OS family as the booth PC). PyInstaller can't cross-compile.

**Every booth PC (new or reinstalled), once:**

| Do | Why |
|---|---|
| Install the **Microsoft Visual C++ 2015-2022 Redistributable (x64)** (`vc_redist.x64.exe` from Microsoft) | Canon EDSDK and Qt's `qwindows.dll` need it. Without it: `DLL load failed` for EDSDK, or `Could not find the Qt platform plugin "windows"`. |
| Windows Security → App & browser control → **Smart App Control: Off** (Windows 11) | Clean Windows 11 installs often have it on. It blocks unsigned files such as the DLLs the exe unpacks to `%TEMP%\_MEIxxxx` at every start. On many Windows 11 versions it can only be turned back on by resetting Windows, which is fine for a booth. |
| Windows Security → Virus & threat protection → Exclusions: the `NeoPhoto` folder and `%TEMP%` | Defender sometimes removes PyInstaller files (false positive). |
| A Windows account whose name has only plain letters (e.g. `booth`) | The exe unpacks to `C:\Users\<name>\AppData\Local\Temp`; Qt 5 often cannot load plugins from a folder with accented / non-Latin letters. Spaces are fine. |
| Copy the **whole** `dist\NeoPhoto` folder to `C:\NeoPhoto` (not only `NeoPhoto.exe`) | It holds `platforms\` (Qt fallback), `frames\`, `models\`, `CyStat64.dll`, `config.json`... (step 4). |
| DNP driver + Canon camera connected, then start `NeoPhoto.exe` | Printer status and camera are read at start. |

## 2. Make a clean build environment

A fresh venv keeps the exe small and proves every dependency is really installed.
From the `photobooth` folder:

```bat
py -3.12 -m venv .venv-build
.venv-build\Scripts\activate
python --version
python -m pip install --upgrade pip
pip install PyQt5==5.15.11 PyQt5-Qt5==5.15.2 PyQt5-sip==12.15.0 PyQtWebEngine==5.15.7 PyQtWebEngine-Qt5==5.15.2
pip install pyinstaller opencv-python numpy pillow qrcode google-api-python-client google-auth google-auth-oauthlib pywin32 truststore certifi
pip install mediapipe
pip install cryptography
```

`python --version` must say **3.12.x**. An old `.venv-build` made with another Python: delete the
folder (`rmdir /s /q .venv-build`) and run the lines above again. Keep the Qt line as it is (pinned
versions, see step 1); don't let pip upgrade it.

`cryptography` is only for the tools (`tools\bca_test.py`, `tools\make_bca_key.py`); the app works without it.

`pyqt5` installs Qt itself as `pyqt5-qt5` (with `plugins\platforms\qwindows.dll`). If that install was
cut off, the exe stops with `Could not find the Qt platform plugin "windows"`; `build.bat` checks for
the DLL and shows the repair line:
`.venv-build\Scripts\python.exe -m pip install --force-reinstall PyQt5==5.15.11 PyQt5-Qt5==5.15.2 PyQt5-sip==12.15.0 PyQtWebEngine==5.15.7 PyQtWebEngine-Qt5==5.15.2`.

`mediapipe`: any recent version (0.10.x or 1.x, every Python 3 version). Install it **inside** `.venv-build` (after `activate`, or `.venv-build\Scripts\python.exe -m pip install mediapipe`), not with `py -m pip`. The face model `models\face_landmarker.task` is in the repo and goes into the exe. mediapipe also installs `opencv-contrib-python`; that is fine (same `cv2`, more modules). If `import cv2` breaks after it, run `pip uninstall -y opencv-python opencv-contrib-python` then `pip install opencv-contrib-python`.

What each one is for:

| Package | Used by |
|---|---|
| `pyqt5` | the whole UI |
| `opencv-python`, `numpy` | camera frames, filters, beautify, video |
| `mediapipe` | beauty (478 face points: skin smoothing, eyes, teeth, slim). Without it the app still runs, beauty is just off and the Beauty button is hidden. Adds ~60 MB to the exe. |
| `pillow` | frame compositing, stamping, printing |
| `qrcode` | QR on the print + done screen |
| `google-api-python-client`, `google-auth`, `google-auth-oauthlib` | Drive upload |
| `pywin32` | printing (`win32print`, `win32ui`) |
| `PyQtWebEngine` | hidden browser that talks to the website (`BOOTH_SITE_URL`), so the hosting's anti-bot check lets the booth through. Adds ~100 MB to the exe. |
| `truststore`, `certifi` | HTTPS to Midtrans / your website trusts the same certificates as Windows. Without it: `CERTIFICATE_VERIFY_FAILED ... self-signed certificate in certificate chain` |

Check that the app runs from this venv **before** building:

```bat
python NeoPhoto.py
```

## 3. Build

Run from the `photobooth` folder with the venv active:

```bat
pyinstaller --noconfirm --onefile --clean --windowed --noupx --name NeoPhoto ^
  --add-data "EDSDK\Dll;EDSDK\Dll" ^
  --add-data "stickers;stickers" --add-data "foto_bareng;foto_bareng" --add-data "models;models" ^
  --hidden-import canon_edsdk --hidden-import effects --hidden-import stickers --hidden-import fotobareng ^
  --hidden-import remote_sync --hidden-import guide --hidden-import PyQt5.QtSvg --hidden-import beauty --hidden-import looks --hidden-import dnp_status ^
  --hidden-import web_bridge --hidden-import PyQt5.QtWebEngineWidgets ^
  --hidden-import win32print --hidden-import win32ui --hidden-import win32con ^
  --hidden-import qrcode --hidden-import truststore --hidden-import certifi ^
  --hidden-import google.oauth2.credentials --hidden-import google_auth_oauthlib.flow ^
  --hidden-import google.auth.transport.requests ^
  --hidden-import googleapiclient.discovery --hidden-import googleapiclient.http ^
  --hidden-import mediapipe --collect-data mediapipe --collect-binaries mediapipe ^
  --collect-data googleapiclient --collect-data certifi ^
  --exclude-module tkinter ^
  NeoPhoto.py
```

This is the same command as in `build.bat`. When a new `.py` module is added to the app, add a
`--hidden-import` for it in **both** places.

Camera-only test exe (keeps the console so you can read its output):

```bat
pyinstaller --noconfirm --onefile --clean --add-data "EDSDK\Dll;EDSDK\Dll" test_canon.py
```

Why each flag:

| Flag | Reason |
|---|---|
| `--windowed` | No black console window behind the booth UI. Output goes to `logs\` instead. |
| `--noupx` | Never compress the DLLs with UPX (if UPX is installed PyInstaller uses it by itself): UPX breaks Qt's `qwindows.dll` and the exe stops with "Could not find the Qt platform plugin windows". |
| `--add-data "EDSDK\Dll;EDSDK\Dll"` | Ships the 64-bit Canon DLLs inside the exe. Optional: without it, put `EDSDK.dll` + `EdsImage.dll` next to the exe (or in an `EDSDK\Dll` folder next to it) instead. |
| `--hidden-import canon_edsdk` | It's imported lazily (only when `camera.source = "canon"`), so force it into the bundle. |
| `--hidden-import stickers / fotobareng / remote_sync / beauty / looks` | The app's own modules: stickers, foto bareng, frames / products / updates from Drive, beauty, film looks. |
| `--hidden-import guide --hidden-import PyQt5.QtSvg` | Customer quick guide (step cards and their vector pictures). |
| `--add-data stickers / foto_bareng / models` | Built-in sticker pack, "Geng Kucing" set and face model inside the exe (fallback when the folders are missing). |
| `--collect-data mediapipe --collect-binaries mediapipe` | Beauty and face points; without it beauty is off in the exe. |
| `--hidden-import win32*` | The printing modules are imported inside functions. |
| `--collect-data googleapiclient` | The Drive client needs its bundled API discovery files. Without this, upload fails with `UnknownApiNameOrVersion: drive v3`. |
| `--exclude-module tkinter` | Not used; smaller build. |

Optional: add `--icon app.ico` for a custom exe icon.

Output with `--onefile`: a single `dist\NeoPhoto.exe`. Put it in its own folder on the booth PC
(e.g. `C:\NeoPhoto\`) together with the runtime files from step 4.
Without `--onefile` you get `dist\NeoPhoto\NeoPhoto.exe` + an `_internal\` folder; ship that whole folder.

> `--onefile` trade-off: the exe unpacks itself to a temp `_MEIxxxx` folder on every launch, so it
> starts a few seconds slower. Leave out `--onefile` if start-up time matters on the kiosk.

**Where the app looks for `EDSDK.dll`** (first hit wins; inside each it tries `EDSDK\Dll`,
`EDSDK_64\Dll`, then the folder itself):
1. `EDSDK_DLL_DIR` environment variable, if set
2. the folder holding the `.exe`
3. the bundled files (`_internal\`, or the `_MEIxxxx` temp folder for `--onefile`)
4. the working directory

`camera.edsdk_dll_dir` in `config.json` overrides all of this. A relative path there is taken from
the exe's folder. If nothing is found, the error lists every folder it searched.

**Where the app looks for Qt's `platforms\qwindows.dll`** (first hit wins): the bundle
(`_MEIxxxx\PyQt5\Qt5\plugins`), then a `platforms\` folder next to the exe (`build.bat` copies one
there). A `QT_PLUGIN_PATH` / `QT_QPA_PLATFORM_PLUGIN_PATH` set in Windows by another program's Qt is
ignored. If the DLL is found but cannot load, the log says why (`[QT] Windows cannot load ...`,
missing Visual C++ runtime, non-ASCII folder); if it is nowhere, `[QT] ... not found in: ...`.

## 4. Copy the runtime files next to the exe

When frozen, the app reads and writes everything **next to `NeoPhoto.exe`**, not inside the bundle.
Copy these after building (`build.bat` does it). For `--onefile` (exe lands in `dist\`):

```bat
mkdir dist\NeoPhoto
move /Y dist\NeoPhoto.exe dist\NeoPhoto\
xcopy /E /I /Y frames dist\NeoPhoto\frames
xcopy /E /I /Y models dist\NeoPhoto\models
xcopy /E /I /Y fonts dist\NeoPhoto\fonts
xcopy /E /I /Y stickers dist\NeoPhoto\stickers
xcopy /E /I /Y foto_bareng dist\NeoPhoto\foto_bareng
copy /Y CyStat64.dll dist\NeoPhoto\
copy /Y config.json dist\NeoPhoto\
.venv-build\Scripts\python.exe -c "import PyQt5,pathlib,shutil; r=pathlib.Path(PyQt5.__file__).parent; p=next(r.glob('Qt*/plugins/platforms')); shutil.copytree(p, 'dist/NeoPhoto/platforms', dirs_exist_ok=True)"
```

(Without `--onefile` the exe is already in `dist\NeoPhoto\`; skip the first two lines.)

`stickers\`, `foto_bareng\` and `models\` are also built into the exe (`--add-data`) as a fallback: face stickers
and face detection work even if those folders are missing on the booth PC. A `stickers\` folder
next to the exe wins over the built-in set, so new stickers can be added without rebuilding.
An update from Drive only replaces the exe, so at start the app copies its built-in pack into that
folder whenever the pack changed (new / redesigned stickers reach updated booths); stickers only that
folder has stay. It remembers what it copied in `stickers\.pack-from-app.json`. Log:
`[STICKER] pack from the app copied to ...`.

Copy these too **if you have them**:

| File / folder | What it does | Needed when |
|---|---|---|
| `frames\` | Frame overlays per layout | Always |
| `models\` | Face detector for Spotlight / Big Eyes / Big Head effects | Always (without it those effects fall back to a weaker detector) |
| `CyStat64.dll` | DNP status library (64-bit): paper left + printer status on the home screen | Always (in the repo) |
| `platforms\` | Qt's window plugin (`qwindows.dll`), copied from the build venv | Always: fallback when the one inside the exe is missing or blocked |
| `mati_malam.bat`, `pasang_jadwal_mati.bat`, `hapus_jadwal_mati.bat` | Nightly shutdown: run `pasang_jadwal_mati.bat` once per booth (Task Scheduler closes NeoPhoto, then the PC) | Optional |
| `pasang_update_manual.bat` | Puts a new exe in by hand (`NeoPhoto-baru.exe` next to it) on booths whose app update is too old | Only for old booths |
| `config.json` | All settings | Always (if missing, the app writes defaults on first run) |
| `client_secret.json` | Google OAuth client | Drive upload, products, app updates |
| `oauth_token.json` | Saved Google login (Menu Admin → Login Google Drive on one booth, then copy to all) | Drive upload, products, app updates |
| `codes.json` | Access codes | `access_code.mode = "paid"` |
| `thank_you.png` / `thank_you.txt` | Uploaded into each guest's folder | Optional |
| `fonts\` | Fredoka (titles) + Nunito (text) `.ttf` | Yes (without it the app falls back to Segoe UI) |
| `stickers\` | Face stickers (PNG + `stickers.json`, see `stickers\README.md`) | Optional: the exe has the built-in set; needed for your own stickers |
| `foto_bareng\` | Foto bareng sets: one folder per set, PNG per pose (see `foto_bareng\README.md`) | Optional: the exe has "Geng Kucing"; needed for your own sets |
| `backgrounds\` | Pictures for the per-step backgrounds (Settings > Tampilan) | Only if you use picture backgrounds |
| `session_stats.json` | Session counter | Only if you want to keep the old count |

`captures\` and `logs\` are created automatically, and so are `pending_sessions.json` (sessions not
uploaded yet), `pending_softfile.json`, `paper_roll.json` (last sheet count, to see a new roll) and
`webdata\` (the hidden browser's cookies).

Final layout on the booth PC:

```
NeoPhoto\
├─ NeoPhoto.exe
├─ _internal\            <- only without --onefile (don't touch)
├─ EDSDK.dll, EdsImage.dll  <- only if you didn't bundle them with --add-data
├─ config.json           (settings; err.count = sheets printed through the backup website)
├─ platforms\            (Qt fallback: qwindows.dll)
├─ CyStat64.dll          (DNP paper / printer status)
├─ mati_malam.bat, pasang_jadwal_mati.bat, hapus_jadwal_mati.bat, pasang_update_manual.bat
├─ client_secret.json    (Drive, products, updates)
├─ oauth_token.json      (Drive login, same file on every booth)
├─ frames\
├─ models\
├─ fonts\
├─ stickers\            (optional: your own stickers)
├─ foto_bareng\         (optional: your own foto bareng sets)
├─ backgrounds\         (optional: background pictures)
├─ captures\             (auto)
├─ logs\                 (auto: only problems, plus one [START] line per start)
├─ webdata\              (auto: hidden browser for the website)
├─ paper_roll.json, pending_sessions.json, pending_softfile.json  (auto)
├─ products_central.json (auto: shared product list from Drive)
└─ _update\              (auto: last update + previous exe for rollback)
```

Keep the folder somewhere the app can write (e.g. `C:\NeoPhoto`, not `C:\Program Files`):
app updates replace `NeoPhoto.exe` in place.

## 5. One-click rebuild: `build.bat`

`build.bat` is in the repo. Double-click it (or run `.\build.bat` in PowerShell; it runs in
CMD, so the PowerShell script policy doesn't matter). In order it:

1. checks that `.venv-build` has every package (stops with the `pip install` line if not), and warns
   when mediapipe is missing (beauty off);
2. checks that PyQt5 in `.venv-build` has `plugins\platforms\qwindows.dll` (stops with the repair line);
3. runs `tools\check_code.py`;
4. builds with the command of step 3 (`--onefile --windowed --noupx`);
5. copies the runtime files of step 4 into `dist\NeoPhoto\`, `platforms\` and the `.bat` tools included.

`config.json` and `oauth_token.json` are copied only if `dist\NeoPhoto\` doesn't have them
yet, so settings you made there survive a rebuild. `captures\` and `logs\` are kept too.

PowerShell says "running scripts is disabled" for `activate`? You don't need it: call
`.venv-build\Scripts\python.exe -m pip ...` directly, as `build.bat` does.

## 6. Test the build (before the event)

The log normally keeps only problems (warnings / errors, e.g. a print that failed) plus one
`[START]` line per start. To test a build, start it with everything logged:

```
dist\NeoPhoto\NeoPhoto.exe --log-semua
```

then open the newest `logs\photobooth_YYYYMMDD.log`:

| Check | Log line you want |
|---|---|
| Right version + folder | `[START] NeoPhoto 2026.12.23 \| Python ... \| ...\NeoPhoto` (no `[QT]` line = Qt fine) |
| Config loaded | `[CONFIG] OK loaded from ...\config.json` |
| Canon | `[CAMERA] source=canon`, `[CANON] session opened`, `[CANON] live view -> PC` |
| Fonts | `[FONT] ui='Nunito' display='Fredoka'` |
| Stickers | `[STICKER] reading ...\stickers\stickers.json`, then `[STICKER] 71 sticker(s): pita, pita_putih, ...` |
| Foto bareng | `[FOTOBARENG] ...\foto_bareng: 1 set(s) geng_kucing` |
| Beauty | `[BEAUTY] ready: mediapipe ..., FaceLandmarker ...face_landmarker.task`. `MediaPipe not available` = mediapipe missing from the build venv: install it there and rebuild. `model not found` = `models\face_landmarker.task` missing. |
| HTTPS | `[TLS] using the Windows certificate store (truststore)` |
| Website DB | `[DB] uploaded session ...` |
| Backup website | Only while it is used: `[WEB] now using backup site: ...`, `[COUPON] ...: found on the backup site`, `[ERR] err.count +N = M (...)`; a new paper roll: `[ERR] new paper roll (...): err.count M -> 0` |
| Drive | `[GDRIVE] subfolder created: https://drive.google.com/...` |
| Print | `[PRINT] copy 1/1 sent` (`NOT printed` = failed) |
| Individual photos | `[INDIV] saved 6/6 to ...\captures\SESSION_...; 4 for Drive (picked)` |
| Frames / products / update check | `[REMOTE] Frame: ... \| Produk: ... \| Aplikasi: sudah versi terbaru (2026.12.2)` (20 s after start) |

Do one full session: shoot → pick → frame → extra print → print → scan the QR with your phone.

Google login: the app **never** opens a browser login by itself (not in a session either). Log in
once with Menu Admin → Login Google Drive, then copy `oauth_token.json` + `client_secret.json` to
every booth. Without a working login the Drive upload is skipped; photos are still printed and saved.

Menu Admin: the ADMIN button on the home screen (or tap the top-left corner 3 times / `Esc`), then
`admin.exit_password` (outlet staff: updates and the safe settings) or `admin.super_password`
(everything: Login Google Drive, Atur Produk, payment / Drive / machine settings). With no
`super_password` the admin password opens everything. `F12` shows session stats.

## 7. Troubleshooting

| Symptom | Fix |
|---|---|
| `EDSDK.dll not found. ... Searched: ...` | Put `EDSDK.dll` + `EdsImage.dll` next to the exe (or in `EDSDK\Dll` next to it), or rebuild with `--add-data "EDSDK\Dll;EDSDK\Dll"`, or set `camera.edsdk_dll_dir` in `config.json`. |
| `[WinError 193] %1 is not a valid Win32 application` | 32-bit DLL in a 64-bit exe (or the reverse). Use the x64 EDSDK (`EDSDK_64\Dll` in Canon's download). |
| `DLL load failed` for EDSDK | Install the **Microsoft Visual C++ 2015-2022 Redistributable (x64)** on the booth PC. |
| `[CAMERA] Canon EDSDK init FAILED`, then webcam fallback | Read the traceback in the log. Also close EOS Utility / EOS Webcam Utility. |
| `UnknownApiNameOrVersion: drive v3` | Rebuild with `--collect-data googleapiclient`. |
| `No module named 'google'` / `'qrcode'` in the log | That package wasn't installed in the venv you built from. Activate the venv, run the `pip install` line from step 2, check with `python -c "import qrcode, googleapiclient, truststore"`, rebuild. |
| `CERTIFICATE_VERIFY_FAILED` / `self-signed certificate in certificate chain` | Build with `truststore` + `certifi` installed (step 2). Log must show `[TLS] using the Windows certificate store`. |
| `OAuth client secrets not found` | Copy `client_secret.json` next to `NeoPhoto.exe`. |
| `Google Drive belum login (Menu Admin > Login Google Drive)` | No or expired `oauth_token.json`: log in from Menu Admin, copy the token to the other booths. |
| `insufficientParentPermissions` | `gdrive.folder_id` is a folder made by hand in Drive; use the id from the log line `[GDRIVE] sessions go to 'NEO PHOTO Booth'`. |
| `Unable to find the server at www.googleapis.com` | Internet / DNS on the booth PC (try DNS 8.8.8.8). Folder creation retries 3 times. |
| `[PRINT] pywin32 not available` | `pip install pywin32` in the build venv, then rebuild. |
| `Could not find the Qt platform plugin "windows" in ""` | Qt cannot use `platforms\qwindows.dll`. `in ""` with nothing between the quotes = no plugin folder was set: an exe older than 2026.12.23, or a newer one that found `qwindows.dll` nowhere (log: `[QT] ... not found in: ...`). A folder between the quotes = found but not loadable (log: `[QT] Windows cannot load ...`). In this order: 1) rebuild with `build.bat` (Qt check, `--noupx`) and copy the **whole** `dist\NeoPhoto` folder, `platforms\` included; 2) install the Visual C++ 2015-2022 Redistributable (x64); 3) Smart App Control off + Defender exclusions for the `NeoPhoto` folder and `%TEMP%`; 4) a Windows account name with plain letters only. The log's `[QT]` lines say which one it is. On the build PC, `.venv-build\Scripts\python.exe tools\cek_qt.py C:\NeoPhoto` shows the Python / PyQt5 in use, where the DLL is, Qt paths set by other programs and the booth log's `[START]` / `[QT]` lines. |
| App starts then closes instantly, no window | Open the newest `logs\photobooth_*.log`. Every start writes `[BOOT] starting` before loading any DLL, then `[START] NeoPhoto ...`. A crash inside a DLL (no Python error) shows as `Windows fatal exception: ...` with the code that was running: `[BOOT]` without `[START]` = it died while loading (camera, printer, MediaPipe, Qt). `Uncaught exception` / `[QT]` lines = a Python or Qt problem. For everything in the log start it with `--log-semua`; for a visible console while debugging, rebuild without `--windowed`. |
| App opens and closes again on a new / cheap PC (Celeron, Pentium N-series, old i3/i5) | MediaPipe (beauty) needs a CPU with AVX2; without it the app would crash at start. Since 2026.12.23 the app checks first and turns beauty off on such a CPU (log: `[BEAUTY] MediaPipe not available (this CPU has no AVX2 ...)`); everything else works. `NEO_MEDIAPIPE=1` (Windows environment variable) skips the check. |
| `MemoryError` / `Unable to allocate ... MiB`, or the camera freezes, after ~12 sessions | Fixed in 2026.12.30: every session's video encoder kept all its frames (RAM full after about 12 sessions). The log now writes `[MEM] session done: app ... MB, RAM free ... MB` (a WARNING when RAM runs low). |
| Two copies running (each log line twice, camera / printer busy) | The exe was started twice. Since 2026.12.30 a second start closes itself (`[APP] NeoPhoto is already running`). |
| Antivirus / SmartScreen blocks the exe | Common false positive for PyInstaller apps. Allow the `NeoPhoto` folder in Windows Security, or code-sign the exe. |
| Frames missing / "(no frame)" | `frames\` (and each layout's `frame_dir`) must sit next to `NeoPhoto.exe`. |

## 8. Updating later

**Code change → app update over Drive** (booths on 2026.12.2 or newer):

1. Raise `APP_VERSION` in `NeoPhoto.py` (e.g. `2026.12.2` → `2026.12.3`).
2. Run `build.bat`.
3. With the same `oauth_token.json`, `client_secret.json` and `config.json` (`gdrive.folder_id`) as
   the booths in the project folder:
   `.venv-build\Scripts\python.exe tools\publish_update.py --notes "what changed"`
4. On each booth: Menu Admin → Update Aplikasi → Update sekarang (only from the home screen, no
   customer). Rollback: close the app, copy `_update\NeoPhoto.prev.exe` over `NeoPhoto.exe`.

Only `NeoPhoto.exe` is replaced (`platforms\`, `config.json`, `err.count`... stay). Booths older than
2026.12.2 have no update button: put the new exe next to the old one as `NeoPhoto-baru.exe` and run
`pasang_update_manual.bat`, or copy it by hand once (keep `config.json`, `captures\`, `logs\`,
`oauth_token.json`). A booth without `platforms\` next to the exe (set up before 2026.12.23): copy that
folder from `dist\NeoPhoto` once.

**No rebuild needed for:**
- Settings: Menu Admin → Setting.
- Frames: the public Drive frames folder (see `README-FRAME-PRODUK-UPDATE.md`), or copy into `frames\`.
- Products and prices: Menu Admin → Atur Produk.
- Stickers / foto bareng sets / fonts: copy the folders next to the exe.

**BCA QRIS keys** are part of `NeoPhoto.py` (not config): after filling them, rebuild and publish
like any code change. With the build venv's Python (`.venv-build\Scripts\python.exe`):
`tools\bca_test.py` checks the keys without opening the app, `tools\make_bca_key.py C:\Bcakey`
makes a new RSA key pair (keep it outside the project folder).
