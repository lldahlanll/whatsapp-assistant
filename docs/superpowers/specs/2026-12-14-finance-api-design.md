# Desain: API Keuangan untuk Aplikasi Flutter (hanya baca)

- **Tanggal:** 2026-12-14
- **Status:** Disetujui 2026-12-14
- **Ukuran:** Proyek kecil-menengah: satu service baru di repo dan image yang sama
- **Menggantikan:** `2026-12-13-dashboard-monitoring-design.md` (belum pernah dibangun)

## 1. Tujuan

Pemilik mencatat keuangan lewat WhatsApp dan ingin memantau cashflow dari aplikasi Flutter di HP. API ini menyediakan
datanya. Aplikasinya sendiri dirancang terpisah setelah API selesai.

**Berhasil jika:**

- Layar utama aplikasi terisi dengan satu permintaan ke API.
- Angkanya selalu sama dengan jawaban bot untuk data yang sama.
- API tetap menjawab saat bot mati.

**Gagal jika** API bisa mengubah data, membuka data selain keuangan, menampilkan angka berbeda dari bot, atau
mengganggu bot.

## 2. Ruang lingkup

**Keputusan pemilik:** dipakai sendiri, hanya melihat, menggantikan dashboard web, dan diakses lewat domain.

**Tidak termasuk:** mencatat atau mengubah data, banyak pengguna, notifikasi, pengingat, isi percakapan, status bot, dan
aplikasi Flutter.

## 3. Pilihan pendekatan

| Pilihan | Kelebihan | Kekurangan |
|---|---|---|
| A. Ditambahkan ke API bot | Tanpa container baru | Ikut mati saat bot mati; satu proses dengan fitur kirim pesan WhatsApp |
| **B. Container sendiri (dipilih)** | Tetap jalan saat bot mati; akun database hanya bisa membaca | Satu container tambahan |

| Koneksi | Kelebihan | Kekurangan |
|---|---|---|
| Tailscale | API tidak terlihat dari internet | Harus dipasang dan aktif di HP |
| **Domain + HTTPS (dipilih)** | Aplikasi langsung bisa dipakai | Alamatnya terjangkau siapa saja, jadi bergantung pada token |

## 4. Susunan

```
HP (Flutter) ──HTTPS──> Nginx Proxy Manager ──shared_network──> finance-api:8079
                                                                     │ akun finance_reader (hanya baca)
                                                                  wa_net
                                                                     │
                                          bot (akun whatsapp_app) ──> postgres:17
```

- Service `finance-api` memakai image bot, dijalankan dengan `python -m whatsapp_platform.finance_api`.
- Port tidak dibuka di server, termasuk di `127.0.0.1`. Hanya container di `shared_network` yang bisa menjangkaunya.
- PostgreSQL dan bot **tidak** masuk `shared_network`.
- Service ini memakai profil Compose `finance-api`, jadi pemasangan tanpa API tidak terpengaruh dan tidak butuh
  `shared_network`.

## 5. Isi API

Semua endpoint hanya `GET` dan membalas JSON. Selain `/health`, semuanya butuh `Authorization: Bearer <token>`.

### 5.1 `GET /v1/summary?month=2026-12`

Semua isi layar utama. `month` opsional, default bulan berjalan WIB.

```json
{
  "month": "2026-12",
  "generated_at": "2026-12-14T15:30:00+07:00",
  "balance": {
    "total": "12450000.00", "available": "12450000.00", "investment": "0.00",
    "accounts": [{"id": "...", "name": "BCA", "type": "bank", "classification": "available", "balance": "9000000.00"}]
  },
  "cashflow": {"income": "8000000.00", "expense": "3200000.00", "net": "4800000.00"},
  "trend": [{"month": "2026-07", "income": "0.00", "expense": "0.00", "net": "0.00"}],
  "categories": [{"id": "...", "name": "Makan", "icon": "🍜", "total": "1200000.00", "count": 24}],
  "income_categories": [{"id": "...", "name": "Gaji", "icon": "💼", "total": "8000000.00", "count": 1}],
  "budgets": [{"category_id": "...", "category": "Makan", "icon": "🍜", "amount": "1500000.00", "spent": "1080000.00",
               "remaining": "420000.00", "percentage": 72.0, "status": "perhatian"}],
  "recent_transactions": []
}
```

