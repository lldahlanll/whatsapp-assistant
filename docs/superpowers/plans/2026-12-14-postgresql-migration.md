# PostgreSQL Migration Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Memindahkan data bot (`session.db` dan `ai_data.db`) dari SQLite ke PostgreSQL 17 tanpa kehilangan data, login WhatsApp, atau backup.

**Architecture:** Bot hanya mendukung PostgreSQL lewat SQLAlchemy async + `asyncpg`, dengan satu migrasi awal baru. Data AI bergabung ke database yang sama. Backup memakai `pg_dump`/`pg_restore`, dan skrip pemindah membaca file SQLite lama dalam mode hanya-baca.

**Tech Stack:** Python 3.12, SQLAlchemy 2 async, asyncpg, Alembic, PostgreSQL 17, Docker Compose, pytest.

**Spec:** `docs/superpowers/specs/2026-12-14-postgresql-migration-design.md`

## Global Constraints

- PostgreSQL **17**; `pg_dump` di image bot versi 17 (Debian 13, paket `postgresql-client`).
- PostgreSQL tidak membuka port apa pun di compose production.
- Semua kolom waktu `TIMESTAMPTZ`; waktu tanpa zona dianggap UTC. Nominal `NUMERIC(18,2)`.
- `default_session.db` tidak disentuh dan tetap SQLite.
- Backup sebelum migrasi atau reset yang gagal harus membatalkan operasinya.
- Password tidak boleh muncul di argumen proses atau log. Isi pesan tidak boleh muncul di galat pemindah data.
- Tidak menambah foreign key, API, atau akun khusus baca (tahap 2).
- Komentar, galat, dan dokumen mengikuti gaya project: Bahasa Indonesia. Lint: `ruff check .`, panjang baris 120.
- **Folder `/home/ephinu/projects/whatsapp-assistant` adalah folder deploy bot yang sedang berjalan.** Kerjakan Task 1-8 di worktree terpisah, branch `feat/postgresql`. Jangan menjalankan `docker compose` production, container `whatsapp-platform`, atau mengubah volume-nya sebelum Task 9.
- `uv` ada di `.venv/bin/uv`. Baseline di `main`: 658 test lulus.

## Review Focus

1. Koneksi lama mati karena PostgreSQL di-restart: perintah berikutnya harus berhasil, bukan galat. → Task 3
2. Zona waktu server database bukan UTC: waktu yang dibaca harus tetap sama. → Task 3
3. Pesan berisi karakter NUL atau nama profil lebih dari 100 karakter: pesan tetap tersimpan. → Task 3
4. Password database berisi `@`, `:`, `/`, atau `%`: backup tetap berjalan. → Task 2
5. Nama rekening lebih dari 100 karakter: balasan yang jelas, bukan galat database. → Task 5

## File Structure

| File | Tanggung jawab |
|---|---|
| `docker-compose.test.yml` (baru) | PostgreSQL khusus test |
| `tests/pg.py`, `tests/conftest.py` | Database terpisah per test |
| `infrastructure/database/pg_backup.py` (baru) | `pg_dump`, verifikasi, rotasi, backup sebelum migrasi/reset |
| `infrastructure/database/daily_backup.py` | CLI backup harian |
| `infrastructure/database/types.py` (baru) | `UTCDateTime`, `SafeString`, `SafeText` |
| `infrastructure/database/base.py`, `models.py` | Engine dan skema |
| `infrastructure/database/import_sqlite.py` (baru) | Pemindah data |
| `infrastructure/ai/ai_store.py` (baru) | Pengganti `sqlite_store.py` |
| `docker/postgres/init-app-role.sh` (baru) | Membuat akun bot non-superuser |

Awalan `infrastructure/` berarti `src/whatsapp_platform/infrastructure/`.

---

### Task 1: Database untuk test

**Files:**
- Create: `docker-compose.test.yml`, `tests/pg.py`, `tests/integration/test_pg_harness.py`
- Modify: `pyproject.toml`, `uv.lock`, `tests/conftest.py`, `CONTRIBUTING.md`

**Interfaces:**
- Produces: `tests/pg.py`: `async def create_database(template: str | None = None) -> str` (mengembalikan URL), `async def drop_database(url: str) -> None`; fixture `empty_pg_url: str` (sinkron, database kosong baru per test).

- [ ] **Step 1: Siapkan worktree dan dependensi**

Buat worktree branch `feat/postgresql` dari `main`. Salin `docs/superpowers/` dari folder utama dan commit sebagai `docs: add PostgreSQL migration design and plan`. Jalankan `uv sync --extra dev`, lalu `uv add "asyncpg>=0.30"`.

- [ ] **Step 2: Buat `docker-compose.test.yml`**

`name: whatsapp-test` wajib ada supaya tidak memakai project compose production. Port dibuat sama di dalam dan di luar container agar URL yang sama berlaku untuk `docker exec`.

