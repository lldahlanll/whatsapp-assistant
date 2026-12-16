# API Keuangan Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Service HTTP hanya-baca yang menyajikan data keuangan bot untuk aplikasi Flutter.

**Architecture:** Service FastAPI kecil (`whatsapp_platform.finance_api`) di repo dan image bot, dijalankan sebagai container
sendiri dengan akun PostgreSQL `finance_reader`. Angka diambil dari `SQLAlchemyFinanceRepository` yang juga dipakai bot.

**Tech Stack:** Python 3.12, FastAPI, SQLAlchemy 2 async + asyncpg, pydantic-settings, PostgreSQL 17, Docker Compose.

**Spec:** `docs/superpowers/specs/2026-12-14-finance-api-design.md`

## Global Constraints

- Hanya `GET`; API tidak pernah menulis dan tidak memakai `FinanceService`.
- Uang = teks 2 desimal. Waktu = ISO 8601 dengan offset lokal. Galat = `{"error": {"code", "message"}}` berbahasa Indonesia.
- Log, galat, dan argumen proses tidak memuat token, password, nominal, atau kata kunci pencarian.
- Tanpa dependensi baru. Port 8079, tidak dibuka di host.
- Test memakai PostgreSQL sungguhan. Test bot yang sudah ada tetap lulus.

## Review Focus

1. Parameter aneh (`month=2026-13`, `cursor` rusak, karakter NUL, `limit=0`) → 422 atau hasil kosong, bukan 500. (Task 3)
2. Tanpa token, parameter salah tetap dijawab 401, bukan 422. (Task 3)
3. Transaksi berwaktu sama di batas halaman → tidak terlewat dan tidak dobel. (Task 1)
4. Memulihkan backup saat API masih tersambung → panduan menghentikan API dulu, karena `RENAME` menolak. (Task 4)
5. Container lain di `shared_network` bernama `postgres` → API memakai host `whatsapp-postgres` yang unik. (Task 2, 4)

---

### Task 1: Query baca di repository

**Files:**
- Modify: `domain/entities/finance.py`, `domain/repositories/finance_repository.py`,
  `infrastructure/database/repositories/finance_repo.py` (semua di `src/whatsapp_platform/`)
- Test: `tests/test_finance/test_finance_read_queries.py`

**Interfaces (Produces):**
- `CategorySummary.category_id: str | None = None`
- `get_accounts(owner_jid, include_inactive: bool = False)`
- `list_budgets_with_progress(owner_jid, month, year, include_recurring: bool = False)`; `True` ikut menampilkan budget
  berulang yang belum disalin, tanpa menyimpan.
- `get_monthly_trend(owner_jid, year, month, months: int = 6) -> list[MonthlySummary]`, terlama dulu, bulan kosong = 0.
- `find_transactions(owner_jid, *, start, end, account_id, category_id, transaction_type, keyword, before: tuple[datetime, str] | None, limit: int = 50) -> list[FinanceTransaction]`,
  urut `(transaction_date, id)` menurun; `before` = posisi baris terakhir halaman sebelumnya.

- [ ] **Step 1: Test yang gagal.** Data dibuat lewat `FinanceService`. Yang dibuktikan:
  - trend = `get_monthly_summary` untuk tiap bulan, melewati pergantian tahun, termasuk transaksi 23:59 dan 00:00 WIB;
  - budget dengan `include_recurring=True` = hasil `service.list_budgets` sesudahnya, dan jumlah baris tabel tidak berubah;
    budget tidak berulang dan budget yang sudah ada di bulan itu tidak digandakan;
  - 7 transaksi berwaktu sama dibaca per 3 muncul tepat sekali, juga saat transaksi baru masuk di antara dua halaman;
  - filter rekening memuat transfer masuk; `%` dan `_` dicari harfiah; transaksi batal/hapus/pembalikan dan milik orang
    lain tidak tampil;
  - `include_inactive=True` memuat rekening terhapus; `category_id` terisi di ringkasan kategori.
- [ ] **Step 2:** `pytest tests/test_finance/test_finance_read_queries.py` → FAIL karena metode/parameter belum ada.
- [ ] **Step 3: Implementasi.** Aturan budget berulang dipindah ke `_recurring_to_copy(earlier, existing) -> list[FinanceBudgetModel]`
  yang dipakai `carry_over_recurring_budgets` dan `list_budgets_with_progress`.
- [ ] **Step 4:** test baru dan `pytest tests/test_finance` → PASS.
- [ ] **Step 5:** Commit `feat(finance): add read queries for the finance API`.

### Task 2: Akun hanya-baca dan token

**Files:**
- Create: `scripts/setup_finance_reader.sh`, `scripts/finance_api_token.sh`, `.env.finance-api.example`
- Modify: `.gitignore` (tambah `.env.finance-api`)
- Test: `tests/integration/test_finance_reader_role.py`

**Interfaces (Produces):**
- `setup_finance_reader.sh` membaca password dari `FINANCE_API_DATABASE_URL` di `.env.finance-api`, lalu membuat atau
  memperbarui role `finance_reader` lewat `docker exec -i whatsapp-postgres psql`. Password hanya lewat stdin.
