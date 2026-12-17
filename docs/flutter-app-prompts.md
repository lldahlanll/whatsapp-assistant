# Prompt Pembangunan Aplikasi Flutter "Cashflow"

Aplikasi HP pribadi untuk **melihat** data keuangan yang dicatat lewat bot WhatsApp. Hanya membaca; mencatat tetap lewat
WhatsApp. Dipakai satu orang.

**Cara pakai:** jalankan Claude Code di folder kosong di Mac, kirim **Prompt 0** dulu, lalu prompt berikutnya satu per
satu. Setelah tiap prompt, jalankan aplikasinya (`flutter run`) dan cek hasilnya sebelum lanjut.

**Jangan pernah menempel nomor HP, kode authenticator, atau token ke prompt.** Semuanya dimasukkan lewat layar aplikasi.

**Sudah membuat Prompt 0 versi lama (layar token)?** Server tidak lagi menerima token tunggal. Lanjutkan saja dengan
**Prompt 0b**: prompt itu mengganti layar token dengan login nomor + authenticator dan kunci biometrik.

## Peta fitur dan API

| # | Fitur | Layar | API | Status API |
|---|---|---|---|---|
| 0 | Fondasi: project, model, klien API | - | `GET /health` | Siap |
| 0b | Login nomor + authenticator, kunci biometrik | Masuk, Kunci | `/v1/auth/login`, `/v1/auth/session`, `/v1/auth/device` | Siap |
| 1 | Saldo total dan per rekening | Beranda | `/v1/summary` → `balance` | Siap |
| 2 | Cashflow bulanan dan pemilih bulan | Beranda | `/v1/summary?month=YYYY-MM` → `cashflow` | Siap |
| 3 | Grafik tren 6 bulan | Beranda | `/v1/summary` → `trend` | Siap |
| 4 | Pengeluaran per kategori | Beranda | `/v1/summary` → `categories` | Siap |
| 4b | Pemasukan per kategori | Beranda | `/v1/summary` → `income_categories` | Siap |
| 5 | Progres budget | Beranda | `/v1/summary` → `budgets` | Siap |
| 6 | Transaksi terbaru | Beranda | `/v1/summary` → `recent_transactions` | Siap |
| 7 | Riwayat transaksi (gulir tanpa akhir) | Transaksi | `GET /v1/transactions` | Siap |
| 8 | Saringan dan pencarian | Transaksi | `/v1/transactions?...` + `GET /v1/filters` | Siap |
| 9 | Ketuk kategori/rekening → transaksinya | Beranda → Transaksi | `/v1/transactions?category_id=` / `account_id=` | Siap |
| 10 | Pengaturan, keluar, dan penanganan galat | Pengaturan | semua | Siap |

---

## Prompt 0: Fondasi project dan kontrak API