```yaml
name: whatsapp-test
services:
  db:
    image: postgres:17
    container_name: whatsapp-test-db
    command: ["-p", "55432", "-c", "fsync=off", "-c", "full_page_writes=off", "-c", "max_connections=200"]
    environment:
      POSTGRES_HOST_AUTH_METHOD: trust
    ports: ["127.0.0.1:55432:55432"]
    tmpfs: ["/var/lib/postgresql/data"]
    healthcheck:
      test: ["CMD", "pg_isready", "-p", "55432", "-U", "postgres"]
      interval: 1s
      retries: 30
```

Run: `docker compose -f docker-compose.test.yml up -d --wait`

Expected: `whatsapp-test-db` berstatus healthy.

- [ ] **Step 3: Tulis test yang gagal**

```python
async def _run(url: str, sql: str):
    engine = create_async_engine(url)
    try:
        async with engine.begin() as conn:
            result = await conn.execute(text(sql))
            return result.scalar() if result.returns_rows else None
    finally:
        await engine.dispose()

def test_each_test_gets_its_own_database(empty_pg_url: str) -> None:
    asyncio.run(_run(empty_pg_url, "CREATE TABLE t (id int)"))
    other = asyncio.run(create_database())
    try:
        assert other != empty_pg_url
        assert asyncio.run(_run(other, "SELECT to_regclass('t')")) is None
    finally:
        asyncio.run(drop_database(other))

def test_missing_test_database_url_fails_with_hint(monkeypatch) -> None:
    monkeypatch.delenv("TEST_DATABASE_URL", raising=False)
    with pytest.raises(RuntimeError, match="docker compose -f docker-compose.test.yml up -d --wait"):
        asyncio.run(create_database())
```

- [ ] **Step 4: Pastikan gagal**

Run: `export TEST_DATABASE_URL=postgresql+asyncpg://postgres@127.0.0.1:55432/postgres PG_CLIENT_PREFIX="docker exec -i whatsapp-test-db"; pytest tests/integration/test_pg_harness.py -v`

Expected: FAIL, `empty_pg_url` / `tests.pg` tidak ditemukan.

- [ ] **Step 5: Implementasi `tests/pg.py` dan fixture**

Nama database `t_<uuid hex>`. `CREATE/DROP DATABASE` lewat koneksi AUTOCOMMIT ke `TEST_DATABASE_URL`; hapus dengan `DROP DATABASE ... WITH (FORCE)`. Tanpa `TEST_DATABASE_URL`, lempar `RuntimeError` berisi perintah di atas; jangan `skip`. Catat kedua variabel env dan perintah compose di `CONTRIBUTING.md`.

- [ ] **Step 6: Jalankan semua test**

Run: `pytest -q`. Expected: 660 passed.

- [ ] **Step 7: Commit** `test: add isolated PostgreSQL databases for tests`

---

### Task 2: Backup dengan pg_dump

**Files:**
- Create: `infrastructure/database/pg_backup.py`, `tests/integration/test_pg_backup.py`
- Modify: `infrastructure/database/daily_backup.py`
- Test: `tests/unit/test_daily_backup.py` diganti menjadi `tests/integration/test_daily_backup.py`

**Interfaces:**
- Consumes: `empty_pg_url`, `create_database`, `drop_database`.
- Produces, di `pg_backup.py`:
  - `class BackupError(RuntimeError)`
  - `pg_command(tool: str, database_url: str) -> tuple[list[str], dict[str, str]]`: argumen koneksi dan env berisi `PGPASSWORD`
  - `dump_database(database_url: str, dest: Path) -> None`
  - `rotate(dest_dir: Path, pattern: re.Pattern[str], keep: int) -> None`
  - `snapshot_database(database_url: str, backup_root: Path, reason: str, keep: int = 10) -> Path`
  - `backup_before_migration(database_url: str, project_root: Path, backup_root: Path, keep: int = 5) -> Path | None`
- Produces, di `daily_backup.py`: `create_daily_backup(database_url: str, dest_dir: Path, keep: int = 14, now: datetime | None = None) -> Path`, dan `main(argv)` dengan `--dest` dan `--keep` (opsi `--db` dihapus).

- [ ] **Step 1: Tulis test yang gagal**

