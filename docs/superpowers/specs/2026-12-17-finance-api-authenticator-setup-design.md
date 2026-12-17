# Desain: Memasang authenticator dari aplikasi, dibuktikan lewat WhatsApp

Tanggal: 2026-12-17. Mengubah bagian 4 ("Kode authenticator") dan 6 ("Pengaturan") di
`2026-12-17-finance-api-login-design.md`. Bagian lain (pengikatan HP, sesi 5/30 menit, biometrik, penguncian login)
tidak berubah.

## 1. Tujuan dan alasan

Sekarang rahasia authenticator dibuat di terminal server (`manage authenticator`), lalu disalin ke
`.env.finance-api`. Pemilik menganggap ini merepotkan. Mereka ingin:

- Pertama kali memakai aplikasi, authenticator dipasang langsung dari aplikasi, tanpa terminal.
- Setelah itu cukup sidik jari atau Face ID, dengan kode Google Authenticator sebagai cadangan (sudah berjalan).

Masalahnya, aplikasi tidak boleh membagikan QR authenticator kepada siapa saja yang mengetik nomor pemilik. Orang
yang tahu alamat server dan nomor pemilik bisa mendaftarkan authenticator miliknya lebih dulu. Jadi pemasangan
harus dibuktikan dengan sesuatu yang hanya dimiliki pemilik: **akun WhatsApp-nya**, lewat bot yang sudah ada.
Ini mirip OTP bank lewat SMS atau WhatsApp.

## 2. Sasaran, bukan sasaran, dan yang dianggap gagal

Sasaran:

- Pemasangan pertama dan ganti authenticator (HP hilang) bisa dilakukan seluruhnya dari HP: aplikasi Cashflow,
  WhatsApp, dan Google Authenticator.
- Ganti authenticator saat sudah ada yang terpasang **ditunda 24 jam** dan diberitahukan di WhatsApp, dengan cara
  membatalkannya.
- Tidak ada lagi rahasia authenticator di `.env.finance-api` dan tidak ada langkah terminal untuk authenticator di
  `DEPLOY.md`.

Bukan sasaran:

- Mengirim kode WhatsApp secara otomatis dari aplikasi (lihat Pendekatan B).
- Pemberitahuan WhatsApp setiap kali ada login atau HP baru.
- Mengganti authenticator dengan kode WhatsApp untuk login harian. Kode WhatsApp hanya untuk memasang authenticator.

Dianggap gagal walaupun berjalan:

- Siapa pun selain pemilik bisa mendapatkan rahasia authenticator yang diterima server.
- Akun WhatsApp yang dibajak bisa mengganti authenticator yang sudah terpasang tanpa jeda 24 jam.
- Rahasia authenticator, kode WhatsApp, atau token muncul di log, atau rahasia tersimpan di HP selain di Google
  Authenticator.

## 3. Pendekatan

**A. Pemilik meminta kode ke bot dengan `!cashflow` (dipilih).** Pemilik mengirim `!cashflow` ke bot, bot membalas
kode sekali pakai, pemilik mengetiknya di aplikasi. Bot sudah tahu siapa pengirimnya, jadi tidak ada jalur baru
antar layanan. finance-api tetap tidak bisa mengirim pesan WhatsApp, sehingga kalau finance-api dibobol, ia tidak bisa
dipakai mengirim pesan. Semua keputusan (pemasangan pertama, jeda 24 jam, batal) ada di bot dan disampaikan di
WhatsApp tempat pemilik melihatnya.

**B. Aplikasi meminta server mengirim kode ke WhatsApp otomatis.** Paling mirip bank, tetapi finance-api harus bisa
menyuruh bot mengirim pesan: perlu kunci API bot di finance-api atau tabel antrean yang dipantau bot. Itu
melonggarkan pemisahan finance-api, demi menghemat satu pesan yang diketik pemilik. Ditolak.

**C. Pendaftar pertama menang.** Aplikasi langsung menampilkan QR jika belum ada authenticator. Siapa pun yang lebih
dulu tahu alamat dan nomor bisa mengambil alih, dan pemilik terkunci di luar. Ditolak.

