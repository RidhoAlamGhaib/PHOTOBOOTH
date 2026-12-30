@echo off
rem Isi ulang No 1-8, 10-18, 24, 25 di Excel hasil SIT dengan Authorization (access token)
rem dan X-SIGNATURE LENGKAP, seperti diminta BCA. Tidak perlu ada pembayaran.
rem Cara: tarik file SIT_hasil_*.xlsx (atau file skenario BCA) lalu lepas di atas file ini.
cd /d "%~dp0"
if "%~1"=="" (
  echo Tarik file SIT_hasil_*.xlsx lalu lepas di atas ISI_ULANG_HEADER.bat
  pause
  exit /b 1
)
if not exist bca_sit.py (
  echo bca_sit.py tidak ada di folder ini. Salin tools\bca_sit.py yang terbaru ke sini.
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
py -m pip install -q openpyxl qrcode[pil] cryptography
echo.
echo [1/2] Generate (No 1-8, 10-18)...
py bca_sit.py generate --xlsx "%~1"
if errorlevel 1 goto gagal
set "BARU="
for /f "delims=" %%f in ('dir /b /o-d hasil\SIT_hasil_*.xlsx 2^>nul') do if not defined BARU set "BARU=hasil\%%f"
if not defined BARU goto gagal
echo.
echo [2/2] Inquiry (No 24, 25; No 9 + 19 kalau QR A sudah dibayar)...
py bca_sit.py inquiry --xlsx "%BARU%"
if errorlevel 1 goto gagal
set "BARU="
for /f "delims=" %%f in ('dir /b /o-d hasil\SIT_hasil_*.xlsx 2^>nul') do if not defined BARU set "BARU=hasil\%%f"
echo.
echo Selesai. Kirim ke BCA: %BARU%
echo (token dan signature di kolom Request sekarang lengkap)
pause
exit /b 0
:gagal
echo.
echo Gagal. Lihat pesan di atas (kunci BCA / internet).
pause
exit /b 1