- `finance_api_token.sh` mencetak token 64 heksadesimal dan baris `FINANCE_API_TOKEN_SHA256=<hash>`.

- [ ] **Step 1: Test yang gagal.** Skrip dijalankan dengan `docker` tiruan yang meneruskan ke PostgreSQL test. Yang dibuktikan:
  role bisa `SELECT` empat tabel; `INSERT`/`UPDATE`/`DELETE` ditolak **juga setelah** `SET default_transaction_read_only = off`;
  `messages` dan `finance_audit_log` tidak bisa dibaca; `statement_timeout` = `10s`; menjalankan dua kali berhasil; hak
  berlebih yang pernah diberikan dicabut; password kosong/contoh ditolak tanpa tercetak. Hash token = SHA-256 token tercetak.
- [ ] **Step 2:** jalankan → FAIL karena skrip belum ada.
- [ ] **Step 3: Implementasi.**
- [ ] **Step 4:** jalankan → PASS.
- [ ] **Step 5:** Commit `feat(deploy): add read-only finance role and token scripts`.

### Task 3: Service API

**Files:**
- Create: `src/whatsapp_platform/finance_api/{__init__,__main__,settings,app,schemas}.py`
- Test: `tests/test_finance_api/{__init__,conftest,test_settings,test_endpoints,test_security}.py`

**Interfaces:**
- Consumes: metode Task 1, role Task 2.
- Produces: `load_settings() -> FinanceApiSettings` (galat `SystemExit` yang hanya menyebut nama variabel),
  `create_app(settings: FinanceApiSettings) -> FastAPI`, `python -m whatsapp_platform.finance_api`.

Kode galat: `unauthorized` 401, `not_found` 404, `method_not_allowed` 405, `invalid_parameter` 422, `internal_error` 500,
`database_unavailable` 503. `month` = `20YY-MM`; `q` maksimum 100 karakter; `cursor` = base64url dari waktu dan ID.

- [ ] **Step 1: Test pengaturan yang gagal**, lalu implementasi `settings.py`: kosong, hash salah, owner salah, dan URL
  selain akun `finance_reader` ditolak; nilai rahasia tidak muncul di pesan.
- [ ] **Step 2: Test endpoint yang gagal**, lalu implementasi. Aplikasi test memakai role `finance_reader` sungguhan:
  saldo, cashflow, kategori, dan budget = hasil `FinanceService`; bentuk JSON sesuai spec 5; halaman berantai sampai
  `next_cursor: null`; data kosong → 200; isi semua tabel sama sebelum dan sesudah memanggil semua endpoint.
- [ ] **Step 3: Test keamanan yang gagal**, lalu implementasi: Review Focus 1 dan 2; token salah dan kosong dijawab sama;
  data pemilik lain tidak tampil; `no-store` di semua jawaban; `/docs` dan `/openapi.json` 404; galat dan log tidak memuat
  token atau `q`, termasuk saat query gagal; database mati → 503, lalu 200 lagi tanpa membuat ulang aplikasi.
- [ ] **Step 4:** `pytest` seluruhnya, `ruff check`, `mypy src` → tidak lebih buruk dari baseline (729 lulus, 58, 38).
- [ ] **Step 5:** Commit `feat(finance-api): add read-only finance API service`.

### Task 4: Compose, deploy, dan dokumentasi

**Files:**
- Modify: `docker-compose.yml`, `scripts/deploy.sh`, `DEPLOY.md`, `docs/CONFIGURATION.md`, `README.md`, `CHANGELOG.md`
- Test: `tests/integration/test_deploy_script.py`

- [ ] **Step 1: Test yang gagal** untuk `deploy.sh --rollback` dengan `docker` tiruan: API diperbarui hanya jika
  `.env.finance-api` ada; kegagalan API memberi peringatan dan exit 0.
- [ ] **Step 2: Implementasi** `deploy.sh` dan service `finance-api` (container `whatsapp-finance-api`, profil `finance-api`,
  jaringan `wa_net` + `shared_network` eksternal, tanpa port, filesystem hanya-baca, tanpa capability, healthcheck `/health`).
- [ ] **Step 3: Dokumentasi.** Pemasangan API, langkah Nginx Proxy Manager, ganti token, dan pemulihan backup yang
  menghentikan API dulu dan menjalankan ulang `setup_finance_reader.sh`.
- [ ] **Step 4: Latihan** di project Compose dan jaringan terpisah dengan nama container lain: compose tetap sah tanpa
  `.env.finance-api` dan tanpa `shared_network`; pasang dari nol mengikuti `DEPLOY.md`; panggil API dari container lain di
  `shared_network`; password salah ditolak; PostgreSQL dimatikan lalu dinyalakan; pulihkan backup mengikuti panduan.
  Hapus semua yang dibuat latihan.
- [ ] **Step 5:** Commit `feat(deploy): run the finance API next to the bot`.

Pemasangan di server produksi bukan bagian rencana ini dan butuh izin pemilik.