```python
def test_password_is_decoded_into_env_and_never_in_args():
    args, env = pg_command("pg_dump", "postgresql+asyncpg://bot:p%40ss%3A%2F%25@db:5432/whatsapp")
    assert env["PGPASSWORD"] == "p@ss:/%"
    assert not any("p@ss" in a or "p%40ss" in a for a in args)

def test_dump_restores_into_empty_database(seeded_url, empty_pg_url, tmp_path): ...
    # seeded_url: tabel t(id int, v text) berisi (1,'satu'), (2,'dua')
    # setelah dump_database + pg_restore ke empty_pg_url, SELECT menghasilkan baris yang sama

def test_failed_dump_raises_and_leaves_no_file(tmp_path): ...
    # URL port 1 -> BackupError; list(tmp_path.iterdir()) == []

def test_snapshot_name_and_rotation(seeded_url, tmp_path): ...
    # 3 snapshot dengan keep=2 -> 2 file terbaru, pola whatsapp-pre-reset-*.dump di tmp_path/"snapshots"

def test_pre_migration_backup_skips_empty_database(empty_pg_url, tmp_path): ...
    # None, dan tidak ada file

def test_pre_migration_backup_when_revision_is_behind(seeded_url, tmp_path): ...
    # alembic_version = 'old' -> file whatsapp-old-*.dump di tmp_path

def test_pre_migration_backup_skipped_at_head(seeded_url, tmp_path): ...
    # alembic_version = head dari ScriptDirectory -> None

def test_daily_name_rotation_and_unrelated_files(seeded_url, tmp_path): ...
    # now=2026-12-11 02:00:05 UTC -> "whatsapp-20261211T020005Z.dump"
    # keep=1 menyisakan 1 dump; "session-20261211T020000Z.db" dan "catatan.txt" tidak dihapus

def test_daily_cli_prints_path(seeded_url, tmp_path, monkeypatch, capsys): ...
    # DATABASE_URL=seeded_url -> exit 0, stdout tepat satu baris path

def test_daily_cli_failure_exits_1_without_password(tmp_path, monkeypatch, capsys): ...
    # server tidak terjangkau -> exit 1, "Backup gagal" di stderr, password tidak muncul
```

- [ ] **Step 2: Pastikan gagal.** Run: `pytest tests/integration/test_pg_backup.py tests/integration/test_daily_backup.py -v`. Expected: FAIL, modul belum ada.

- [ ] **Step 3: Implementasi `pg_backup.py`**

  - Jalankan `pg_dump -Fc --no-owner --no-privileges` dengan stdout ke `<nama>.partial`, lalu `pg_restore --list` dengan stdin dari file itu. Daftar kosong atau exit code bukan 0 berarti `BackupError`. Setelah lolos, `replace()` ke nama akhir. File berizin `0600`.
  - `PG_CLIENT_PREFIX` (dipisah dengan `shlex.split`) ditaruh di depan perintah. Ini hanya untuk test.
  - Pesan galat berisi stderr alat, tanpa URL.
  - Revisi saat ini dibaca dari `alembic_version` memakai `asyncpg` lewat `asyncio.run`. Fungsi ini sinkron dan dipanggil melalui `asyncio.to_thread`, seperti sekarang. Database kosong berarti tidak ada tabel di schema `public`; database berisi tanpa `alembic_version` tetap dibackup dengan revisi `base`.

- [ ] **Step 4: Ubah `daily_backup.py`** memakai `dump_database` dan `rotate`. Tujuan default `storage/backups/daily` relatif terhadap folder kerja.

- [ ] **Step 5: Pastikan lulus**, lalu jalankan `pytest -q`. Semua lulus; `migration_backup.py` masih ada dan test-nya belum berubah.

- [ ] **Step 6: Commit** `feat(backup): back up PostgreSQL with verified pg_dump archives`

---

### Task 3: Skema, engine, dan repository PostgreSQL

Ini perpindahan utamanya. Skema, engine, dan query tidak bisa lulus test sendiri-sendiri.

**Files:**
- Create: `infrastructure/database/types.py`, `alembic/versions/p1a2b3c4d5e6_postgresql_baseline.py`, `tests/fixtures/sqlite_session_schema.sql`, `tests/integration/test_pg_engine.py`
- Delete: sembilan migrasi lama, `infrastructure/database/migration_backup.py`
- Modify: `infrastructure/database/{base,models}.py`, `alembic/env.py`, `repositories/{message_repo,conversation_repo}.py`, `container.py`, `infrastructure/config/settings.py`, `tests/conftest.py`, `tests/integration/test_migrations.py`, dan semua test yang membuat engine SQLite (`grep -rlE "sqlite\+aiosqlite" tests`)

**Interfaces:**
- Consumes: `pg_backup.snapshot_database`, `pg_backup.backup_before_migration`, `create_database(template=...)`.
- Produces:
  - `types.py`: `UTCDateTime()`, `SafeString(length: int, truncate: bool = False)`, `SafeText()`
  - `base.py`: `create_engine_and_session_factory(db_url: str)` (bentuk hasil tetap), `class DatabaseConfigError(ValueError)`
  - fixture `pg_url: str` (database baru dengan skema lengkap); `async_db_session_factory` tetap bernama sama
  - revisi Alembic `p1a2b3c4d5e6`, `down_revision = None`
  - tabel `ai_chat_config`, `ai_chat_context`, `ai_user_memory` dengan model `AIChatConfigModel`, `AIChatContextModel`, `AIUserMemoryModel`

