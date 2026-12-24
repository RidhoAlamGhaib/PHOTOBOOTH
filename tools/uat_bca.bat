@echo off
rem UAT QRIS BCA: tarik (drag) file Excel skenario dari BCA ke file ini,
rem atau jalankan: tools\uat_bca.bat "C:\...\Skenario_Verifikasi....xlsx"
cd /d "%~dp0.."
if "%~1"=="" (
  echo Tarik file Excel skenario dari BCA ke uat_bca.bat
  pause
  exit /b 1
)
echo Menyiapkan modul Python...
py -m pip install -q openpyxl qrcode[pil] cryptography
py tools\bca_sit.py semua --wait 120 --xlsx "%~1"
echo.
echo Kirim ke grup WA BCA: file SIT_hasil_*.xlsx dan bca_sit_semua_*.log di folder logs.
start "" "%CD%\logs"
pause
