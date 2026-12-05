@echo off
rem Pasang NeoPhoto.exe baru secara manual (sekali saja, untuk mesin yang updatenya
rem masih versi lama). Cara: taruh exe baru di folder ini dengan nama NeoPhoto-baru.exe,
rem lalu klik dua kali file ini. NeoPhoto ditutup rapi dulu (kamera dilepas), exe lama
rem disimpan di _update\NeoPhoto.prev-manual.exe, lalu NeoPhoto dibuka lagi.
setlocal EnableDelayedExpansion
cd /d "%~dp0"
set "NEW=%~dp0NeoPhoto-baru.exe"
if not exist "%NEW%" (
  echo Tidak ada NeoPhoto-baru.exe di folder ini.
  echo Copy NeoPhoto.exe hasil build ke sini, ganti namanya jadi NeoPhoto-baru.exe, lalu jalankan lagi.
  pause
  exit /b 1
)
echo Menutup NeoPhoto...
taskkill /IM NeoPhoto.exe >nul 2>&1
set /a n=0
:tunggu
tasklist /FI "IMAGENAME eq NeoPhoto.exe" /NH 2>nul | find /I "NeoPhoto.exe" >nul || goto tertutup
set /a n+=1
if !n! GEQ 60 (
  echo NeoPhoto tidak mau tertutup, dipaksa...
  taskkill /F /IM NeoPhoto.exe >nul 2>&1
  ping -n 4 127.0.0.1 >nul
  goto tertutup
)
ping -n 2 127.0.0.1 >nul
goto tunggu
:tertutup
if not exist "_update" mkdir "_update"
copy /Y "NeoPhoto.exe" "_update\NeoPhoto.prev-manual.exe" >nul 2>&1
echo Mengganti NeoPhoto.exe...
set /a n=0
:ganti
copy /Y "%NEW%" "NeoPhoto.exe" >nul 2>&1 && goto berhasil
set /a n+=1
if !n! GEQ 30 goto gagal
ping -n 2 127.0.0.1 >nul
goto ganti
:berhasil
del /q "%NEW%" >nul 2>&1
echo Berhasil. NeoPhoto dibuka lagi.
start "" "%~dp0NeoPhoto.exe"
ping -n 3 127.0.0.1 >nul
exit /b 0
:gagal
echo.
echo GAGAL: NeoPhoto.exe masih dikunci (antivirus atau aplikasi belum tertutup).
echo Exe lama tidak berubah. Restart PC, lalu jalankan file ini lagi sebelum membuka NeoPhoto.
pause
exit /b 1