- [ ] **Step 1: Simpan skema SQLite lama untuk test pemindah data**

Sebelum menghapus migrasi, jalankan `alembic upgrade head` ke file SQLite di folder sementara, lalu simpan semua `sql` dari `sqlite_master` ke `tests/fixtures/sqlite_session_schema.sql`, ditambah `INSERT INTO alembic_version VALUES ('i1a2b3c4d5e6');`.

- [ ] **Step 2: Tulis test engine dan tipe yang gagal**

```python
@pytest.mark.parametrize("url", ["", "sqlite+aiosqlite:///./storage/session.db"])
def test_non_postgres_url_is_rejected_with_hint(url):
    with pytest.raises(DatabaseConfigError, match=r"DATABASE_URL.*postgresql\+asyncpg://"):
        create_engine_and_session_factory(url)

async def test_timestamps_survive_non_utc_server(pg_url): ...
    # ALTER DATABASE ... SET timezone='Asia/Jakarta', buka engine baru,
    # simpan rekening dengan created_at aware 2026-12-01 17:30 UTC dan satu lagi naive dengan jam sama;
    # keduanya terbaca == datetime(2026, 12, 1, 17, 30, tzinfo=UTC)

async def test_query_works_after_connections_are_killed(pg_url): ...
    # satu query, lalu pg_terminate_backend untuk semua koneksi lain di database itu dari engine kedua,
    # query berikutnya dari engine pertama berhasil

async def test_message_with_nul_and_long_push_name_is_saved(async_db_session_factory): ...
    # teks "ha\x00lo", push_name "x" * 150 -> terbaca "halo" dan len(push_name) == 100

async def test_money_is_exact(async_db_session_factory): ...
    # delapan kali menambah Decimal("0.10") lewat SQL -> balance == Decimal("0.80")
```

- [ ] **Step 3: Pastikan gagal.** Run: `pytest tests/integration/test_pg_engine.py -v`. Expected: FAIL pada import `DatabaseConfigError` dan fixture `pg_url`.

- [ ] **Step 4: Implementasi tipe, engine, dan model**

  - `UTCDateTime`: `TypeDecorator` atas `DateTime(timezone=True)`. Saat menyimpan, naive dianggap UTC dan aware dikonversi ke UTC. Saat membaca, selalu UTC aware.
  - `SafeString` dan `SafeText` membuang `\x00`. `truncate=True` hanya untuk `push_name`, `whatsapp_contacts.name`, dan `display_name`.
  - Engine: `pool_pre_ping=True`, `pool_size=5`, `max_overflow=5`, dan `connect_args` `timeout=10`, `command_timeout=30`. Semua kode SQLite di `base.py` dihapus.
  - `is_recurring` memakai `server_default=text("true")`; index idempotency memakai `postgresql_where`.
  - Tabel AI: `ai_chat_config(chat_id PK, ai_enabled, model, notice_sent, context_reset_at, updated_at)`; `ai_chat_context(id BIGINT identity BY DEFAULT, chat_id, role, content, created_at)`; `ai_user_memory(id BIGINT identity BY DEFAULT, chat_id, user_id, content, created_at)`. Index: `ix_ai_chat_context_chat_id` dan `ix_ai_user_memory_scope (chat_id, user_id)`.
  - `database_url` default menjadi string kosong. `Settings()` tanpa database harus tetap bisa dibuat, karena banyak unit test memakainya.

- [ ] **Step 5: Tulis migrasi awal dan ubah `env.py`**

Buat dengan autogenerate terhadap database kosong, lalu ubah tipe khusus menjadi tipe `sa.*` biasa supaya migrasi tidak bergantung pada kode aplikasi. Hapus `render_as_batch`.

`env.py` sekarang menjalankan migrasi online tanpa `context.begin_transaction()`. Di PostgreSQL akibatnya **semua migrasi dibatalkan saat koneksi ditutup, tetapi Alembic tetap melaporkan berhasil** (terbukti pada percobaan 14 Desember). Bungkus `run_migrations()` dengan `context.begin_transaction()` dan commit. Test di `test_migrations.py`:

```python
def test_upgrade_is_committed(empty_pg_url, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", empty_pg_url)
    command.upgrade(_alembic_config(), "head")
    # dibaca lewat koneksi baru
    assert asyncio.run(_scalar(empty_pg_url, "SELECT version_num FROM alembic_version")) == "p1a2b3c4d5e6"
```

- [ ] **Step 6: Ubah repository dan container**

`message_repo` dan `conversation_repo` memakai `sqlalchemy.dialects.postgresql.insert`. Container menyimpan engine, menutupnya di `teardown()`, dan memakai fungsi `pg_backup` dengan `backup_root = project_root / "storage" / "backups"`. Teks log `Alembic migrations completed`, `Alembic migration failed`, dan `Database backed up before migration` tidak boleh berubah karena dibaca `deploy.sh`.