```
Buat aplikasi Flutter baru bernama "cashflow" (Android dan iOS) untuk melihat data keuangan pribadi dari API saya.
Aplikasi ini HANYA MEMBACA data. Tidak ada fitur tambah/ubah/hapus. Bahasa antarmuka: Indonesia.

Pilihan teknis (boleh disesuaikan kalau ada alasan kuat):
- Flutter stabil terbaru, Material 3, tema terang dan gelap mengikuti sistem.
- State: flutter_riverpod. Navigasi: go_router. HTTP: dio. Grafik: fl_chart.
- Format angka dan tanggal: intl dengan locale id_ID.
- Rahasia login (dibangun di Prompt 0b) hanya di Keychain/Keystore atau di memori, tidak pernah di SharedPreferences,
  log, atau kode.
- Struktur folder per fitur: lib/core (api, format, theme), lib/features/<fitur>/{data,ui}.
- Android: pastikan izin INTERNET ada di AndroidManifest utama (bukan hanya debug).

KONTRAK API
Base URL: https://assistant.ephinu.my.id
- Endpoint data semuanya GET dan membalas JSON. Endpoint login (/v1/auth/...) dijelaskan di Prompt 0b.
- Semua endpoint selain /health dan POST /v1/auth/login butuh header: Authorization: Bearer <token akses>
- Uang SELALU berupa string dengan 2 desimal, contoh "12450000.00". Jangan parse ke double. Parse ke
  Decimal (paket `decimal`) atau ke int rupiah dengan membuang ".00". Tampilkan sebagai "Rp12.450.000".
- Waktu: ISO 8601 dengan offset WIB, contoh "2026-12-14T08:10:00+07:00". Tampilkan dalam WIB apa adanya,
  jangan dikonversi ke zona waktu HP.
- Bulan: string "YYYY-MM".
- Galat selalu berbentuk: {"error": {"code": "...", "message": "..."}} dengan message berbahasa Indonesia.
  - 401 code "session_expired": sesi habis (5 menit diam atau 30 menit). Buka kunci dengan biometrik lagi.
  - 401 code "unauthorized": tidak ada token, token tidak dikenal, atau HP sudah dicabut. Login ulang.
  - 422 code "invalid_parameter": parameter salah.
  - 503 code "database_unavailable": coba lagi nanti.
  - 500 code "internal_error".
- Menambah field baru di /v1 bisa terjadi kapan saja: parsing JSON harus mengabaikan field yang tidak dikenal,
  dan field list yang tidak ada dianggap list kosong.

Endpoint:
1. GET /health  (tanpa token) → 200 {"status":"ok"}, atau 503 kalau database mati.
2. GET /v1/summary?month=YYYY-MM  (month opsional, default bulan berjalan WIB)
   {
     "month": "2026-12",
     "generated_at": "2026-12-14T15:30:00+07:00",
     "balance": {
       "total": "12450000.00", "available": "12450000.00", "investment": "0.00",
       "accounts": [{"id": "uuid", "name": "BCA", "type": "bank", "classification": "available", "balance": "9000000.00"}]
     },
     "cashflow": {"income": "8000000.00", "expense": "3200000.00", "net": "4800000.00"},
     "trend": [{"month": "2026-07", "income": "0.00", "expense": "0.00", "net": "0.00"}],
     "categories": [{"id": "uuid atau null", "name": "Makan", "icon": "🍜 atau null", "total": "1200000.00", "count": 24}],
     "budgets": [{"category_id": "uuid", "category": "Makan", "icon": "🍜", "amount": "1500000.00",
                  "spent": "1080000.00", "remaining": "420000.00", "percentage": 72.0, "status": "perhatian"}],
     "recent_transactions": [ <Transaction>, ... maksimal 10 ]
   }
   - type rekening: cash | bank | ewallet | savings | deposit | investment
   - classification: available | investment
   - balance SELALU saldo hari ini, tidak ikut parameter month.
   - trend: tepat 6 bulan yang berakhir di month, urut dari terlama; bulan kosong bernilai 0.
   - categories: kategori PENGELUARAN bulan itu, urut dari total terbesar. id null = "tanpa kategori".
   - status budget: "aman" | "perhatian" | "hampir habis" | "melebihi budget". percentage bisa > 100.
   - recent_transactions: 10 transaksi terakhir dari SEMUA bulan (tidak ikut month).
3. GET /v1/transactions?month=&account_id=&category_id=&type=&q=&cursor=&limit=
   Semua parameter opsional dan bisa digabung. type: income | expense | transfer. limit default 50, maks 100.
   q mencari di keterangan atau nomor transaksi (maks 100 karakter).
   {"items": [ <Transaction> ], "next_cursor": "string atau null"}
   - Halaman berikutnya: kirim ulang filter yang sama + cursor=<next_cursor>. null = halaman terakhir.
   - Filter account_id juga memuat transfer MASUK ke rekening itu.
4. GET /v1/filters
   {"accounts": [{"id": "uuid", "name": "BCA", "type": "bank", "active": true}],
    "categories": [{"id": "uuid", "name": "Makan", "icon": "🍜", "type": "expense"}]}
   - active false = rekening sudah dihapus tapi transaksinya masih bisa dicari.
   - type kategori: income | expense.

<Transaction> = {"id": "TXN-20261214-A1B2C3", "type": "expense", "amount": "25000.00", "description": "kopi atau null",
                 "date": "2026-12-14T08:10:00+07:00", "account": "BCA atau null",
                 "transfer_to_account": "GoPay atau null", "category": "Makan atau null", "icon": "🍜 atau null"}
   - amount selalu positif; arah ditentukan oleh type.

YANG DIBANGUN DI PROMPT INI
1. Project, dependensi, tema, router, dan model Dart untuk SEMUA bentuk JSON di atas (fromJson null-safe).
2. ApiClient (dio) dengan base URL di atas, timeout 15 detik, dan pemetaan galat ke satu kelas
   ApiException(code, message, statusCode). Galat jaringan → pesan "Tidak bisa terhubung ke server."
   Header Bearer diambil dari satu antarmuka AccessTokenProvider; isinya dibangun di Prompt 0b.
3. Helper format: formatRupiah(String) → "Rp12.450.000" (negatif "-Rp25.000"), versi ringkas "12,4 jt" untuk
   grafik, formatTanggal → "14 Des 2026, 08.10", namaBulan("2026-12") → "Desember 2026".
4. Kerangka navigasi bawah: Beranda, Transaksi, Pengaturan (isi Beranda dan Transaksi cukup placeholder dulu).
   Layar Masuk dan Kunci dibangun di Prompt 0b; untuk sekarang aplikasi langsung membuka Beranda.
5. Unit test untuk parsing model (pakai contoh JSON di atas) dan untuk formatRupiah.
Jalankan `flutter analyze` dan `flutter test` sampai bersih.
```