**D. Tetap di terminal (keadaan sekarang).** Ditolak pemilik karena merepotkan.

## 4. Alur pemilik

### Pertama kali

```
Aplikasi: "Masuk"                     WhatsApp (bot)
  Nomor WhatsApp [0812…]
  Kode authenticator [______]
  [Masuk]
  Belum memasang authenticator atau
  ganti HP? → Pasang lewat WhatsApp
          │
          ▼
"Pasang authenticator" 1/2
  Nomor WhatsApp [0812…]
  Kirim  !cashflow  ke bot             Anda: !cashflow
  WhatsApp Anda. [Salin]          →    Bot:  Kode pemasangan Cashflow: 482 913
  Kode dari bot [______]                     Berlaku 10 menit. Jangan berikan ke siapa pun.
  [Lanjut]
          │
          ▼
"Pasang authenticator" 2/2
  [Tambahkan ke Google Authenticator]   ← membuka Google Authenticator langsung
  Atau pindai QR ini dari HP lain [QR]
  Atau ketik kunci: ABCD EFGH … [Salin]
  Kode 6 angka dari authenticator [______]
  [Selesai]
          │
          ▼
Masuk, lalu seperti biasa: berikutnya cukup sidik jari / Face ID.
```

QR di layar HP tidak bisa dipindai oleh HP yang sama, jadi tombol "Tambahkan ke Google Authenticator" (membuka
alamat `otpauth://`) adalah cara utama. QR untuk memasang di HP lain, kunci teks untuk aplikasi yang tidak menangkap
alamat `otpauth://`.

### Ganti authenticator (HP hilang, Google Authenticator terhapus)

Dilakukan dari WhatsApp; aplikasinya sama dengan pemasangan pertama.

| Pemilik mengirim | Keadaan | Bot membalas |
|---|---|---|
| `!cashflow` | Belum ada authenticator | Kode pemasangan (10 menit) |
| `!cashflow` | Sudah ada, tidak ada permintaan ganti | "Authenticator sudah terpasang. Untuk menggantinya, kirim `!cashflow ganti`. Penggantian baru bisa dilakukan 24 jam setelahnya." |
| `!cashflow ganti` | Sudah ada | "Permintaan ganti authenticator dicatat. Mulai <tanggal jam> kirim `!cashflow` untuk mendapat kode. Bukan Anda? Kirim `!cashflow batal`." |
| `!cashflow` | Permintaan ganti belum 24 jam | "Penggantian baru bisa mulai <tanggal jam>. Bukan Anda? Kirim `!cashflow batal`." |
| `!cashflow` | Permintaan ganti sudah 24 jam, belum lewat 72 jam | Kode pemasangan (10 menit) |
| `!cashflow` | Permintaan ganti lewat 72 jam | Permintaan dianggap kedaluwarsa; sama seperti "sudah ada, tidak ada permintaan" |
| `!cashflow batal` | Ada permintaan ganti | Permintaan dibatalkan, kode yang belum dipakai ikut batal |

Selama jeda 24 jam, authenticator lama tetap bisa dipakai untuk masuk. Pemasangan yang berhasil menghapus permintaan
ganti.

Bot hanya menjawab `!cashflow` di chat pribadi. Di grup ia menjawab "Kirim perintah ini lewat chat pribadi."

## 5. Siapa pemiliknya

Bot tidak perlu pengaturan baru. Ia membuat kode untuk JID pengirim; finance-api hanya menerima kode yang JID-nya
sama dengan `FINANCE_API_OWNER_JID`. Orang lain yang mengirim `!cashflow` mendapat kode yang selalu ditolak server.
Data keuangan dari bot juga sudah memakai JID pengirim sebagai pemilik, jadi formatnya (termasuk `@lid`) sama.

Untuk keadaan "sudah ada authenticator", bot memeriksa apakah ada authenticator yang terpasang untuk JID pengirim.
Bagi orang lain jawabannya selalu "belum ada", jadi mereka tidak mengetahui keadaan pemilik.