- [ ] **Step 7: Ubah fixture dan test lama**

Fixture sesi membuat satu database template dengan `Base.metadata.create_all`, lalu `pg_url` menyalinnya per test. Engine SQLite di test diganti `pg_url`. Di `test_migrations.py`, pertahankan test model-cocok-migrasi dan naik-turun; hapus test backup SQLite (sudah diganti Task 2) dan `test_unique_guards_migration_cleans_existing_duplicates` (migrasinya hilang), tetapi pertahankan pemeriksaan bahwa kategori ganda ditolak database. Hapus `test_sqlite_pragmas_are_applied`. Test snapshot sebelum reset memulihkan dump ke `empty_pg_url` dan menghitung satu rekening.

- [ ] **Step 8: Jalankan semua test**

Run: `pytest -q --ignore tests/test_finance/test_reconcile_script.py`

Expected: semua lulus. `test_reconcile_script.py` gagal sampai Task 4. Jangan ubah assertion tentang saldo, tanggal, atau jumlah transaksi agar lulus; kegagalan di sana adalah bug.

- [ ] **Step 9: Commit** `feat(db)!: switch the bot database to PostgreSQL`

---

### Task 4: Rekonsiliasi dan reset

**Files:**
- Modify: `scripts/reconcile_finance.py`, `scripts/_reset_finance_helper.py`, `scripts/reset_finance.sh`
- Test: `tests/test_finance/test_reconcile_script.py`, `tests/test_finance/test_reset_script.py` (baru)

**Interfaces:**
- Consumes: `pg_url`, `snapshot_database`.
- Produces: `async def reconcile(conn: AsyncConnection, owner: str | None = None) -> Report`; CLI `reconcile_finance.py [--owner JID]` dengan exit code tetap (0 bersih, 1 ada temuan, 2 gagal membaca). `async def reset(database_url: str, owner: str | None, dry_run: bool, backup_root: Path) -> dict[str, int]` di helper.

- [ ] **Step 1: Tulis test yang gagal**

Test rekonsiliasi yang ada dipindah ke `pg_url` tanpa mengubah temuan yang diharapkan. Tambahkan:

```python
async def test_reconcile_connection_cannot_write(populated): ...
    # transaksi yang dipakai CLI menolak UPDATE (ReadOnlySQLTransactionError)
async def test_reset_only_touches_requested_owner(two_owners, tmp_path): ...
    # jumlah baris pemilik lain tidak berubah
async def test_reset_error_deletes_nothing(two_owners, tmp_path): ...
    # finance_budgets di-rename agar query gagal -> exception, rekening kedua pemilik masih ada
async def test_reset_takes_dump_first(two_owners, tmp_path): ...
    # satu file snapshots/whatsapp-pre-reset-*.dump; dry_run tidak membuat file dan tidak menghapus
```

- [ ] **Step 2: Pastikan gagal.** Run: `pytest tests/test_finance/test_reconcile_script.py tests/test_finance/test_reset_script.py -v`

- [ ] **Step 3: Implementasi**

Rekonsiliasi berjalan dalam `SET TRANSACTION READ ONLY`, dan `_dec` memakai `Decimal` tanpa lewat `float`. Helper reset berjalan dalam satu transaksi; seluruh blok `except Exception` yang menghapus tanpa filter dihapus. `reset_finance.sh` tidak lagi mengirim `DB_PATH`; URL dibaca dari env container.

- [ ] **Step 4: Jalankan `pytest -q`.** Expected: semua lulus, tanpa pengecualian.

- [ ] **Step 5: Commit** `fix(scripts): port finance scripts to PostgreSQL and never reset other owners`

---

### Task 5: Operasi keuangan bersamaan dan batas nama

**Files:**
- Modify: `repositories/finance_repo.py`, `features/finance/service.py`
- Test: `tests/test_finance/test_concurrency_integrity.py`

**Interfaces:**
- Produces: `async def _lock_owner(session: AsyncSession, owner_jid: str) -> None` di `finance_repo.py`; `ACCOUNT_NAME_MAX_LEN = 100` di `service.py`.

- [ ] **Step 1: Tulis test yang gagal**

```python
async def test_opposite_transfers_do_not_deadlock(env): ...
    # BCA dan BRI masing-masing 1.000.000; 20 transfer BCA->BRI dan 20 BRI->BCA sebesar 1.000 dengan gather;
    # tidak ada exception, kedua saldo tetap 1.000.000

async def test_delete_uses_amount_from_concurrent_edit(env): ...
    # pengeluaran 10.000 dari saldo 100.000; edit ke 15.000 bersamaan dengan hapus, diulang 20 kali;
    # setelah hapus berhasil, saldo selalu 100.000

async def test_reset_audits_every_row_written_concurrently(env): ...
    # reset bersamaan dengan 10 add_expense; setiap transaksi yang berhasil dicatat
    # masih ada di finance_transactions atau punya baris audit action="reset"

async def test_long_account_name_gets_clear_error(env):
    svc, *_ = env
    with pytest.raises(FinanceServiceError, match="maksimal 100 karakter"):
        await svc.create_account(OWNER, "x" * 101, AccountType.BANK)

async def test_finance_command_reports_failure_when_database_is_down(): ...
    # handler !finance dengan engine ke port 1, perintah "keluar 10rb kopi";
    # balasan berisi pesan gagal, tidak berisi "berhasil"/"tercatat", dan exception tidak lolos dari router
```

