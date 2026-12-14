# Desain: Dashboard Monitoring (read-only)

- **Tanggal:** 2026-12-13
- **Status:** Digantikan oleh `2026-12-14-finance-api-design.md` sebelum dibangun
- **Ukuran:** Proyek kecil-menengah, satu aplikasi web baru di repo yang sama

## 1. Tujuan

Pemilik bot mencatat keuangan dan pengingat lewat WhatsApp. Chat cepat untuk mencatat, tetapi kurang enak
untuk melihat tren, membandingkan bulan, atau mencari transaksi lama. Dashboard mengisi bagian "melihat" itu.

**Berhasil jika:**

- Keadaan keuangan bulan ini terbaca dalam sekali buka dari HP.
- Angka di dashboard selalu sama dengan jawaban bot (`!finance saldo`, `laporan`, `budget`).
- Dashboard tetap bisa dibuka dan menampilkan data terakhir saat bot mati.

**Dianggap gagal jika** dashboard bisa mengubah data bot, mengganggu bot, atau menampilkan angka yang berbeda
dari bot.

## 2. Ruang lingkup

**Keputusan pemilik project:**

- Semua perubahan data tetap lewat WhatsApp; dashboard hanya membaca.
- Dipakai oleh satu orang, yaitu pemilik.
- Berupa aplikasi terpisah dari bot.

**Tidak termasuk versi pertama:**

- Banyak pengguna, pendaftaran akun, atau hak akses.
- Aplikasi Android/iOS.
- Isi percakapan WhatsApp dan memori AI.
- Grafik pemakaian AI: datanya baru ada di log, bukan database.
- Riwayat pengingat yang gagal permanen (lihat 4.3).
- Notifikasi saat bot mati.

## 3. Pilihan pendekatan

| Pilihan | Kelebihan | Kekurangan |
|---|---|---|
| A. Menyatu dengan proses bot | Satu container, paling mudah dirawat | Ikut mati saat bot mati |
| **B. Aplikasi terpisah (dipilih)** | Tetap bisa dibuka saat bot mati; gangguan di dashboard tidak menjatuhkan bot | Container tambahan; bergantung pada struktur database bot |
| C. Alat jadi (Metabase, Grafana) | Grafik cepat jadi | Berat untuk satu pengguna; rumus laporan ditulis ulang sehingga angka bisa berbeda |

Kekurangan B dikecilkan dengan menaruh dashboard di **repo dan Docker image yang sama**, tetapi dijalankan sebagai
container sendiri. Dengan begitu query laporan dipakai bersama dan kedua aplikasi selalu dirilis bersamaan.

## 4. Yang dilihat pengguna

Bahasa Indonesia, format Rupiah, waktu WIB, dan nyaman di layar HP. Data dibaca setiap halaman dibuka atau
dimuat ulang. Setiap halaman memuat waktu data diambil dan penanda status bot.

### 4.1 Ringkasan (`/`)

```
┌──────────────────────────────────┐
│ ● Bot terhubung      13 Des 14:05│
│ Saldo total          Rp12.450.000│
│ BCA 9.000.000 · GoPay 450.000 ...│
├──────────────────────────────────┤
│ ‹ Desember 2026 ›                │
│ Masuk 8.000.000  Keluar 3.200.000│
│ Selisih +4.800.000               │
│ Tren 6 bulan        ▂▄▃▅▇▄       │
│ Per kategori                     │
│ Makan     ██████████  1.200.000  │
│ Transport ████          480.000  │
│ Budget                           │
│ Makan     ███████░░░ 72%         │
├──────────────────────────────────┤
│ 10 transaksi terbaru  [Semua →]  │
└──────────────────────────────────┘
```

- Pemilih bulan mengubah masuk/keluar, kategori, budget, dan ujung grafik tren. Saldo selalu saldo saat ini.
- Semua kategori pengeluaran ditampilkan, tidak dibatasi lima teratas seperti laporan bot.
- Keadaan kosong menyarankan perintah WhatsApp, misalnya "Belum ada budget. Kirim `!finance budget makan 1jt`".

### 4.2 Transaksi (`/transaksi`)

Filter bulan, rekening, kategori, tipe, dan kata kunci yang bisa digabung; 50 baris per halaman. Filter tersimpan di
alamat halaman. Nomor transaksi ditampilkan supaya mudah dirujuk saat meminta bot mengubah atau menghapusnya.

### 4.3 Pengingat (`/pengingat`)

Jadwal aktif milik pemilik, urut dari yang terdekat: nomor, pesan, pengulangan, kirim berikutnya, terakhir terkirim, dan
tujuan (Pribadi/Grup). Pengingat yang sedang gagal diberi tanda "sedang dicoba ulang".