---

## Prompt 0b: Login nomor + authenticator dan kunci biometrik

```
Bangun cara masuk seperti aplikasi bank. Jika ada layar token dari versi sebelumnya, hapus layar itu, hapus token
lama dari secure storage saat aplikasi pertama kali dibuka, dan hapus semua kodenya.

Cara kerjanya:
- Masuk pertama kali: nomor WhatsApp pemilik + kode 6 digit dari aplikasi authenticator (Google Authenticator dsb.).
  Server mengikat HP ini dan memberi token perangkat. Login di HP lain mencabut HP ini.
- Setelah itu cukup sidik jari atau Face ID: token perangkat ditukar dengan token akses untuk satu sesi.
- Sesi berakhir setelah 5 menit tanpa aktivitas atau 30 menit sejak dibuka; lalu cukup biometrik lagi.

API (base URL sama, galat tetap {"error": {"code", "message"}}):
1. POST /v1/auth/login  body {"phone": "081234567890", "code": "123456", "device_name": "iPhone 15"}
   - phone boleh "0812…", "+62812…", atau "62812…". code tepat 6 digit angka. device_name opsional, maks 60 karakter.
   - 200 → {"device_token": "...", "access_token": "...",
            "session": {"idle_timeout_seconds": 300, "expires_at": "2026-12-17T10:30:00+07:00"}}
   - 401 "invalid_credentials": "Nomor atau kode salah." (nomor salah dan kode salah sengaja tidak dibedakan)
   - 429 "login_locked" dengan header Retry-After (detik). Setiap 5 kode salah mengunci login, mulai 15 menit dan
     makin lama sampai 24 jam. Tampilkan message dari server.
   - 422 "invalid_parameter": bentuk isian salah.
2. POST /v1/auth/session  header Authorization: Bearer <device_token>
   - 200 → {"access_token": "...", "session": {...}}. Membuka sesi baru menutup sesi sebelumnya.
   - 401 "unauthorized" → HP sudah dicabut atau 90 hari tidak dipakai: hapus token perangkat, ke layar Masuk.
3. DELETE /v1/auth/session  Bearer <access_token> → 204. Mengunci aplikasi; HP tetap terikat.
4. DELETE /v1/auth/device  Bearer <access_token> → 204. Keluar: HP ini dicabut.
   Hanya token akses dari sesi terakhir yang diterima. Jika dijawab 401 "session_expired", buka sesi dulu lalu ulangi.
5. Endpoint data (/v1/summary, /v1/transactions, /v1/filters) memakai Bearer <access_token>. Setiap permintaan
   memperpanjang batas 5 menit.
   - 401 "session_expired" → minta biometrik, POST /v1/auth/session, ulangi permintaan itu sekali.
   - 401 "unauthorized" → hapus token perangkat, ke layar Masuk dengan pesan dari server.

YANG DIBANGUN
1. Penyimpanan: token perangkat di Keychain/Keystore dengan kunci yang hanya terbuka lewat biometrik dan menjadi tidak
   berlaku saat sidik jari atau wajah baru didaftarkan:
   - iOS: access control biometryCurrentSet.
   - Android: setUserAuthenticationRequired(true) + setInvalidatedByBiometricEnrollment(true).
   Pakai paket yang benar-benar mendukung ini (mis. biometric_storage, atau local_auth + flutter_secure_storage bila
   versinya mendukung) dan jelaskan pilihannya. Token akses HANYA di memori, tidak pernah ditulis ke disk.
   Tambahkan izin yang dibutuhkan (NSFaceIDUsageDescription di iOS, USE_BIOMETRIC di Android, FlutterFragmentActivity).
2. Layar Masuk: kolom nomor HP (keyboard angka), kolom kode 6 digit (keyboard angka, autofill kode sekali pakai),
   tombol "Masuk". device_name diisi nama model HP. Saat 429, nonaktifkan tombol dengan hitung mundur dari
   Retry-After. Setelah berhasil, minta biometrik sekali untuk menyimpan token perangkat, lalu buka Beranda.
3. Layar Kunci: muncul saat aplikasi dibuka dan token perangkat ada. Langsung minta biometrik. Berhasil →
   POST /v1/auth/session → kembali ke layar terakhir. Batal atau gagal → tombol "Coba lagi" dan "Masuk dengan nomor
   dan kode". Kunci tidak berlaku lagi (biometrik HP berubah) → hapus token perangkat, ke layar Masuk.
4. AuthController (Riverpod) dengan status: belum masuk, terkunci, terbuka. Ia mengisi AccessTokenProvider dari
   Prompt 0. ApiClient menangani 401 seperti aturan di atas. Beberapa permintaan yang sama-sama dapat
   session_expired hanya memicu SATU permintaan biometrik, lalu semuanya diulang sekali.
5. Kunci otomatis (DELETE /v1/auth/session, abaikan galatnya, lalu layar Kunci):
   - segera saat aplikasi pindah ke latar belakang,
   - setelah 5 menit tanpa sentuhan,
   - saat waktu expires_at tercapai.
   Samarkan isi layar di app switcher.
6. Router: belum masuk → Masuk; terkunci → Kunci; terbuka → Beranda dan seterusnya.
7. Jangan pernah mencetak nomor, kode, atau token ke log, termasuk log dio.
8. Tes dengan API palsu: login berhasil, 401 dan 429; session_expired memicu satu buka kunci lalu satu kali coba
   ulang; unauthorized kembali ke layar Masuk; kunci otomatis setelah 5 menit diam.
Jalankan `flutter analyze` dan `flutter test` sampai bersih.
```

