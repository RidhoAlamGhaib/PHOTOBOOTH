# Foto Bareng: bikin set baru

"Foto bareng" = gambar PNG (kucing, karakter, maskot, dll.) yang muncul **di live view** dan
**ikut tercetak di foto**, jadi customer bisa pose bareng. Customer memilih set di panel kanan
layar kamera (tab **Foto Bareng**), di sebelah sticker.

## Struktur folder

```
foto_bareng\
  geng_kucing\          <- satu folder = satu set (nama folder = nama di tombol)
    01_bengong.png      <- pose 1
    02_nangis.png       <- pose 2
    03_sombong.png      <- pose 3 ... (habis = mulai lagi dari 01)
    set.json            <- opsional
```

- PNG dipakai **urut nama file**: pose 1 pakai file pertama, pose 2 file kedua, dst.
- Satu PNG saja juga boleh: dipakai di semua pose.
- Taruh folder set baru di `foto_bareng\` sebelah `NeoPhoto.exe`, lalu **buka ulang aplikasi**.
- Hapus / matikan: Settings admin → Sesi foto → "Foto bareng".

## Dua cara membuat PNG

### A. Layout penuh (bawaan)

PNG **seukuran foto**, transparan di bagian customer, co-star digambar di posisinya.

| Aturan | Kenapa |
|---|---|
| Bentuk PNG = **bentuk lubang frame** (mis. frame 4 foto landscape 3:2 → PNG 3000 × 2000 px) | PNG ditarik menutupi bagian foto yang masuk lubang frame; kalau bentuknya beda, pinggirnya terpotong |
| Bagian tengah **transparan** (tempat customer) | Customer harus kelihatan |
| Co-star di **sepertiga kiri / kanan**, jangan mepet pinggir | Pinggir bisa terpotong sedikit kalau kamera beda bentuk |
| Kaki co-star **menempel bawah gambar** | Terlihat berdiri di lantai yang sama |

### B. Karakter saja (`"mode": "character"`)

PNG cuma co-star-nya (dipotong rapat, latar transparan, ukuran bebas). Aplikasi yang menaruh:
berdiri di bawah, di kiri/kanan, setinggi `height` × tinggi foto. Cocok untuk semua bentuk frame.
Set bawaan "Geng Kucing" pakai cara ini.

```json
{"label": "Geng Kucing", "mode": "character", "height": 0.8, "side": "alternate"}
```

| Kolom | Isi |
|---|---|
| `label` | tulisan di tombol (maks ±10 huruf) |
| `mode` | `"layout"` (bawaan, cara A) atau `"character"` (cara B) |
| `height` | tinggi co-star dibanding tinggi foto, 0.2 – 1.0 (cara B) |
| `side` | `"right"`, `"left"`, atau `"alternate"` = kanan, kiri, kanan, ... (cara B) |

## Gambar dari mana?

- Gambar sendiri / desainer / ilustrator lokal.
- Gambar AI: pakai layanan yang **lisensinya boleh komersial**, export PNG transparan.
- **Jangan** pakai foto meme / karakter / idol milik orang lain tanpa izin: fotonya punya pemilik,
  sebagian juga merek dagang terdaftar.

## Set bawaan

"Geng Kucing" (5 kucing: Bengong, Nangis, Sombong, Kaget, Keren) dibuat oleh
`tools/make_foto_bareng.py`: `python tools/make_foto_bareng.py foto_bareng` menggambar ulang folder
`geng_kucing`.