**Batasan:** setelah beberapa kali gagal, bot menyerah dan mengembalikan hitungan gagal ke 0. Kegagalan permanen hanya
tercatat di log, jadi tidak bisa ditampilkan di versi ini tanpa mengubah bot.

### 4.4 Status bot (`/status`)

Status koneksi, terakhir terhubung, dan waktu pengecekan. Status diambil **langsung** dari `/health/ready` milik bot
(batas tunggu 2 detik), karena status di database bisa tetap "terhubung" setelah bot mati mendadak.

| Jawaban bot | Yang ditampilkan |
|---|---|
| 200 | Terhubung |
| 503 | Bot hidup, WhatsApp terputus |
| Tidak menjawab | Bot tidak merespons; data yang tampil adalah data terakhir |

### 4.5 Masuk (`/login`)

Satu kolom password. Login bertahan 30 hari, atau sampai dashboard di-restart. Ada tombol keluar.

## 5. Cara kerja

```
HP/laptop ──Tailscale (HTTPS)──> VPS 127.0.0.1:8078
                                      │
                              container dashboard
                               │              │
              SQLite (koneksi hanya-baca)   GET http://app:8077/health/ready
                               │              │
                               └── container bot (app)
```

### 5.1 Komponen

Modul baru `whatsapp_platform/dashboard/`, dijalankan dengan `python -m whatsapp_platform.dashboard`:

| Bagian | Tugas |
|---|---|
| Pengaturan | Membaca variabel khusus dashboard; tidak memuat API key AI |
| Koneksi database | Membuka database bot dalam mode hanya-baca |
| Query | Menyediakan data siap tampil; satu-satunya bagian yang menyentuh database |
| Pengecek bot | Memanggil `/health/ready` |
| Login | Password, sesi, dan batas percobaan |
| Halaman | Rute FastAPI dan template Jinja2 |

Grafik berupa SVG yang dibuat di server, tanpa pustaka JavaScript dan tanpa sumber dari CDN. Dependensi baru hanya
Jinja2.

### 5.2 Membaca database dengan aman

- Koneksi memakai `mode=ro` milik SQLite, sehingga penulisan ditolak oleh database sendiri.
- **Volume tetap dipasang baca-tulis.** Database memakai mode WAL. Pengujian menunjukkan bahwa jika bot berhenti rapi dan
  foldernya hanya-baca, database **gagal dibuka**. Itu tepat saat dashboard dibutuhkan. Dengan folder baca-tulis dan
  `mode=ro`, data terbaca dan penulisan tetap ditolak.
- Dashboard memakai repository, bukan `FinanceService`, karena beberapa fungsi "baca" di service ikut menulis (membuat
  kategori bawaan dan menyalin budget berulang).
- Dashboard tidak memakai `create_engine_and_session_factory` karena fungsi itu mengatur mode tulis.
- Dashboard tidak pernah menjalankan migrasi.

### 5.3 Menjaga angka tetap sama

- Ringkasan bulanan, kategori, dan progres budget memakai query repository yang sudah dipakai bot.
- **Budget berulang:** bot baru menyalinnya ke bulan baru saat fitur budget dipakai. Tanpa penanganan, budget di dashboard
  kosong pada awal bulan. Aturan pemilihan budget berulang dipisahkan menjadi satu fungsi bersama: bot memakainya untuk
  menyimpan, dashboard memakainya untuk menampilkan tanpa menyimpan. Aturan ini hanya berlaku untuk bulan berjalan.
- **Pencarian transaksi** butuh query baca baru, karena query yang ada belum bisa menggabungkan semua filter dan halaman.
  Query ini tetap mengecualikan transaksi yang dibatalkan dan pembalikannya, serta memakai batas bulan WIB yang sama.

### 5.4 Keamanan

- Port hanya dibuka di `127.0.0.1` VPS. Akses dari perangkat lain lewat `tailscale serve`, bukan Funnel yang publik.
- Password wajib minimal 12 karakter. Jika kosong atau terlalu pendek, semua halaman data membalas 503.
- Lima kali salah mengunci login selama 5 menit. Penguncian berlaku global karena pemakainya satu orang.
- Sesi berupa token acak di memori server. Cookie memakai `HttpOnly`, `Secure`, dan `SameSite=Strict`.
- Teks dari transaksi dan pengingat selalu di-escape. Halaman memakai CSP ketat dan `Cache-Control: no-store`.
- Log tidak memuat password, token, nominal, atau kata kunci pencarian.
- Selain login dan logout, tidak ada rute yang menerima POST.