## Prompt 1: Beranda, kartu saldo

```
Isi layar Beranda. Data dari GET /v1/summary (sudah ada modelnya).
- Buat provider summaryProvider(month) yang memanggil /v1/summary?month=<month>. month default bulan berjalan.
- Beranda bisa ditarik untuk memuat ulang (pull to refresh). Tampilkan "Diperbarui <generated_at>" kecil di atas.
- Kartu Saldo: saldo total besar, di bawahnya "Siap pakai" (available) dan "Investasi" (investment).
  Sembunyikan baris Investasi kalau nilainya 0.
- Ketuk kartu → bentangkan daftar rekening: ikon sesuai type (cash, bank, ewallet, savings, deposit, investment),
  nama, saldo. Urut dari saldo terbesar. Saldo negatif berwarna merah.
- Ingat: saldo adalah saldo hari ini, jadi beri label "Saldo saat ini" agar tidak tertukar dengan bulan yang dipilih.
- Keadaan kosong (tidak ada rekening): "Belum ada rekening. Buat lewat WhatsApp: !finance rekening baru ..."
- Saat memuat: skeleton. Saat galat: pesan dari server + tombol "Coba lagi".
```

## Prompt 2: Cashflow bulanan dan pemilih bulan

```
Di Beranda, di bawah kartu saldo, tambahkan pemilih bulan dan kartu cashflow. Data: /v1/summary?month=YYYY-MM → cashflow.
- Pemilih bulan: "‹ Desember 2026 ›". Panah kanan nonaktif di bulan berjalan. Ketuk nama bulan → pilih bulan/tahun.
- Mengganti bulan memuat ulang summary untuk bulan itu. Simpan bulan terpilih di provider supaya semua bagian
  Beranda (cashflow, tren, kategori, budget) memakai bulan yang sama.
- Kartu cashflow: Pemasukan (hijau), Pengeluaran (merah), Selisih (hijau jika ≥ 0, merah jika < 0, dengan tanda +/-).
- Ketuk Pemasukan → buka layar Transaksi dengan filter month=<bulan> & type=income. Ketuk Pengeluaran → type=expense.
  (Layar Transaksi dibangun di Prompt 7; untuk sekarang cukup siapkan rute dengan parameter query.)
```