- `balance` selalu saldo saat ini, bukan saldo pada `month`.
- `trend` berisi 6 bulan yang berakhir di `month`, urut dari yang terlama. Bulan tanpa transaksi tetap ada dengan nilai 0.
- `categories` memuat semua kategori pengeluaran, tidak hanya lima teratas seperti laporan bot.
- `income_categories` (ditambahkan 2026-12-16 untuk aplikasi Flutter) berbentuk sama, untuk pemasukan. Jumlah
  `total`-nya sama dengan `cashflow.income`.
- `status` budget memakai teks bot: `aman`, `perhatian`, `hampir habis`, atau `melebihi budget`.
- `id` kategori dipakai untuk membuka daftar transaksinya. Pengeluaran tanpa kategori memakai `"id": null`.
- `recent_transactions` berisi 10 transaksi terakhir dari semua bulan, dengan bentuk seperti 5.2.

### 5.2 `GET /v1/transactions`

Filter opsional yang bisa digabung: `month`, `account_id`, `category_id`, `type` (`income`/`expense`/`transfer`), dan `q`
(keterangan atau nomor transaksi). `limit` default 50, maksimum 100.

```json
{
  "items": [{"id": "TXN-20261214-A1B2C3", "type": "expense", "amount": "25000.00", "description": "kopi",
             "date": "2026-12-14T08:10:00+07:00", "account": "BCA", "transfer_to_account": null,
             "category": "Makan", "icon": "🍜"}],
  "next_cursor": "..."
}
```

- `id` adalah nomor transaksi yang dikenal bot. Transaksi lama tanpa nomor memakai ID internalnya.
- Halaman berikutnya memakai `cursor`, bukan nomor halaman, supaya transaksi baru tidak membuat baris terlewat atau dobel.
  `next_cursor` bernilai `null` di halaman terakhir.
- Filter `account_id` ikut menampilkan transfer **masuk** ke rekening itu.
- `%` dan `_` di `q` dicari sebagai huruf biasa.
- Transaksi yang dibatalkan, dihapus, dan pembalikannya tidak tampil, sama seperti di bot.

### 5.3 `GET /v1/filters`

Daftar rekening dan kategori untuk pilihan filter. Rekening yang sudah dihapus tetap ada dengan `"active": false`, karena
transaksinya masih bisa dicari.

### 5.4 `GET /health`

Tanpa token. 200 jika database terjangkau, selain itu 503. Tidak memuat detail apa pun.

### 5.5 Aturan bersama

- **Uang dikirim sebagai teks** dengan 2 desimal, supaya tidak menjadi bilangan pecahan biner di aplikasi.
- **Waktu** memakai ISO 8601 dengan offset WIB. Batas bulan mengikuti `APP_TIMEZONE`, sama dengan bot.
- **Galat** berbentuk `{"error": {"code": "...", "message": "..."}}` dengan pesan berbahasa Indonesia.
- Perubahan yang merusak aplikasi lama memakai awalan baru (`/v2`). Menambah field di `/v1` boleh.

## 6. Menjaga angka tetap sama

- Saldo, ringkasan bulanan, kategori, dan progres budget memakai `SQLAlchemyFinanceRepository` yang dipakai bot.
- API tidak memakai `FinanceService`, karena beberapa fungsi "baca" di sana menulis kategori bawaan dan menyalin budget.
- **Budget berulang:** bot baru menyalinnya ke bulan baru saat fitur budget dipakai. Aturan pemilihannya dipisahkan menjadi
  satu fungsi tanpa penulisan. Bot memakainya untuk menyimpan, API untuk menampilkan. Hanya berlaku untuk bulan berjalan.
- Tren dan pencarian transaksi butuh query baru di repository, dengan aturan pengecualian dan batas bulan yang sama.

## 7. Keamanan

> **Diganti 2026-12-17:** token tunggal digantikan login nomor + authenticator dengan sesi seperti aplikasi bank.
> Lihat `2026-12-17-finance-api-login-design.md`. Bagian token di bawah hanya catatan sejarah.

**Token.** Satu token acak 256 bit, ditempel sekali di aplikasi. Server hanya menyimpan hash SHA-256-nya. Skrip
`scripts/finance_api_token.sh` membuat token, menampilkannya **satu kali**, dan mencetak baris hash untuk file pengaturan.
Mengganti token membuat HP lama langsung tidak bisa masuk setelah service di-restart.

Token sepanjang ini tidak mungkin ditebak, jadi tidak ada penguncian setelah gagal. Penguncian justru bisa dipakai orang
lain untuk memblokir pemilik.

**Akun database `finance_reader`:**

- Hanya punya hak `SELECT` pada `finance_accounts`, `finance_categories`, `finance_transactions`, dan `finance_budgets`.
  Pesan, memori AI, dan log audit tidak bisa dibaca.