## 6. Server

### Tabel baru

| Tabel | Isi | Ditulis oleh |
|---|---|---|
| `finance_api_authenticator` | Satu baris: `owner_jid`, `secret` (base32), `enrolled_at`, `reset_requested_at` | finance-api (pasang), bot (`reset_requested_at`) |
| `finance_api_pairings` | `id`, `jid`, `code_hash`, `created_at`, `expires_at`, `used_at`, `enrollment_token_hash`, `pending_secret`, `enrollment_expires_at` | bot (buat, batal), finance-api (pakai) |

- Satu kode aktif per JID: kode baru membatalkan kode lama yang belum dipakai.
- Kode pemasangan 6 angka acak (`secrets`), disimpan sebagai SHA-256, berlaku 10 menit, sekali pakai.
- Bot membatasi 5 kode per JID per jam; lebih dari itu ia menjawab "Terlalu sering, coba lagi nanti."
- `finance_reader` mendapat `SELECT, UPDATE` pada `finance_api_pairings` dan `SELECT, INSERT, UPDATE` pada
  `finance_api_authenticator`, ditambahkan ke `scripts/setup_finance_reader.sh`. Kedua tabel masuk
  `POSTGRES_ONLY_TABLES` di `import_sqlite.py`.
- Rahasia disimpan apa adanya di database. Siapa pun yang bisa membaca database ini sudah bisa membaca semua data
  keuangan, jadi enkripsi dengan kunci di `.env` hanya menambah satu rahasia yang harus dikelola tanpa melindungi
  data yang sebenarnya.

### Endpoint baru

| Endpoint | Isi | Hasil |
|---|---|---|
| `POST /v1/auth/pairing` | `{phone, pairing_code}` | `{enrollment_token, secret, otpauth_uri}` |
| `POST /v1/auth/enroll` | `{enrollment_token, code, device_name?}` | Sama seperti `/v1/auth/login`: `{device_token, access_token, session}` |

`/v1/auth/pairing`:

- Nomor harus sama dengan `FINANCE_API_OWNER_PHONE`, kode harus cocok dengan kode aktif untuk
  `FINANCE_API_OWNER_JID`, belum kedaluwarsa, belum dipakai.
- Salah nomor atau kode menjawab `401 invalid_credentials` dengan pesan yang sama, dan memakai penguncian yang sama
  dengan login (5 kali salah → 15 menit, `429 login_locked`).
- Berhasil: kode ditandai dipakai, rahasia baru dibuat dan disimpan sebagai `pending_secret` bersama hash
  `enrollment_token`, berlaku 10 menit. Authenticator lama **belum** diganti.

`/v1/auth/enroll`:

- Token pemasangan harus sah, belum kedaluwarsa, belum dipakai. Jika tidak: `401 unauthorized`
  ("Pemasangan kedaluwarsa. Minta kode baru lewat WhatsApp.").
- Kode authenticator dicocokkan dengan `pending_secret` (TOTP, ±1 langkah). Salah: `401 invalid_credentials`,
  ikut hitungan penguncian; token pemasangan tetap berlaku sampai kedaluwarsa.
- Berhasil, dalam satu transaksi: baris `finance_api_authenticator` diganti (`owner_jid` dari pengaturan,
  rahasia baru, `enrolled_at`, `reset_requested_at` dikosongkan), `pending_secret` dihapus, langkah TOTP terakhir
  dicatat, semua HP lama dicabut, HP ini diikat, sesi dibuka.

`/v1/auth/login` membaca rahasia dari `finance_api_authenticator`. Jika belum ada authenticator, jawabannya sama
dengan kode salah.

### Pengaturan

| Variabel | Perubahan |
|---|---|
| `FINANCE_API_TOTP_SECRET` | **Dihapus.** Jika masih ada di `.env.finance-api`, diabaikan |
| `FINANCE_API_OWNER_PHONE`, `FINANCE_API_OWNER_JID` | Tetap |

