@echo off
rem UAT QRIS BCA tanpa folder PHOTOBOOTH.
rem Tarik (drag) file Excel skenario dari BCA lalu lepas di atas file ini.
cd /d "%~dp0"
where py >nul 2>nul
if errorlevel 1 (
  echo Python belum terpasang. Pasang dari https://www.python.org/downloads/
  echo centang "Add python.exe to PATH" waktu install, lalu coba lagi.
  pause
  exit /b 1
)
if not exist kunci_bca.txt (
  py bca_sit.py semua
  echo.
  echo Isi kunci di Notepad yang terbuka, simpan, taruh private_key.pem di folder ini,
  echo lalu tarik lagi file Excel BCA ke UAT_BCA.bat.
  notepad kunci_bca.txt
  pause
  exit /b 1
)
if "%~1"=="" (
  echo Tarik file Excel skenario dari BCA lalu lepas di atas UAT_BCA.bat
  pause
  exit /b 1
)
findstr /C:"full-headers" bca_sit.py >nul
if errorlevel 1 (
  echo bca_sit.py di folder ini MASIH VERSI LAMA: token dan signature akan terpotong.
  echo Ganti dengan tools\bca_sit.py yang terbaru dari repo, lalu coba lagi.
  pause
  exit /b 1
)
echo Menyiapkan modul Python (sekali saja, butuh internet)...
py -m pip install -q openpyxl qrcode[pil] cryptography
py bca_sit.py semua --wait 120 --xlsx "%~1"
echo.
echo Kirim ke grup WA BCA: file SIT_hasil_*.xlsx paling baru dan bca_sit_semua_*.log di folder hasil.
start "" "%CD%\hasil"
pause