- [ ] **Step 2: Pastikan gagal.** Run: `pytest tests/test_finance/test_concurrency_integrity.py -v`. Minimal test nama dan transfer berlawanan gagal. Jika test bersamaan kebetulan lulus, naikkan jumlah ulangan sampai gagal tanpa kunci.

- [ ] **Step 3: Implementasi**

`_lock_owner` menjalankan `SELECT pg_advisory_xact_lock(hashtextextended(:owner, 0))` sebagai perintah pertama di transaksi. Dipanggil di semua method yang menulis: `create_account`, `delete_account`, `create_category`, `delete_category`, `add_transaction`, `_save_transaction_atomic`, `reverse_transaction_atomic`, `update_transaction_atomic`, `delete_transaction`, `upsert_budget`, `delete_budget`, `carry_over_recurring_budgets`, `reset_all_data`. `update_account_balance` tidak punya `owner_jid`; ambil barisnya dengan `with_for_update()`. Pada reset, `pg_dump` selesai sebelum kunci diambil.

- [ ] **Step 4: Jalankan `pytest -q`.** Expected: semua lulus. Ulangi file test bersamaan 5 kali; selalu lulus.

- [ ] **Step 5: Commit** `fix(finance): serialize writes per owner on PostgreSQL`

---

### Task 6: Penyimpanan AI

**Files:**
- Create: `infrastructure/ai/ai_store.py`
- Delete: `infrastructure/ai/sqlite_store.py`
- Modify: `container.py`, `infrastructure/ai/ai_service.py`, `features/ai/{config_store,memory_store}.py`, `infrastructure/config/settings.py` (hapus `ai_database_path`), `pyproject.toml` dan `uv.lock` (hapus `aiosqlite`)
- Test: `tests/test_ai/{test_ai_persistence,test_user_memory,test_ai_audit_fixes}.py`

**Interfaces:**
- Consumes: model AI dari Task 3.
- Produces: `class AIStore` dengan `__init__(self, session_factory)`. Method lain sama dengan `AISQLiteStore`: `load_all_configs`, `save_config`, `load_all_context`, `append_context_message`, `delete_context_for_chat`, `trim_context_for_chat`, `load_all_memories`, `replace_memories`. `initialize()` dan `close()` dihapus.

- [ ] **Step 1: Ubah test ke `AIStore(async_db_session_factory)`.** Assertion tetap sama. Hapus test migrasi ringan kolom `context_reset_at`, karena migrasinya tidak ada lagi. Tambahkan:

```python
async def test_replace_memories_is_atomic(async_db_session_factory): ...
    # simpan ["a", "b"]; replace dengan entri None -> exception; load tetap ["a", "b"]
async def test_context_reset_at_roundtrips_as_utc(async_db_session_factory): ...
    # datetime aware yang disimpan == yang dibaca, tzinfo UTC
```

- [ ] **Step 2: Pastikan gagal.** Run: `pytest tests/test_ai -q`. Expected: FAIL pada import `AIStore`.
- [ ] **Step 3: Implementasi `AIStore`**; setiap method satu transaksi, upsert dengan `on_conflict_do_update`.
- [ ] **Step 4: Verifikasi.** Run: `pytest -q && ruff check . && mypy src && grep -rniE "aiosqlite|AISQLiteStore" src tests pyproject.toml`. Expected: test dan lint lulus, mypy tidak menambah galat dibanding `main`, grep kosong.
- [ ] **Step 5: Commit** `feat(ai): store AI config, context and memory in PostgreSQL`

---

### Task 7: Pemindah data SQLite

**Files:**
- Create: `infrastructure/database/import_sqlite.py`, `tests/integration/test_import_sqlite.py`

**Interfaces:**
- Consumes: `tests/fixtures/sqlite_session_schema.sql`, `pg_url`.
- Produces: `class SqliteImportError(RuntimeError)`; `async def import_sqlite(session_db: Path, ai_db: Path, database_url: str, dry_run: bool = False) -> dict[str, int]`; CLI `python -m whatsapp_platform.infrastructure.database.import_sqlite --session-db PATH --ai-db PATH [--dry-run]`.

- [ ] **Step 1: Tulis test yang gagal**

Fixture mengisi setiap tabel, termasuk transaksi dihapus dan dibalik, transaksi `2026-11-30 17:30:00` (1 Desember WIB), saldo `0.7999999999999999`, konteks AI dengan id 5 dan 9, serta tabel sisa `chat_summary`.

