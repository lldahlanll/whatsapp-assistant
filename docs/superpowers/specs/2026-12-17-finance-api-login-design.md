# Desain: Login aplikasi Cashflow dengan nomor, authenticator, dan biometrik

Tanggal: 2026-12-17. Menggantikan bagian "Token" di `2026-12-14-finance-api-design.md`.

## 1. Tujuan

Token panjang yang ditempel sekali diganti cara masuk seperti aplikasi bank:

- Masuk pertama kali dengan nomor WhatsApp pemilik dan kode 6 digit dari aplikasi authenticator (TOTP).
- Setelah itu cukup sidik jari atau Face ID. Jika biometrik gagal, dibatalkan, atau sidik jari di HP berubah, kembali
  ke nomor dan kode authenticator.
- Tidak ada data keuangan yang disimpan di HP.

## 2. Model sesi (mengikuti aplikasi bank)

Ada dua lapis, sama seperti aplikasi bank:

**Pengikatan perangkat.** Login berhasil mengikat satu HP dan memberinya *token perangkat* (256 bit acak). Aplikasi
menyimpannya di Keystore/Keychain yang hanya terbuka dengan biometrik.

- Hanya **satu HP aktif**. Login di HP lain langsung mencabut HP sebelumnya.
- Berakhir saat pemilik menekan Keluar, login di HP lain, dicabut dari server, atau **90 hari tidak dipakai**.
- Sidik jari baru di HP membuat kunci Keystore tidak berlaku (diatur aplikasi), jadi harus login ulang.

**Sesi pemakaian.** Setelah biometrik, aplikasi menukar token perangkat dengan *token akses* untuk satu sesi.

- Berakhir setelah **5 menit tanpa aktivitas** atau **30 menit sejak dibuka**, mana yang lebih dulu. Lalu cukup
  biometrik lagi, bukan kode authenticator.
- Hanya satu sesi: membuka sesi baru menutup sesi sebelumnya.
- Aplikasi menutup sesinya sendiri saat ditinggal ke latar belakang (diatur di aplikasi).

Server hanya menyimpan hash SHA-256 kedua token, jadi isi database tidak bisa dipakai untuk masuk.

## 3. Endpoint

Semua jawaban tetap `{"error": {"code", "message"}}` untuk galat dan `Cache-Control: no-store`.

| Endpoint | Pengenal | Hasil |
|---|---|---|
| `POST /v1/auth/login` `{phone, code, device_name?}` | - | Ikat HP ini, cabut HP lain, buka sesi. `{device_token, access_token, session}` |
| `POST /v1/auth/session` | `Bearer <token perangkat>` | Sesi baru. `{access_token, session}` |
| `DELETE /v1/auth/session` | `Bearer <token akses>` | Tutup sesi (kunci aplikasi). 204 |
| `DELETE /v1/auth/device` | `Bearer <token akses>` | Keluar: cabut HP ini dan sesinya. 204. Hanya token dari sesi terakhir HP itu (boleh sudah habis); token yang lebih lama dijawab `session_expired` |
| `GET /v1/summary`, `/v1/transactions`, `/v1/filters` | `Bearer <token akses>` | Seperti sebelumnya; setiap permintaan memperpanjang batas 5 menit |
| `GET /health` | - | Tidak berubah |

`session` berisi `idle_timeout_seconds` (300) dan `expires_at` (batas 30 menit), supaya aplikasi tahu kapan harus
meminta biometrik lagi.

**Jawaban 401**, dengan kode yang menentukan langkah aplikasi:

| Kode | Arti | Langkah aplikasi |
|---|---|---|
| `session_expired` | Token akses sah, tetapi sesinya habis atau sudah ditutup | Minta biometrik, buka sesi baru |
| `unauthorized` | Token tidak dikenal, atau HP sudah dicabut | Kembali ke layar nomor + kode |

Login yang salah menjawab `401 invalid_credentials` dengan pesan yang sama untuk nomor salah dan kode salah, supaya
nomor pemilik tidak bisa ditebak. Saat terkunci: `429 login_locked` dengan `Retry-After`.

## 4. Kode authenticator

- TOTP standar (RFC 6238): SHA-1, 6 digit, 30 detik. Cocok dengan Google Authenticator, Authy, dan sejenisnya.
- Kode dari satu langkah sebelum dan sesudahnya juga diterima, untuk jam HP yang sedikit meleset.
- Kode yang sudah pernah dipakai ditolak (langkah waktu terakhir disimpan), jadi kode yang terintip tidak bisa diulang.
- **Penguncian:** setiap 5 kali salah mengunci login: 15 menit, lalu dua kali lebih lama setiap kali (30 menit, 1 jam,
  ...) sampai paling lama 24 jam. Hitungan baru kembali ke 0 setelah login berhasil. Kode 6 digit bisa ditebak, berbeda
  dengan token 256 bit; kunci yang tetap 15 menit masih memberi sekitar 480 tebakan sehari tanpa akhir, sedangkan
  dengan kunci yang memanjang hanya sekitar 5 sehari. Konsekuensinya orang lain bisa membuat login terkunci lama, juga
  dengan nomor yang salah. Karena itu pemilik bisa membukanya kapan saja dari server:
  `docker exec whatsapp-finance-api python -m whatsapp_platform.finance_api.manage buka-kunci`.
- Nomor diterima dalam bentuk `0812…`, `+62812…`, atau `62812…`, lalu dibandingkan dengan `FINANCE_API_OWNER_PHONE`.

Rahasia authenticator dibuat oleh `python -m whatsapp_platform.finance_api.manage authenticator`, yang menampilkan QR di
terminal, meminta satu kode untuk memastikan sudah terpasang, lalu mencetak baris untuk `.env.finance-api`.

## 5. Penyimpanan

Tiga tabel baru, satu-satunya yang boleh ditulis akun `finance_reader` (`SELECT`, `INSERT`, `UPDATE`). Empat tabel
keuangan tetap hanya `SELECT`. Akun ini tetap hanya-baca secara bawaan; hanya kode login yang membuka transaksi
`READ WRITE`, dan hak akses tetap menolak tulisan ke tabel lain.

| Tabel | Isi |
|---|---|
| `finance_api_devices` | id, hash token, nama HP, dibuat, terakhir dipakai, dicabut |
| `finance_api_sessions` | id, HP, hash token, dibuat, aktivitas terakhir, berakhir |
| `finance_api_login_state` | Satu baris: jumlah gagal, terkunci sampai, langkah TOTP terakhir |

HP hilang: `docker exec whatsapp-finance-api python -m whatsapp_platform.finance_api.manage cabut-perangkat` mencabut
semua HP dan sesinya saat itu juga, tanpa restart.

## 6. Pengaturan

| Variabel | Keterangan |
|---|---|
| `FINANCE_API_OWNER_PHONE` | Nomor pemilik, angka saja dengan kode negara, mis. `6281234567890` |
| `FINANCE_API_TOTP_SECRET` | Rahasia authenticator (base32), dari perintah di atas |
| `FINANCE_API_TOKEN_SHA256` | **Dihapus.** Token lama tidak berlaku lagi |

## 7. Log

Tidak pernah mencatat nomor, kode, atau token. Login dicatat sebagai kejadian (`berhasil`, `salah`, `terkunci`) beserta
id HP, tanpa isi.

## 8. Peralihan

Server dan aplikasi harus diperbarui bersamaan: setelah server baru jalan, aplikasi versi token tidak bisa masuk lagi.
