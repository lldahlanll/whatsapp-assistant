# Desain: Pindah dari SQLite ke PostgreSQL

- **Tanggal:** 2026-12-14
- **Status:** Disetujui 2026-12-14
- **Ukuran:** Proyek menengah, tahap 1 dari 3

## 1. Tujuan

Pemilik bot ingin memantau arus kas dari aplikasi Flutter. Untuk itu data keuangan dipindah ke PostgreSQL, lalu dibuka
lewat API. Urutan pengerjaan:

1. **Pindah ke PostgreSQL** (dokumen ini).
2. API keuangan khusus baca, dengan token terpisah. Desain sendiri.
3. Aplikasi Flutter. Desain sendiri.

**Berhasil jika:**

- Bot berjalan di PostgreSQL dan semua perintah bekerja seperti sebelumnya.
- Semua data lama ada di database baru, dan itu dibuktikan dengan pemeriksaan otomatis.
- WhatsApp tetap login tanpa scan QR ulang.
- Backup harian, backup sebelum migrasi, dan backup sebelum reset tetap ada dan bisa dipulihkan.

**Dianggap gagal jika** ada data yang hilang tanpa diketahui, saldo berubah, atau backup berhenti tanpa peringatan.

## 2. Ruang lingkup

**Keputusan pemilik project:** pindah ke PostgreSQL lebih dulu, baru membuat API. Tujuannya aplikasi Flutter untuk
memantau arus kas.

**Asumsi yang belum dikoreksi pemilik** (memengaruhi tahap 2 dan 3, bukan tahap ini): pemakainya satu orang, Flutter
hanya membaca, dan Flutter menggantikan rencana dashboard web 13 Desember.

**Tidak termasuk:**

- API keuangan, akun database khusus baca, dan Flutter.
- Memindahkan sesi login WhatsApp (`default_session.db`). File ini dikelola Neonize dan tetap SQLite.
- Foreign key antartabel dan perubahan struktur lain yang tidak dibutuhkan untuk pindah.
- Branch `feat/context-summary` yang belum digabung. Branch itu menambah tabel di penyimpanan AI lama, jadi harus
  disesuaikan setelah tahap ini. Tabel sisa `chat_summary` (1 baris) di database bot tidak dipindahkan.

## 3. Kondisi sekarang

Diperiksa 14 Desember 2026 pada bot yang sedang berjalan:

| File | Isi | Rencana |
|---|---|---|
| `session.db` | 619 pesan, 10 percakapan, 18 kategori, 53 catatan audit, 2 pengingat, 1 sesi; belum ada rekening, transaksi, atau budget | Pindah |
| `ai_data.db` | 6 konfigurasi chat, 60 konteks, 0 memori | Pindah |
| `default_session.db` | Login WhatsApp | Tetap |

Kode yang ada dicoba pada PostgreSQL 16 sementara. Hasilnya:

| Bagian | Masalah |
|---|---|
| Migrasi `e1f2a3b4c5d6` | Gagal: `column t.rowid does not exist` |
| Kolom `finance_budgets.is_recurring` | Gagal: default `1` tidak cocok untuk boolean. Migrasi `g1a2b3c4d5e6` memakai default yang sama |
| Menyimpan waktu dengan zona waktu | Ditolak driver `asyncpg`. Hampir semua kode bot menyimpan waktu seperti ini |
| Simpan pesan dan percakapan | Gagal: memakai perintah upsert khusus SQLite |

Selain itu, backup harian, backup sebelum migrasi, backup sebelum reset, rekonsiliasi, dan skrip reset memakai SQLite
langsung. Fungsi backup yang ada mengembalikan `None` untuk database selain SQLite, sehingga tanpa perubahan **reset akan
berjalan tanpa backup dan tanpa peringatan**.

## 4. Pilihan pendekatan

Arah besarnya dipilih pemilik: PostgreSQL dulu, lalu API, dibanding API dulu di atas SQLite. Cara mengerjakannya dipilih
penulis:

| Pilihan | Kelebihan | Kekurangan |
|---|---|---|
| **A. PostgreSQL saja, skema awal baru, data dipindah dengan skrip sendiri (dipilih)** | Satu jalur kode; test memakai database yang sama dengan production | Development dan test butuh Docker |
| B. Mendukung SQLite dan PostgreSQL | Development tanpa Docker | Setiap query dan backup harus dijaga untuk dua database; bug khas PostgreSQL bisa lolos test |
| C. `pgloader` | Tidak perlu menulis skrip pemindah | Tipe kolom ditebak alat; tetap butuh skrip untuk memeriksa hasil dan mengganti nama tabel AI |