## Prompt 3: Grafik tren 6 bulan

```
Di Beranda tambahkan kartu "Tren 6 bulan". Data: /v1/summary → trend (6 item, urut dari terlama).
- Grafik batang berpasangan per bulan (fl_chart): pemasukan hijau, pengeluaran merah. Label sumbu X nama bulan
  pendek ("Jul", "Agu", ...). Sumbu Y memakai format ringkas ("2 jt").
- Bulan yang sedang dipilih (item terakhir) disorot.
- Ketuk batang → tooltip: bulan, pemasukan, pengeluaran, selisih dalam rupiah penuh. Ketuk lama → pindah Beranda
  ke bulan itu.
- Kalau semua nilai 0, tampilkan teks "Belum ada transaksi dalam 6 bulan ini" alih-alih grafik kosong.
```

## Prompt 4: Kategori pengeluaran dan pemasukan

```
Di Beranda tambahkan kartu "Per kategori" dengan dua tab: "Pengeluaran" dan "Pemasukan".
Data:
- Pengeluaran: /v1/summary → categories (sudah tersedia).
- Pemasukan: /v1/summary → income_categories, bentuknya sama persis dengan categories:
  [{"id": "uuid|null", "name": "...", "icon": "...|null", "total": "0.00", "count": 0}], berisi kategori PEMASUKAN
  bulan itu, urut dari total terbesar. Totalnya sama dengan cashflow.income. Tambahkan ke model Summary
  (tidak ada → list kosong). List kosong: "Belum ada pemasukan bulan ini."
Tampilan tiap tab:
- Diagram donat di atas (maks 6 irisan; sisanya digabung "Lainnya"), lalu daftar semua kategori: ikon, nama,
  jumlah transaksi, total, dan persentase dari total tab itu, dengan bar horizontal.
- id null tampil sebagai "Tanpa kategori".
- Di tab Pengeluaran, tampilkan juga baris kecil "X% dari pemasukan bulan ini" (expense / income dari cashflow)
  bila income > 0, sebagai bahan analisa.
- Ketuk kategori → layar Transaksi dengan filter month=<bulan> & category_id=<id> (tidak bisa diketuk jika id null).
```

## Prompt 5: Progres budget

```
Di Beranda tambahkan kartu "Budget". Data: /v1/summary → budgets.
- Tiap budget: ikon, nama kategori, "Rp1.080.000 dari Rp1.500.000", sisa, dan progress bar.
- Warna menurut status dari server (jangan hitung ulang): "aman" hijau, "perhatian" kuning, "hampir habis" oranye,
  "melebihi budget" merah. Tampilkan status sebagai chip. percentage bisa > 100: bar penuh, angka tetap ditampilkan.
- Urutkan: melebihi budget, hampir habis, perhatian, aman.
- Ketuk → layar Transaksi dengan month=<bulan> & category_id=<category_id> & type=expense.
- Kosong: "Belum ada budget bulan ini. Atur lewat WhatsApp: !finance budget makan 1jt".
```

## Prompt 6: Transaksi terbaru di Beranda

```
Di bagian bawah Beranda tambahkan "Transaksi terbaru". Data: /v1/summary → recent_transactions (maks 10, semua bulan).
- Buat widget TransactionTile yang dipakai ulang di layar Transaksi nanti:
  - Kiri: ikon kategori (emoji) atau ikon panah untuk transfer.
  - Tengah: keterangan (atau nama kategori bila keterangan null), di bawahnya "BCA · 14 Des, 08.10".
    Transfer: "BCA → GoPay".
  - Kanan: nominal. income "+Rp…" hijau, expense "-Rp…" merah, transfer "Rp…" abu-abu.
- Ketuk tile → bottom sheet detail: semua field termasuk nomor transaksi (id) dengan tombol salin, dan catatan
  "Untuk mengubah atau menghapus, kirim nomor ini ke bot WhatsApp."
- Tombol "Lihat semua →" membuka tab Transaksi tanpa filter.
```

## Prompt 7: Layar riwayat transaksi

