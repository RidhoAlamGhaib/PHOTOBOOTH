@echo off
rem Cek apakah server BCA bisa menghubungi website (token + notif).
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python belum terpasang. Pasang dari https://www.python.org/downloads/
  pause
  exit /b 1
)
set SITE=https://neophotoindonesia.my.id
set /p SITE=Alamat website [Enter = %SITE%]: 
set CID=
set /p CID=BCA_SNAP_CLIENT_ID dari .env server [Enter = lewati]: 
if "%CID%"=="" (
  py cek_bca_website.py %SITE%
) else (
  py cek_bca_website.py %SITE% --client-id "%CID%"
)
pause