**Risiko yang diterima:** volume bot juga berisi kredensial sesi WhatsApp, sehingga container dashboard secara teknis bisa
menjangkaunya. Dashboard tidak pernah membuka file itu dan berjalan sebagai pengguna non-root.

### 5.5 Pengaturan

Disimpan di `.env.dashboard`, terpisah dari `.env.docker` supaya API key AI tidak ikut masuk. File ini belum tercakup di
`.gitignore` dan `.dockerignore`, jadi harus ditambahkan ke keduanya lebih dulu agar password tidak ikut ter-commit atau
masuk ke image.

| Variabel | Default | Keterangan |
|---|---|---|
| `DASHBOARD_PASSWORD` | kosong | Wajib, minimal 12 karakter |
| `DASHBOARD_OWNER_PHONE` | kosong | Wajib, nomor WhatsApp pemilik, bukan nomor bot |
| `DASHBOARD_DATABASE_PATH` | `./storage/session.db` | Database utama bot |
| `DASHBOARD_BOT_URL` | `http://app:8077` | Alamat bot untuk cek status |
| `DASHBOARD_HOST` / `DASHBOARD_PORT` | `127.0.0.1` / `8078` | Di Docker, host di-override ke `0.0.0.0` |
| `DASHBOARD_COOKIE_SECURE` | `true` | Boleh `false` hanya untuk pengembangan lokal |

`APP_TIMEZONE` harus sama dengan milik bot.

### 5.6 Deploy

- Service `dashboard` ditambahkan ke `docker-compose.yml` dengan image yang sama, batas log, dan healthcheck `/health`
  sendiri. Service ini tidak menunggu bot sehat.
- `.env.dashboard` bersifat opsional di compose, supaya deploy bot tidak gagal saat file itu belum dibuat. Ini
  membutuhkan Docker Compose 2.24 atau lebih baru.
- `scripts/deploy.sh` sekarang hanya me-restart bot. Skrip diubah supaya dashboard ikut diperbarui **setelah** migrasi
  berhasil, termasuk saat `--rollback`. Kegagalan dashboard hanya memberi peringatan dan tidak menggagalkan deploy bot.
- `DEPLOY.md`, `README.md`, dan `docs/CONFIGURATION.md` diperbarui, termasuk langkah Tailscale.

## 6. Saat ada masalah

| Kondisi | Perilaku |
|---|---|
| Bot mati | Data terakhir tetap tampil, dengan penanda status |
| Database belum ada | Halaman "Jalankan bot terlebih dahulu" |
| Struktur database tidak cocok | Halaman "Dashboard perlu diperbarui"; detail hanya di log |
| Database terkunci | Menunggu maksimal 5 detik, lalu meminta muat ulang |
| Nomor pemilik belum diisi | 503 dengan petunjuk pengaturan |
| Nomor pemilik belum punya data | Keadaan kosong yang menyebut nomor yang dipakai, agar salah ketik cepat ketahuan |

## 7. Pengujian

- **Hanya-baca:** membuka semua halaman tidak mengubah isi tabel mana pun, dan penulisan lewat koneksi dashboard ditolak.
- **Bot mati:** database WAL yang sudah ditutup rapi tetap terbaca.
- **Angka sama:** saldo, laporan bulanan, dan budget dibandingkan dengan hasil service bot pada data yang sama, termasuk
  transfer, transaksi dibatalkan, dan transaksi di sekitar tengah malam WIB.
- **Budget berulang:** tampil di awal bulan tanpa tersimpan; test budget bot yang sudah ada tetap lulus.
- **Login:** tanpa login tidak ada data yang keluar, penguncian bekerja, dan password kosong membalas 503.
- **Status bot:** terhubung, terputus, dan tidak merespons.
- **Data milik orang lain** di database yang sama tidak pernah tampil.
- **Tampilan** diperiksa di browser pada lebar HP dan laptop.

## 8. Keputusan teknis yang diambil penulis

Boleh dikoreksi: repo dan image yang sama, halaman dari server tanpa React, grafik SVG tanpa pustaka, password tunggal di
atas Tailscale, sesi di memori, port 8078, 50 transaksi per halaman, dan tanpa muat ulang otomatis.

Diserahkan ke pelaksana: warna, tipografi, susunan file di dalam modul, dan bentuk persis grafik.

## 9. Setelah versi pertama

1. Pemberitahuan saat bot mati, dari pemantau di luar VPS.
2. Penyimpanan metrik AI ke database, lalu grafik token dan kecepatan respons.
3. Riwayat pengingat yang gagal permanen.
