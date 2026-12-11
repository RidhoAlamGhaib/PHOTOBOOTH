@echo off
rem Pasang jadwal: PC booth mati otomatis tiap malam. Cukup sekali per mesin.
rem Klik dua kali file ini di folder aplikasi (yang ada NeoPhoto.exe dan mati_malam.bat).
setlocal
cd /d "%~dp0"
if not exist "%~dp0mati_malam.bat" (
  echo mati_malam.bat tidak ada di folder ini. Taruh kedua file di folder NeoPhoto.
  pause
  exit /b 1
)
set "JAM=23:00"
set /p "JAM=Jam mati (format 24 jam, Enter = 23:00): "
if "%JAM%"=="" set "JAM=23:00"
schtasks /Create /F /TN "NeoPhoto Mati Malam" /SC DAILY /ST %JAM% /TR "\"%~dp0mati_malam.bat\""
if errorlevel 1 (
  echo.
  echo Gagal memasang jadwal. Cek format jam, contoh 23:00
  pause
  exit /b 1
)
echo.
echo Beres: PC mati otomatis tiap hari jam %JAM%.
echo Jalan selama Windows sudah login (mesin booth selalu login).
echo Ubah jam: jalankan file ini lagi. Hapus jadwal: hapus_jadwal_mati.bat
pause
endlocal
