# Frame, produk & update aplikasi dari Google Drive

Semua dari **Menu Admin** di mesin (tekan tombol ADMIN, masukkan password):

| Tombol | Fungsi |
|---|---|
| **Atur Produk** | Tambah / ubah / sembunyikan paket: nama, jumlah pose, folder frame, potong, harga |
| **Update Frame & Produk** | Ambil frame baru dari Drive + daftar produk pusat + cek versi aplikasi |
| **Update Aplikasi** | Download versi baru, mesin tertutup sebentar lalu terbuka lagi |

**Karyawan vs superadmin.** Isi "Password superadmin" di Setting → Mesin (hanya superadmin yang
melihat bagian itu). Setelah itu:

| | Karyawan (password admin) | Superadmin |
|---|---|---|
| Update Frame & Produk, Update Aplikasi, Keluar | Ya | Ya |
| Setting: Sesi foto, Cetak, Tampilan | Ya | Ya |
| Setting: Mesin & password, Pembayaran, Google Drive & soft file, Frame/API key | Tidak terlihat | Ya |
| Atur Produk, Login Google Drive | Tidak terlihat | Ya |

Password superadmin kosong = password admin bisa semua (seperti sebelumnya).

Mesin juga cek sendiri tiap *N* menit (Setting → "Cek frame, produk & update tiap"), hanya
saat di halaman awal. Update aplikasi **tidak pernah** dipasang otomatis: tombol "Update
Aplikasi" jadi berwarna dan menulis "(versi … tersedia)".

## 1. Frame dari folder Drive publik

Satu kali setup:

1. Di Google Drive bikin folder, mis. **NEO PHOTO Frames**. Klik kanan → Bagikan →
   "Siapa saja yang memiliki link" → **Viewer**.