- Transaksinya selalu hanya-baca dan setiap query dibatasi 10 detik.
- Dibuat `scripts/setup_finance_reader.sh`, yang aman dijalankan berulang. Skrip init PostgreSQL tidak cukup karena tidak
  berjalan pada database yang sudah ada.

**Lainnya:**

- `.env.finance-api` terpisah dari `.env.docker`, jadi API key AI dan akun database bot tidak masuk ke container ini.
  File itu ditambahkan ke `.gitignore`.
- Volume bot, yang berisi sesi WhatsApp, tidak dipasang di container ini.
- Semua jawaban memakai `Cache-Control: no-store`. CORS dan halaman dokumentasi dimatikan.
- Log memuat endpoint dan status, tanpa token, nominal, atau kata kunci pencarian. Log akses Nginx Proxy Manager tetap
  mencatat alamat lengkap termasuk `q`, dan hanya ada di server pemilik.

**Risiko yang diterima:** siapa pun yang memegang token bisa melihat seluruh data keuangan sampai token diganti. Nama
subdomain juga terlihat publik lewat catatan sertifikat HTTPS, jadi kerahasiaannya bukan pengaman.

## 8. Pengaturan dan deploy

| Variabel di `.env.finance-api` | Keterangan |
|---|---|
| `FINANCE_API_DATABASE_URL` | Akun `finance_reader` |
| `FINANCE_API_TOKEN_SHA256` | Hash token, 64 karakter heksadesimal |
| `FINANCE_API_OWNER_JID` | ID pemilik persis seperti di database, misalnya `628...@s.whatsapp.net` |
| `APP_TIMEZONE` | Harus sama dengan bot, default `Asia/Jakarta` |

- Service menolak jalan jika ada yang kosong atau salah format, dengan pesan yang menyebut nama variabelnya.
- `deploy.sh` memperbarui `finance-api` setelah migrasi bot berhasil, termasuk saat `--rollback`, jika `.env.finance-api`
  ada. Kegagalannya hanya menjadi peringatan, misalnya saat rollback ke image yang belum
  memuat API ini.
- `DEPLOY.md` memuat langkah subdomain dan sertifikat di Nginx Proxy Manager. Langkah itu dilakukan pemilik karena butuh
  login admin.
- **Pemulihan backup berubah:** backup dibuat dengan `--no-privileges`, jadi setelah pemulihan `setup_finance_reader.sh`
  dijalankan ulang. API juga harus dihentikan dulu, karena PostgreSQL menolak mengganti nama database yang masih
  dipakai.

## 9. Saat ada masalah

| Kondisi | Jawaban |
|---|---|
| Token salah atau tidak ada | 401, pesannya sama untuk keduanya |
| Filter atau bulan tidak sah | 422 yang menyebut nama parameternya |
| Database mati | 503, lalu pulih sendiri tanpa restart |
| Galat lain | 500 umum; detail hanya di log |
| Pemilik belum punya data | 200 dengan saldo 0 dan daftar kosong |
| Bot mati | Normal; data terakhir tetap tampil |

## 10. Pengujian

Memakai PostgreSQL sungguhan dan akun `finance_reader` sungguhan.

- **Hanya baca:** `INSERT`, `UPDATE`, dan `DELETE` ditolak database, dan tabel pesan tidak bisa dibaca. Memanggil semua
  endpoint tidak mengubah isi tabel mana pun.
- **Angka sama:** saldo, ringkasan, dan budget dibandingkan dengan hasil `FinanceService` pada data yang sama, termasuk
  transfer, pembatalan, penghapusan, dan transaksi di sekitar tengah malam WIB.
- **Budget berulang** tampil di awal bulan tanpa tersimpan, dan test budget bot tetap lulus.
- **Halaman transaksi:** semua baris muncul tepat sekali, termasuk saat beberapa transaksi berwaktu sama dan saat ada
  transaksi baru di antara dua halaman.
- **Keamanan:** setiap endpoint selain `/health` menolak tanpa token, data pemilik lain tidak pernah tampil, dan log tidak
  memuat token atau kata kunci.
- **Gangguan:** database mati lalu hidup lagi.
- **Deploy:** dijalankan di project Compose terpisah, termasuk pemulihan backup dengan langkah yang baru.

## 11. Keputusan teknis penulis

Boleh dikoreksi: FastAPI, port 8079, satu endpoint ringkasan, tren 6 bulan, 50 transaksi per halaman, uang sebagai teks,
token tunggal tanpa kedaluwarsa, dan tanpa status bot.