Perintah `manage authenticator` dihapus. `manage cabut-perangkat` tetap.

## 7. Aplikasi Flutter

- Layar "Masuk": tambah tautan "Belum memasang authenticator atau ganti HP? Pasang lewat WhatsApp".
- Rute baru `pasang` dengan dua langkah seperti di bagian 4. Langkah 1 punya tombol salin untuk teks `!cashflow`.
- Langkah 2: tombol "Tambahkan ke Google Authenticator" membuka `otpauth_uri` (paket `url_launcher`; Android perlu
  `<queries>` untuk skema `otpauth`). Jika tidak ada aplikasi yang bisa membukanya: "Tidak ada aplikasi
  authenticator. Pasang Google Authenticator dulu." QR dari `otpauth_uri` (paket `qr_flutter`). Kunci ditampilkan
  per 4 huruf dengan tombol salin.
- Kode 6 angka di langkah 2 langsung dikirim saat lengkap, seperti di layar Masuk.
- Rahasia dan token pemasangan hanya ada di memori selama layar terbuka, tidak disimpan, tidak dicatat. Meninggalkan
  aplikasi ke latar belakang **tidak** membatalkan pemasangan (pemilik harus pindah ke Google Authenticator dan
  WhatsApp), tetapi menutup aplikasi membatalkannya.
- Setelah berhasil, aplikasi menyimpan token perangkat dan lanjut seperti login biasa.

## 8. Log

Tidak pernah mencatat kode pemasangan, rahasia, token, atau nomor. Kejadian dicatat tanpa isi: kode dibuat (bot),
permintaan ganti dibuat atau dibatalkan (bot), pemasangan berhasil atau gagal (finance-api).

## 9. Peralihan

- Migrasi baru setelah `q1a2b3c4d5e6` (jangan ubah migrasi itu; servernya mungkin sudah menjalankannya).
- Jika server sudah memakai `FINANCE_API_TOTP_SECRET`, authenticator lama berhenti berlaku setelah pembaruan karena
  tabelnya masih kosong. Pemilik memasang ulang lewat `!cashflow` (dianggap pemasangan pertama, tanpa jeda), dan
  menghapus entri Cashflow lama di Google Authenticator.
- Bot, finance-api, dan aplikasi diperbarui bersamaan. Bot perlu dibangun ulang karena ada perintah baru.
- Dokumen yang diperbarui: `DEPLOY.md` bagian 9, `docs/CONFIGURATION.md`, `.env.finance-api.example`,
  `CHANGELOG.md`, bantuan perintah bot, dan catatan di `2026-12-17-finance-api-login-design.md` yang menunjuk ke
  dokumen ini.

## 10. Keputusan kecil (pilihan perancang)

- `!cashflow ganti` saat belum ada authenticator diperlakukan seperti `!cashflow` (langsung kode). Saat permintaan
  ganti sudah berjalan, jawabannya sama dengan `!cashflow` di keadaan itu; jamnya tidak diulang dari awal.
- Batas 5 kode per jam dihitung dari baris `finance_api_pairings` milik JID itu dalam satu jam terakhir.
- Tanggal dan jam di pesan bot memakai zona waktu yang sudah dipakai bot untuk pengingat.
- Token pemasangan yang tidak dikenal di `/v1/auth/enroll` tidak ikut hitungan penguncian (256 bit acak, tidak bisa
  ditebak); kode authenticator yang salah ikut.
- `/v1/auth/enroll` mengunci baris `finance_api_authenticator` (`FOR UPDATE`, dibuat jika belum ada) supaya dua
  pemasangan bersamaan tidak saling menimpa.

## 11. Diserahkan ke pembuat

- Letak kode bot (`features/commands/handlers/cashflow.py` atau sejenisnya) dan cara ia mengakses database, mengikuti
  pola handler yang ada.
- Teks persis pesan bot dan layar aplikasi, mengikuti contoh di atas.
- Nama kolom dan indeks tabel.