```python
async def test_imports_every_row(sources, pg_url): ...
    # jumlah per tabel sama; transaksi itu masuk get_monthly_summary(2026, 12); saldo == Decimal("0.80")
async def test_source_files_are_unchanged(sources, pg_url): ...        # sha256 sebelum == sesudah
async def test_new_context_after_import_gets_next_id(sources, pg_url): ...  # id > 9, tanpa bentrok
async def test_refuses_non_empty_target(sources, pg_url): ...          # SqliteImportError "sudah berisi"
async def test_refuses_unknown_source_revision(sources, pg_url): ...   # menyebut i1a2b3c4d5e6
async def test_dry_run_writes_nothing(sources, pg_url): ...            # jumlah dikembalikan, tabel kosong
async def test_failure_rolls_back_without_leaking_content(sources, pg_url): ...
    # status pesan 25 karakter (batas 20), isi pesan "RAHASIA" -> SqliteImportError berisi nama tabel dan id,
    # tanpa "RAHASIA"; semua tabel tujuan kosong
async def test_mismatch_rolls_back(sources, pg_url, monkeypatch): ...  # pembaca tujuan diubah satu nilai -> batal
```

- [ ] **Step 2: Pastikan gagal.** Run: `pytest tests/integration/test_import_sqlite.py -v`
- [ ] **Step 3: Implementasi**

  - Buka sumber dengan `sqlite3` dan `mode=ro`. Pemetaan tabel AI: `chat_config→ai_chat_config`, `chat_context→ai_chat_context`, `user_memory→ai_user_memory`. Tabel sumber yang tidak dikenal dicetak sebagai "dilewati".
  - Baris dikonversi sesuai tipe kolom model: waktu teks → UTC aware, 0/1 → bool, nominal → `Decimal(str(x)).quantize(Decimal("0.01"))`.
  - Semua dalam satu transaksi: kunci tabel tujuan, pastikan kosong, masukkan, `setval` untuk dua identity, lalu baca kembali dan bandingkan baris demi baris berdasarkan primary key. Teks dibandingkan setelah NUL dibuang. Selain NUL, tidak ada data yang boleh dipotong diam-diam: nama terlalu panjang adalah galat.

- [ ] **Step 4: Pastikan lulus**, lalu `pytest -q`.
- [ ] **Step 5: Commit** `feat(db): import existing SQLite data with row-by-row verification`

---

### Task 8: Compose, image, skrip deploy, dan dokumen

**Files:**
- Create: `docker/postgres/init-app-role.sh`, `.env.postgres.example`, `docs/adr/ADR-002_postgresql.md`
- Modify: `docker-compose.yml`, `Dockerfile`, `.dockerignore`, `.gitignore`, `.env.example`, `scripts/{deploy.sh,backup_offsite.sh}`, `README.md`, `DEPLOY.md`, `CHANGELOG.md`, `docs/CONFIGURATION.md`, `docs/10_data_architecture.md`, `docs/audit/backlog.md`, `docs/07_adr_index.md`

**Interfaces:**
- Produces: service `postgres` (container `whatsapp-postgres`, volume `postgres_data`); `.env.postgres` berisi `POSTGRES_PASSWORD` dan `APP_DB_PASSWORD`; database `whatsapp`, akun `whatsapp_app`; `DATABASE_URL=postgresql+asyncpg://whatsapp_app:<password>@postgres:5432/whatsapp`.

- [ ] **Step 1: Bawa perubahan dokumen yang belum di-commit**

Di folder utama jalankan `git diff README.md docs/CONFIGURATION.md`, terapkan hasilnya di worktree, dan commit terpisah: `docs: correct API endpoints and feature list`. Folder utama tidak diubah.

- [ ] **Step 2: Compose dan image**

`postgres:17` tanpa `ports`, dengan `restart: unless-stopped`, batas log sama seperti `app`, dan healthcheck `pg_isready -U whatsapp_app -d whatsapp`. `app` memakai `depends_on: postgres: condition: service_healthy`. Skrip init membuat `whatsapp_app` sebagai `LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE` dan pemilik database `whatsapp`. Dockerfile memasang `postgresql-client`. `.env.postgres` dan `.env.docker.sqlite` masuk `.gitignore` dan `.dockerignore`.

- [ ] **Step 3: Skrip**

`deploy.sh` menolak jalan jika `.env.postgres` tidak ada atau `DATABASE_URL` di `.env.docker` masih SQLite. `backup_offsite.sh` tidak lagi menjalankan `gzip`, karena format custom sudah terkompresi. Penghapusan di host, upload, dan penghapusan di remote mencakup `*.dump` **dan** `*.db.gz`.

- [ ] **Step 4: Uji di project compose terpisah**