## 5. Cara kerja

```
docker compose
 ├─ app (bot) ──────────> postgres:17  (volume baru, tanpa port ke luar)
 │    ├─ default_session.db   login WhatsApp, tetap SQLite
 │    └─ storage/backups/     hasil pg_dump
 └─ ~/nara-backups + rclone   salinan di luar container
```

### 5.1 Layanan database

- `postgres:17` dengan volume sendiri, batas log, dan healthcheck. Bot menunggu database sehat sebelum mulai.
- Versi 17 dipilih karena image bot memakai Debian 13, yang menyediakan `pg_dump` versi 17. Versi alat backup dan server
  harus sama agar hasil backup bisa dipulihkan.
- Tidak ada port yang dibuka ke luar, termasuk ke `127.0.0.1`.
- Bot memakai akun biasa, bukan superuser. Password disimpan di file env yang tidak ikut Git.
- Driver `asyncpg`. Koneksi dicek sebelum dipakai, supaya bot pulih sendiri setelah database di-restart.

### 5.2 Skema

- Sembilan migrasi lama diganti **satu migrasi awal** untuk PostgreSQL. Migrasi lama tetap ada di riwayat Git.
- Semua kolom waktu memakai `TIMESTAMPTZ`. Satu tipe kolom bersama mengubah waktu ke UTC; waktu tanpa zona dianggap UTC,
  sama dengan aturan sekarang.
- Nominal memakai `NUMERIC(18,2)` yang tersimpan tepat. Ini menyelesaikan catatan backlog tentang `REAL`.
- Data AI menjadi tabel `ai_chat_config`, `ai_chat_context`, dan `ai_user_memory` di database yang sama dan ikut Alembic.
  Cara pemakaian penyimpanan AI dari kode lain tidak berubah.

### 5.3 Perilaku yang berbeda dari SQLite

- **Penulisan bersamaan.** PostgreSQL mengizinkan beberapa penulisan sekaligus. Tanpa penjagaan, dua transfer berlawanan
  bisa saling mengunci, dan transaksi yang masuk saat reset bisa terhapus tanpa tercatat di audit. Setiap operasi tulis
  keuangan mengambil kunci per pemilik (`pg_advisory_xact_lock`) sebelum membaca data yang akan diubah.
- **Panjang teks.** SQLite tidak menegakkan batas kolom, PostgreSQL menolaknya. Nama rekening dan kategori di atas 100
  karakter dibalas dengan pesan yang jelas. Nama profil WhatsApp yang terlalu panjang dipotong.
- **Karakter NUL** di isi pesan dibuang sebelum disimpan, karena PostgreSQL menolaknya.

### 5.4 Backup dan skrip

| Bagian | Setelah pindah |
|---|---|
| Harian | `pg_dump` format custom dari container bot, diperiksa dengan `pg_restore --list`, lalu dirotasi seperti sekarang |
| Sebelum migrasi | Dibuat jika database sudah berisi dan ada migrasi tertunda; jika gagal, migrasi batal |
| Sebelum reset | Dibuat sebelum data dihapus; jika gagal, reset batal |
| `backup_offsite.sh` | Menyalin dan meng-upload format baru. File `.db.gz` lama tetap ikut aturan umur yang sama |
| `reconcile_finance.py` | Membaca PostgreSQL dalam transaksi hanya-baca |
| `reset_finance.sh` | Memakai PostgreSQL dan membuat backup dulu |

- Password dikirim ke `pg_dump` lewat environment, bukan argumen, supaya tidak terlihat di daftar proses.
- Skrip reset sekarang menghapus data **semua** pengguna jika filter per nomor gagal. Perilaku itu dihapus; kegagalan harus
  menghentikan skrip.
- Cron menjalankan salinan skrip di `~/nara-backups/scripts/`, bukan yang di repo. **Salinan itu harus ikut diganti** saat
  pindah.

### 5.5 Pemindah data

Satu perintah yang membaca `session.db` dan `ai_data.db` dalam mode hanya-baca:

1. Menolak jalan jika versi skema sumber bukan `i1a2b3c4d5e6`, atau jika tabel tujuan sudah berisi.
2. Menyalin semua baris dalam satu transaksi, dengan ID asli tetap dipakai.
3. Membandingkan jumlah baris dan isi setiap tabel dengan sumber. Nominal dibandingkan setelah dibulatkan dua desimal.
4. Jika ada yang berbeda, semuanya dibatalkan dan baris bermasalah disebutkan tanpa menampilkan isi pesan.
5. Mode percobaan menjalankan langkah yang sama, lalu membatalkannya.

## 6. Langkah pindah

1. Latihan dengan salinan backup terbaru di database sementara.
2. Di server: buat password database, build image, dan jalankan PostgreSQL saja. Bot lama masih berjalan.
3. Hentikan bot, buat backup terakhir dari file SQLite, lalu jalankan rekonsiliasi lama.
4. Buat skema, pindahkan data, dan periksa hasilnya.
5. Ganti `DATABASE_URL`, jalankan bot, lalu coba `!ping`, `!finance saldo`, `!pengingat`, dan `!ai status`.
6. Ganti skrip cron, jalankan satu backup, dan pulihkan hasilnya ke database sementara.

Perkiraan bot mati beberapa menit. **Pesan yang masuk selama bot mati tidak diproses**, karena bot sengaja melewati pesan
lama saat tersambung lagi. Pilih waktu sepi.

**Kembali ke SQLite:** file SQLite tidak diubah atau dihapus. Kembalikan image `:previous` dan `DATABASE_URL` lama. Data
yang dicatat setelah pindah tidak ikut kembali, jadi keputusan ini sebaiknya diambil pada hari yang sama. File SQLite lama
dihapus hanya atas izin pemilik.

## 7. Saat ada masalah

| Kondisi | Perilaku |
|---|---|
| `DATABASE_URL` kosong atau masih SQLite | Bot menolak mulai, dengan pesan cara memperbaikinya |
| Database mati saat bot mulai | Bot tidak mulai; Docker mencoba lagi |
| Database mati saat bot berjalan | Perintah keuangan gagal dengan pesan galat dan tidak dianggap tercatat. Bot pulih sendiri saat database kembali |
| Backup gagal | Migrasi atau reset dibatalkan; backup harian mencatat `GAGAL` seperti sekarang |

## 8. Pengujian

- 658 test yang ada dijalankan di PostgreSQL. Test yang khusus SQLite diganti dengan padanannya.
- Test memakai `TEST_DATABASE_URL` dan data yang terpisah untuk tiap test. Jika database test tidak ada, test database
  **gagal dengan petunjuk**, bukan dilewati.
- **Migrasi:** skema cocok dengan model dan bisa naik-turun.
- **Waktu:** transaksi di sekitar tengah malam WIB tetap masuk hari dan bulan yang benar.
- **Bersamaan:** transfer dua arah, pesan ganda, edit bersamaan dengan hapus, dan reset bersamaan dengan pencatatan.
- **Pemindah data:** data lengkap, sumber tidak berubah, tujuan berisi ditolak, dan ketidakcocokan membatalkan semuanya.
- **Backup:** hasil `pg_dump` benar-benar dipulihkan ke database kosong dan isinya dibandingkan.

## 9. Dokumen yang diperbarui

`README.md`, `DEPLOY.md`, `CHANGELOG.md`, `.env.example`, `docs/CONFIGURATION.md`, `docs/10_data_architecture.md` (skema di
sana tidak sama dengan yang dipakai bot), `docs/audit/backlog.md`, serta ADR baru tentang pilihan PostgreSQL.

`README.md` dan `docs/CONFIGURATION.md` sudah punya perubahan yang belum di-commit. Perubahan itu dipertahankan.

## 10. Keputusan teknis penulis

Boleh dikoreksi: berhenti mendukung SQLite untuk data bot, PostgreSQL 17 di server yang sama, `asyncpg`, satu migrasi awal
baru, data AI digabung ke database yang sama, kunci per pemilik, dan test yang membutuhkan PostgreSQL.

Diserahkan ke pelaksana: nama file dan modul, bentuk perintah pemindah data, pengaturan jumlah koneksi, dan cara
memisahkan data antar-test.