```
Bangun layar Transaksi. Data: GET /v1/transactions.
- Daftar memakai TransactionTile, dikelompokkan per tanggal dengan header "Senin, 14 Desember 2026".
- Muat 50 item pertama; saat menggulir mendekati bawah, muat halaman berikutnya dengan cursor=next_cursor dan filter
  yang SAMA. Berhenti saat next_cursor null dan tampilkan "Sudah semua". Cegah permintaan ganda saat sedang memuat.
- Pull to refresh mengulang dari halaman pertama.
- Layar menerima filter awal dari parameter rute (month, account_id, category_id, type), dipakai oleh Beranda.
- Kosong: "Tidak ada transaksi yang cocok." Galat halaman berikutnya: tampilkan tombol "Coba lagi" di bawah daftar
  tanpa menghapus item yang sudah tampil.
- Tes widget untuk paging: dua halaman palsu, pastikan tidak ada item dobel dan berhenti di next_cursor null.
```

## Prompt 8: Saringan dan pencarian

```
Di layar Transaksi tambahkan saringan dan pencarian.
- Kolom cari di atas: kirim sebagai q (maks 100 karakter), dengan jeda 400 ms setelah berhenti mengetik.
  Placeholder: "Cari keterangan atau nomor TXN-…".
- Baris chip saringan di bawahnya: Bulan, Rekening, Kategori, Jenis. Chip aktif menampilkan nilainya dan tombol x.
  - Bulan: pemilih bulan/tahun, atau "Semua bulan".
  - Rekening dan Kategori: diambil dari GET /v1/filters (cache selama aplikasi terbuka). Rekening dengan
    active false tampil dengan label "(dihapus)". Kategori dikelompokkan Pengeluaran/Pemasukan.
  - Jenis: Pemasukan (income), Pengeluaran (expense), Transfer (transfer).
- Setiap perubahan filter mengulang daftar dari halaman pertama.
- Tombol "Reset" menghapus semua saringan.
- Tampilkan ringkasan kecil di atas daftar: jumlah item yang sudah dimuat dan total nominal per jenis dari item
  yang sudah dimuat (beri label "dari yang tampil", karena API tidak memberi total untuk hasil saringan).
```

## Prompt 9: Navigasi dari Beranda ke Transaksi

```
Pastikan semua titik ketuk di Beranda membuka layar Transaksi dengan saringan yang benar dan chip-nya terlihat aktif:
- Rekening di kartu saldo → account_id=<id> (tanpa month; judul "Mutasi <nama rekening>").
- Pemasukan/Pengeluaran di kartu cashflow → month & type.
- Kategori (kedua tab) → month & category_id.
- Budget → month & category_id & type=expense.
- Tombol kembali mengembalikan ke Beranda di posisi gulir yang sama.
Tambahkan tes widget untuk minimal dua rute di atas (cek parameter yang dikirim ke API palsu).
```

## Prompt 10: Pengaturan dan ketahanan

```
Bangun layar Pengaturan dan rapikan penanganan galat.
- Pengaturan: status server (panggil GET /health: "Server normal" / "Database tidak bisa dibaca" / "Tidak bisa
  terhubung"), tombol "Kunci sekarang" (DELETE /v1/auth/session lalu layar Kunci), tombol "Keluar dari HP ini"
  (konfirmasi dulu; DELETE /v1/auth/device, lalu hapus token perangkat dan ke layar Masuk walaupun server tidak bisa
  dihubungi), dan versi aplikasi.
- Opsi "Sembunyikan nominal": semua angka rupiah tampil "Rp•••••" sampai disentuh; tersimpan di preferensi.
- Semua layar: 503 → "Data sedang tidak bisa dibaca. Coba lagi sebentar lagi." dengan tombol coba lagi;
  tanpa jaringan → "Tidak bisa terhubung ke server."; 401 → seperti di Prompt 0b.
- Setelah aplikasi dibuka kuncinya, muat ulang Beranda bila data terakhir lebih dari 5 menit.
- Jangan pernah mencetak nomor, kode, token, atau nominal ke log.
- Akhiri dengan `flutter analyze`, `flutter test`, lalu build rilis: `flutter build apk --release` dan/atau
  `flutter build ios --release`, dan jelaskan cara memasangnya ke HP saya.
```

---

## Perubahan di server

Tidak ada yang tertunda. `income_categories` (fitur 4b) dan login nomor + authenticator (Prompt 0b) sudah ada di
server; langkah pemasangannya di DEPLOY.md bagian 9.