2. Di dalamnya, **satu sub-folder = satu folder frame** di mesin. Nama sub-folder = nama
   folder di `frames\` (mis. `ST8dup`, `a`, `lebaran`). Isi PNG frame seperti biasa.
3. ID folder = bagian URL setelah `/folders/`.
4. API key: [console.cloud.google.com](https://console.cloud.google.com) → project yang
   sama dengan login Drive → **APIs & Services → Library → Google Drive API → Enable**, lalu
   **Credentials → Create credentials → API key**. Klik key-nya → *API restrictions* →
   **Restrict key** → centang Google Drive API → Save.
5. Setting mesin → "Frame, produk & update": isi **ID folder frame** dan **Google API key**.

Setelah itu cukup upload / ganti / hapus PNG di Drive. Mesin (tiap cek, semua frame, bukan
cuma yang baru):
- download PNG baru atau yang isinya berubah ke `frames\<nama sub-folder>\`,
- menghapus PNG di folder itu yang tidak ada di Drive (sudah dihapus, ganti nama, salinan manual),
- **tidak menyentuh** folder di `frames\` yang tidak ada di Drive,
- **isi file yang dicek, bukan namanya**: semua file di-download lalu dicek tanda PNG-nya.
  File tanpa `.png` di nama (mis. salinan Drive "Salinan X") disimpan sebagai `X.png`. File yang
  isinya bukan PNG (JPG, PDF, …) dibuang dan disebut jenisnya; dicoba lagi hanya kalau file di
  Drive berubah,
- melewati file Google Docs/Sheets dan folder di dalam sub-folder (disebut di popup / log).

**Frame baru baru muncul kalau ada paket yang memakai foldernya.** Folder frame tiap paket
diatur di Menu Admin → Atur Produk → *Folder frame*. Popup "Update Frame & Produk" menulis tiap
paket di mesin + folder + jumlah frame-nya, paket yang foldernya kosong, dan folder Drive yang
belum dipakai paket mana pun.

Frame bukan rahasia, jadi folder ini boleh publik. Jangan taruh file lain yang rahasia di situ.

## 2. Produk: daftar pusat + ubahan per mesin

**Atur Produk** menampilkan daftar paket. Pilih paket di kiri, ubah di kanan, lalu:

- **Simpan ke semua mesin**: seluruh daftar disimpan ke `products.json` di folder Drive
  aplikasi (folder sesi, tidak publik). Mesin lain ikut berubah saat cek berikutnya, atau
  langsung lewat Update Frame & Produk.
- **Simpan di mesin ini**: hanya yang beda dari daftar pusat disimpan di `config.json` mesin
  ini (`product_overrides`). Contoh: harga di outlet ini lebih mahal. Daftar pusat tidak berubah.

Catatan:
- "Tampil di mesin: Tidak" = paket disembunyikan tanpa dihapus.
- "Bisa dibeli di mesin (QRIS): Tidak, hanya kode dari kasir" = paket tidak muncul di pilihan
  paket saat mesin mode QRIS; customer beli di website kasir lalu masukkan kode di mesin. Paket
  dengan nama berisi **BigRoom** otomatis "kasir saja" selama kolom ini belum diubah.
- **ID produk** jangan diganti kalau paket sudah pernah dijual (laporan & kupon memakai ID).
- Folder frame yang bisa dipilih = sub-folder `frames\` yang berisi PNG. Frame baru dari Drive
  langsung muncul di pilihan.
- Kalau belum pernah "Simpan ke semua mesin", mesin tetap memakai daftar lama (`config.json`
  atau `products.php`).

Butuh login Google Drive (token yang sama di semua mesin, lihat README Drive).

## 3. Update aplikasi

Di PC Anda (bukan di mesin outlet):

1. Naikkan `APP_VERSION` di `NeoPhoto.py`, mis. `"2026.12.2"` → `"2026.12.3"`.
2. Jalankan `build.bat`.
3. Pastikan `oauth_token.json` dan `client_secret.json` (yang sama dengan mesin) ada di folder
   project.
4. `py tools\publish_update.py --notes "Frame lebaran, perbaikan QRIS"`

Tool meng-zip `dist\NeoPhoto\NeoPhoto.exe`, upload ke folder Drive aplikasi (tidak publik) dan
menulis `update.json`. Zip lama dihapus otomatis (2 terakhir disimpan).

Di mesin: Menu Admin → **Update Aplikasi** → **Update sekarang**. Urutannya (tanpa script):

1. Download zip, cek checksum.
2. `NeoPhoto.exe` yang sedang jalan diganti nama ke `_update\NeoPhoto.prev-<versi lama>.exe`
   (Windows mengizinkan ganti nama exe yang sedang jalan), exe baru dipindah jadi `NeoPhoto.exe`.
3. Exe baru dibuka dari tempat aslinya dengan environment bersih (seperti dibuka dari Explorer).
   Setelah semua modulnya termuat, ia melapor "siap + versi" lalu **menunggu** aplikasi lama
   tertutup (kamera dilepas dulu) sebelum membuka layar dan kamera.
4. Aplikasi lama menerima laporan "siap" dengan versi yang benar, lalu menutup. Aplikasi baru
   tampil dengan pesan "Update berhasil".

Kalau aplikasi baru crash, tidak siap dalam 4 menit, atau versinya beda dengan `update.json`:
aplikasi baru dimatikan, exe lama dikembalikan, dan muncul "Update gagal" beserta alasannya
(aplikasi lama tetap jalan). Detail ada di log harian (`logs\`, cari `[UPDATE]`). Untuk kembali
ke versi lama secara manual: tutup aplikasi, copy `_update\NeoPhoto.prev-<versi>.exe` menjadi
`NeoPhoto.exe`.

`APP_VERSION` harus sama dengan versi yang dipublish (tool menolak kalau beda), supaya mesin
tidak menawarkan update yang sama terus.

**Mesin yang masih versi 2026.12.10 atau lebih lama** memakai cara update lama yang rusak, jadi
pindah ke versi ini harus manual **sekali**: copy `NeoPhoto.exe` hasil build ke folder aplikasi
dengan nama `NeoPhoto-baru.exe`, lalu klik dua kali `pasang_update_manual.bat`. Script menutup
NeoPhoto dengan rapi, mengganti exe, menyimpan yang lama di `_update\NeoPhoto.prev-manual.exe`,
lalu membuka NeoPhoto lagi. Setelah itu update berikutnya cukup dari Menu Admin.

Yang ikut diganti hanya `NeoPhoto.exe`. `config.json`, token, frame, foto, dan log tidak
disentuh. File lain (model, sticker, foto bareng) tetap dikirim manual kalau berubah.

Exe berisi kunci pembayaran, jadi **jangan** taruh zip update di folder publik, GitHub, atau
grup chat. Tool ini selalu upload ke folder Drive aplikasi yang privat.

## Panduan customer

Halaman awal punya tombol **Cara foto** (semua langkah), dan tiap layar punya tombol
**? Cara pakai** di pojok bawah (kartu langkah itu saja). Selama panduan terbuka, jam sesi dan
hitung mundur "Mulai otomatis" berhenti. Matikan di Setting → Tampilan → "Panduan customer".

**Panduan singkat otomatis** muncul sendiri sekali per sesi di 3 langkah yang paling sering bikin
bingung: sebelum foto (setelah bayar / masukkan kode), pilih foto favorit, dan edit (tukar posisi,
zoom & geser, stiker, pilih frame). Tombolnya baru bisa ditekan setelah 5 detik ("Baca dulu · 5").
Atur di Setting → Tampilan: "Panduan muncul sendiri" dan "Waktu baca panduan" (detik).
Panduan sebelum foto mengikuti mode mesin: **Remote HP** (scan QR, masuk ruangan, tekan FOTO di HP,
SELESAI) dan **Foto beruntun** (MULAI FOTO, foto jalan sendiri tiap N detik, pilih yang terbaik).
Angkanya (hitung mundur, minimal/maksimal foto) diambil dari Setting → Sesi foto.

Gambar panduan bisa diganti tanpa build ulang: taruh `guide\<nama>.png` (atau `.svg`, rasio 4:3)
di folder aplikasi. Nama: `paket`, `data`, `bayar`, `kode`, `foto`, `foto_remote`, `foto_cont`, `pilih`,
`frame`, `selesai`.
Gambar ubin panduan singkat: `guide\tip_<nama>.png`, nama: `sticker`, `start`, `countdown`, `retry`,
`poses`, `tapnum`, `reset`, `next`, `swap`, `zoom`, `addsticker`, `chooseframe`, `scanqr`, `room`,
`phoneshutter`, `phonedone`, `burst`.

## Halaman soft file (QR → website)

QR di hasil cetak dan di layar selesai sekarang membuka `<website>/s/<kode>` (bukan folder
Drive langsung). Customer lihat thumbnail foto, video, foto individu, sisa waktu sebelum dihapus
(gratis **3 hari**), dan bisa daftar/masuk member untuk menyimpannya **3 bulan**.

- Butuh `BOOTH_SITE_URL` + website versi baru (`php artisan migrate`, tabel `softfile_sessions`).
  Tanpa itu QR tetap ke folder Drive seperti dulu.
- Lama simpan diatur di website `.env`: `SOFTFILE_DAYS=3`, `SOFTFILE_HOLD_DAYS=90`. Thumbnail
  dibaca pakai `FRAMES_DRIVE_API_KEY` (atau `SOFTFILE_DRIVE_API_KEY`).
- Booth mengirim link ke website tepat setelah folder Drive dibuat; kalau internet putus, antre di
  `pending_softfile.json` dan dikirim lagi. Selama belum sampai, halamannya bilang "sedang disiapkan".
- Tiap jam booth tanya website folder mana yang sudah lewat waktunya, menghapusnya dari Drive, lalu
  lapor balik. Folder yang disimpan member **tidak pernah** dihapus, juga oleh pembersihan
  `cleanup.drive_days`.
- Setting → Google Drive & soft file: "QR soft file membuka halaman website" (Ya/Tidak) dan
  "Teks layar selesai: soft file disimpan (hari)" (samakan dengan `SOFTFILE_DAYS`).

## Website cadangan (server utama mati)

Booth bisa pindah sendiri ke website cadangan di domain lain (mis. lewat Cloudflare) saat
website utama tidak bisa dibuka: halaman tidak terbuka, error Cloudflare 52x, atau jawaban
502/503/504. Request yang gagal langsung diulang di cadangan. Saat booth sedang tidak dipakai,
tiap 10 menit booth mencoba website utama lagi.

- Isi di Setting > "URL website cadangan" (config `website.backup_url`, boleh beberapa,
  pisahkan koma), atau `BOOTH_SITE_URL_BACKUP` di NeoPhoto.py. Tidak perlu build ulang
  kalau lewat Setting (butuh versi 2026.12.16+).
- Server cadangan: aplikasi Laravel yang sama, `.env` dengan `BOOTH_API_KEY` yang sama dengan
  `SESSIONS_API_KEY` booth, `APP_URL` = domain cadangan, dan database salinan server utama.
- QR soft file dan Remote HP memakai domain yang sedang aktif.
- Log: `[WEB] now using backup site: …`, `[WEB] trying the main site again: …`.

## Log

| Log | Arti |
|---|---|
| `[FRAMES] added lebaran/1.png` | frame baru dari Drive |
| `[FRAMES] paket 101 'Standar 2 Lembar': frames/101, 24 frame` | folder dan jumlah frame tiap paket |
| `[FRAMES] folder tidak dipakai paket: …` | frame di folder itu tidak muncul di mesin: atur di Atur Produk |
| `[FRAMES] 101/X.png: isinya bukan PNG (JPG): simpan ulang sebagai PNG` | file di Drive bukan PNG beneran |
| `[REMOTE] Frame: … \| Produk: … \| …` | ringkasan tiap cek |
| `[PRODUCTS] shared list saved (N product(s))` | "Simpan ke semua mesin" berhasil |
| `[UPDATE] 2026.12.2 -> 2026.12.3: restarting` | update dipasang |
| `Frame: ID folder / API key belum diisi` | isi di Setting |
| `Produk & update: Google Drive belum login` | Menu Admin → Login Google Drive |
| `[SOFTFILE] page ready: https://…/s/…` | link halaman soft file sampai di website |
| `[WEB] now using backup site: https://…` | website utama mati, pindah ke cadangan |
| `[SOFTFILE] Drive: removed N session folder(s) past their time` | folder lewat 3 hari dihapus |

## PC mati otomatis tiap malam

Di folder aplikasi (ikut ter-copy oleh `build.bat`) ada:

- `pasang_jadwal_mati.bat`: klik dua kali sekali per mesin, Enter untuk jam 23:00 (atau ketik
  jam lain, mis. `22:30`). Menjalankannya lagi = ganti jam.
- `mati_malam.bat`: yang dijalankan Windows tiap malam. NeoPhoto ditutup rapi dulu (maks 60
  detik, baru dipaksa), lalu PC mati 60 detik kemudian. Batal: Win+R, ketik `shutdown /a`.
  Catatan di `mati_malam.log`.
- `hapus_jadwal_mati.bat`: hapus jadwal.

Jadwal jalan selama Windows sudah login. Kalau PC sedang mati jam 23:00, besok paginya tidak
ikut mati (jadwal yang terlewat tidak dikejar).
