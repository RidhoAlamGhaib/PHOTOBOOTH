@echo off
rem Dijalankan Task Scheduler tiap malam (lihat pasang_jadwal_mati.bat).
rem 1. Tutup NeoPhoto dengan rapi (seperti tombol close: kamera, printer, upload dihentikan).
rem 2. Tunggu sampai benar-benar tertutup (maks 60 detik), baru dipaksa.
rem 3. Matikan PC dalam 60 detik. Batal: Win+R, ketik  shutdown /a  lalu Enter.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
echo [%date% %time%] mati malam: menutup NeoPhoto>> "%~dp0mati_malam.log"
taskkill /IM NeoPhoto.exe >nul 2>&1
set /a n=0
:tunggu
tasklist /FI "IMAGENAME eq NeoPhoto.exe" /NH 2>nul | find /I "NeoPhoto.exe" >nul || goto tertutup
set /a n+=1
if !n! GEQ 60 (
  echo [%date% %time%] NeoPhoto tidak mau tertutup, dipaksa>> "%~dp0mati_malam.log"
  taskkill /F /IM NeoPhoto.exe >nul 2>&1
  goto tertutup
)
ping -n 2 127.0.0.1 >nul
goto tunggu
:tertutup
echo [%date% %time%] PC dimatikan>> "%~dp0mati_malam.log"
shutdown /s /t 60 /c "NEO PHOTO: PC mati otomatis. Batal: Win+R, ketik shutdown /a lalu Enter."
endlocal