Pakai `docker compose -p wa-pg-check` dengan file override sementara di scratchpad yang mengganti semua `container_name`, menghapus `ports`, dan memakai env palsu. Nama image juga diganti supaya `whatsapp-platform:latest` milik bot tidak tertimpa.

| Pemeriksaan | Hasil yang diharapkan |
|---|---|
| `pg_dump --version` di image bot | 17.x |
| `SELECT rolsuper FROM pg_roles WHERE rolname='whatsapp_app'` | `f` |
| `alembic upgrade head` di container bot | Berhasil sebagai `whatsapp_app` |
| `python -m ...daily_backup` di container bot | Satu path `.dump` |
| `docker compose -p wa-pg-check port postgres 5432` | Tidak ada port |
| `bash -n scripts/*.sh` | Tanpa galat |

Jangan menjalankan `python -m whatsapp_platform` di sini, karena itu membuka sesi WhatsApp. Setelah selesai: `docker compose -p wa-pg-check down -v`.

- [ ] **Step 5: Dokumen**

`DEPLOY.md` memuat pemasangan baru, langkah pindah dari Task 9, kembali ke SQLite, pemulihan dengan `pg_restore --clean --if-exists --no-owner`, dan peringatan bahwa cron memakai salinan di `~/nara-backups/scripts/`. `10_data_architecture.md` diganti dengan skema yang benar-benar dipakai. Di backlog, catatan `REAL` pindah ke "Selesai", sedangkan foreign key tetap terbuka. Hapus semua petunjuk SQLite yang sudah tidak berlaku.

- [ ] **Step 6: Verifikasi akhir branch.** Run: `pytest -q && ruff check . && git grep -niE "sqlite" -- README.md DEPLOY.md docs/CONFIGURATION.md .env.example docker-compose.yml`. Expected: yang tersisa hanya sesi Neonize dan langkah pindah/kembali.

- [ ] **Step 7: Commit** `feat(deploy): run PostgreSQL next to the bot`

---

### Task 9: Latihan dan pindah di server

**Berhenti dan minta persetujuan pemilik sebelum Step 2.** Mulai dari sana bot yang dipakai sehari-hari ikut terpengaruh. Push, merge, dan waktu pindah juga diputuskan pemilik.

- [ ] **Step 1: Latihan dengan salinan backup**

Salin `session-*.db.gz` dan `ai_data-*.db.gz` terbaru dari `~/nara-backups` ke scratchpad, lalu impor ke database test: percobaan dulu, lalu sungguhan. Jalankan `reconcile_finance.py`. Expected: jumlah baris sama dengan sumber dan `HASIL: OK`. Hapus salinan setelahnya, dan laporkan hasil ke pemilik.

- [ ] **Step 2: Siapkan server, bot lama masih berjalan**

Setelah branch digabung: selesaikan perubahan lokal `README.md` dan `docs/CONFIGURATION.md` di folder utama bersama pemilik (isinya sudah ada di branch), lalu `git pull --ff-only`. Buat `.env.postgres` dengan password acak dan izin `600`. Tandai image lama dengan `docker tag whatsapp-platform:latest whatsapp-platform:sqlite`, karena `:previous` tertimpa pada deploy berikutnya. Build image, lalu `docker compose up -d --wait postgres`.

- [ ] **Step 3: Hentikan bot dan buat backup terakhir**

Jalankan `docker exec whatsapp-platform python scripts/reconcile_finance.py /app/storage/session.db` (container lama masih memakai versi SQLite), lalu `~/nara-backups/scripts/backup_offsite.sh` (masih versi SQLite), lalu `docker compose stop app`. Catat jumlah baris setiap tabel **setelah** bot berhenti.

- [ ] **Step 4: Pindahkan data**

Salin `.env.docker` ke `.env.docker.sqlite` (izin `600`), lalu ganti `DATABASE_URL` dan hapus `AI_DATABASE_PATH`. Dengan `docker compose run --rm app`, jalankan berurutan: `alembic upgrade head`, pemindah data `--dry-run`, pemindah data, dan `reconcile_finance.py`. Expected: jumlah baris sama dengan Step 3. Jika tidak, kembalikan `.env.docker.sqlite` dan image `:sqlite`, lalu nyalakan bot lama.

- [ ] **Step 5: Nyalakan dan periksa**

`docker compose up -d app`. Expected: log `Alembic migrations completed`, `/health/ready` membalas 200, dan tidak ada permintaan scan QR. Pemilik mengirim `!ping`, `!finance saldo`, `!pengingat`, dan `!ai status`. Dua pengingat yang ada harus muncul.

- [ ] **Step 6: Backup baru**

Ganti `~/nara-backups/scripts/backup_offsite.sh` dengan versi baru, jalankan sekali, lalu pulihkan `.dump` hasilnya ke database sementara dan bandingkan jumlah baris. File SQLite lama dan image `:sqlite` dibiarkan sampai pemilik mengizinkan penghapusan.
