@echo off
cd /d "%~dp0"
if not exist .venv-build\Scripts\python.exe (
  echo Create .venv-build first - see build.md
  pause
  exit /b 1
)
".venv-build\Scripts\python.exe" -c "import sys, struct; sys.exit(0 if sys.version_info[:2] == (3, 12) and struct.calcsize('P') == 8 else 1)" 2>nul
if errorlevel 1 (
  echo .venv-build is not Python 3.12 64-bit. NeoPhoto needs Python 3.12 - see build.md step 1.
  ".venv-build\Scripts\python.exe" --version
  echo Make it again:
  echo   rmdir /s /q .venv-build
  echo   py -3.12 -m venv .venv-build
  echo   .venv-build\Scripts\python.exe -m pip install PyQt5==5.15.11 PyQt5-Qt5==5.15.2 PyQt5-sip==12.15.0 PyQtWebEngine==5.15.7 PyQtWebEngine-Qt5==5.15.2
  echo   .venv-build\Scripts\python.exe -m pip install pyinstaller opencv-python numpy pillow qrcode google-api-python-client google-auth google-auth-oauthlib pywin32 truststore certifi mediapipe cryptography
  pause
  exit /b 1
)
".venv-build\Scripts\python.exe" -c "import PyInstaller, truststore, certifi, qrcode, googleapiclient, win32print, PyQt5.QtWebEngineWidgets" 2>nul
if errorlevel 1 (
  echo Missing packages in .venv-build. Run:
  echo   .venv-build\Scripts\python.exe -m pip install PyQt5==5.15.11 PyQt5-Qt5==5.15.2 PyQt5-sip==12.15.0 PyQtWebEngine==5.15.7 PyQtWebEngine-Qt5==5.15.2
  echo   .venv-build\Scripts\python.exe -m pip install pyinstaller opencv-python numpy pillow qrcode google-api-python-client google-auth google-auth-oauthlib pywin32 truststore certifi
  pause
  exit /b 1
)
".venv-build\Scripts\python.exe" -c "from mediapipe.tasks.python import vision" 2>nul
if errorlevel 1 (
  echo WARNING: mediapipe not in .venv-build - beauty will be OFF in the exe. Install it:
  echo   .venv-build\Scripts\python.exe -m pip install mediapipe
  pause
)
".venv-build\Scripts\python.exe" -c "import PyQt5,pathlib,sys; r=pathlib.Path(PyQt5.__file__).parent; sys.exit(0 if list(r.glob('Qt*/plugins/platforms/qwindows.dll')) else 1)" 2>nul
if errorlevel 1 (
  echo PyQt5 in .venv-build has no plugins\platforms\qwindows.dll: the exe would stop with
  echo "Could not find the Qt platform plugin windows". Reinstall it:
  echo   .venv-build\Scripts\python.exe -m pip install --force-reinstall PyQt5==5.15.11 PyQt5-Qt5==5.15.2 PyQt5-sip==12.15.0 PyQtWebEngine==5.15.7 PyQtWebEngine-Qt5==5.15.2
  pause
  exit /b 1
)
".venv-build\Scripts\python.exe" tools\check_code.py
if errorlevel 1 (
  pause
  exit /b 1
)
".venv-build\Scripts\python.exe" -m PyInstaller --noconfirm --onefile --clean --windowed --noupx --name NeoPhoto ^
  --add-data "EDSDK\Dll;EDSDK\Dll" ^
  --add-data "stickers;stickers" --add-data "foto_bareng;foto_bareng" --add-data "models;models" ^
  --hidden-import canon_edsdk --hidden-import effects --hidden-import stickers --hidden-import fotobareng --hidden-import remote_sync --hidden-import guide --hidden-import PyQt5.QtSvg --hidden-import beauty --hidden-import looks --hidden-import dnp_status --hidden-import web_bridge --hidden-import PyQt5.QtWebEngineWidgets ^
  --hidden-import win32print --hidden-import win32ui --hidden-import win32con ^
  --hidden-import qrcode --hidden-import truststore --hidden-import certifi ^
  --hidden-import google.oauth2.credentials --hidden-import google_auth_oauthlib.flow ^
  --hidden-import google.auth.transport.requests ^
  --hidden-import googleapiclient.discovery --hidden-import googleapiclient.http ^
  --hidden-import mediapipe --collect-data mediapipe --collect-binaries mediapipe ^
  --collect-data googleapiclient --collect-data certifi ^
  --exclude-module tkinter ^
  NeoPhoto.py
if errorlevel 1 (
  pause
  exit /b 1
)
if not exist dist\NeoPhoto mkdir dist\NeoPhoto
move /Y dist\NeoPhoto.exe dist\NeoPhoto\ >nul
xcopy /E /I /Y frames dist\NeoPhoto\frames >nul
xcopy /E /I /Y models dist\NeoPhoto\models >nul
copy /Y CyStat64.dll dist\NeoPhoto\ >nul
rem Qt's platforms plugin next to the exe too (NeoPhoto uses it when the bundled one is missing)
".venv-build\Scripts\python.exe" -c "import PyQt5,pathlib,shutil; r=pathlib.Path(PyQt5.__file__).parent; p=next(r.glob('Qt*/plugins/platforms')); shutil.copytree(p, 'dist/NeoPhoto/platforms', dirs_exist_ok=True)"
rem config.json: only the first time, so your settings in dist\NeoPhoto are kept
if not exist dist\NeoPhoto\config.json copy /Y config.json dist\NeoPhoto\ >nul
if exist client_secret.json  copy /Y client_secret.json  dist\NeoPhoto\ >nul
if exist oauth_token.json    if not exist dist\NeoPhoto\oauth_token.json copy /Y oauth_token.json dist\NeoPhoto\ >nul
if exist codes.json          copy /Y codes.json          dist\NeoPhoto\ >nul
if exist thank_you.png       copy /Y thank_you.png       dist\NeoPhoto\ >nul
if exist thank_you.txt       copy /Y thank_you.txt       dist\NeoPhoto\ >nul
if exist fonts               xcopy /E /I /Y fonts dist\NeoPhoto\fonts >nul
if exist backgrounds         xcopy /E /I /Y backgrounds dist\NeoPhoto\backgrounds >nul
xcopy /E /I /Y stickers dist\NeoPhoto\stickers >nul
xcopy /E /I /Y foto_bareng dist\NeoPhoto\foto_bareng >nul
copy /Y tools\mati_malam.bat dist\NeoPhoto\ >nul
copy /Y tools\pasang_jadwal_mati.bat dist\NeoPhoto\ >nul
copy /Y tools\hapus_jadwal_mati.bat dist\NeoPhoto\ >nul
copy /Y tools\pasang_update_manual.bat dist\NeoPhoto\ >nul
echo.
echo Done: dist\NeoPhoto\NeoPhoto.exe
pause
