# DOC-010 · Data Architecture & Database Schema Design

> **Status:** Sesuai kode
> **Version:** 2.0.0
> **Last Updated:** 2026-12-14
> **Owner:** Senior Developer + DBA

Sumber kebenaran skema adalah `src/whatsapp_platform/infrastructure/database/models.py` dan folder `alembic/versions/`.
Dokumen ini menjelaskan isinya. Alasan memilih PostgreSQL ada di [ADR-009](./adr/ADR-009_postgresql.md).

---

## 1. Penyimpanan

| Data | Tempat |
|---|---|
| Percakapan, keuangan, pengingat, AI | PostgreSQL 17, driver `asyncpg`, database `whatsapp`, akun `whatsapp_app` |
| Sesi login WhatsApp | `storage/<SESSION_NAME>.db`, file SQLite yang dikelola Neonize |
| Backup database | `storage/backups/` di volume bot dan `~/nara-backups/` di host |

Development dan test juga memakai PostgreSQL (`docker-compose.test.yml`). Setiap test mendapat database sendiri.

---

## 2. Tabel

### Percakapan

| Tabel | Primary key | Isi |
|---|---|---|
| `whatsapp_sessions` | `id` | Status koneksi bot |
| `whatsapp_messages` | `id` (ID pesan WhatsApp) | Riwayat pesan masuk dan keluar |
| `whatsapp_conversations` | `jid` | Daftar chat dan waktu pesan terakhir |
| `whatsapp_contacts` | `jid` | Nama kontak |

### Keuangan

| Tabel | Isi | Keunikan |
|---|---|---|
| `finance_accounts` | Rekening/dompet dan saldonya | |
| `finance_categories` | Kategori pemasukan/pengeluaran | `owner_jid, category_type, name` |
| `finance_transactions` | Pemasukan, pengeluaran, transfer | `owner_jid, idempotency_key` jika kuncinya terisi |
| `finance_budgets` | Budget per kategori per bulan | `owner_jid, category_id, month, year` |
| `finance_audit_log` | Salinan baris sebelum dihapus atau di-reset | |

### Pengingat dan AI

| Tabel | Isi | Keunikan |
|---|---|---|
| `scheduled_tasks` | Pengingat dan laporan terjadwal | `owner_jid, short_id` |
| `ai_chat_config` | AI aktif/mati, model, dan waktu reset per chat | `chat_id` |
| `ai_chat_context` | Pesan terakhir yang dikirim ke LLM | |
| `ai_user_memory` | Fakta yang diminta pengguna untuk diingat | |

Belum ada foreign key; lihat [backlog](./audit/backlog.md).

---

## 3. Aturan Data

- **Uang** memakai `NUMERIC(18,2)` dan `Decimal` di Python. Jangan memakai `float`.
- **Waktu** memakai `UTCDateTime` (`TIMESTAMPTZ`), selalu UTC. Datetime tanpa zona dianggap UTC. Konversi ke
  `APP_TIMEZONE` hanya dilakukan saat menghitung batas hari/bulan dan saat menampilkan.
- **Teks** memakai `SafeString`/`SafeText`, yang membuang karakter NUL karena ditolak PostgreSQL. Teks yang melebihi
  batas kolom menghasilkan galat. Pengecualiannya nama tampilan dari WhatsApp, yang dipotong.
- **Hapus transaksi** adalah soft delete: `deleted_at` dan `is_reversed` diisi, barisnya tetap ada.
- **Setiap query keuangan** harus difilter dengan `owner_jid`.

### Penulisan bersamaan

Setiap transaksi database yang menulis data keuangan mengambil `pg_advisory_xact_lock` untuk `owner_jid` sebagai
perintah pertamanya (`_lock_owner` di `finance_repo.py`). Tanpa itu, dua transfer berlawanan bisa deadlock, dan
hapus/reset bisa memakai data yang baru saja diubah. Method penulisan baru wajib melakukan hal yang sama.

---

## 4. Migrasi

```bash
uv run alembic revision --autogenerate -m "deskripsi_perubahan"
uv run alembic upgrade head
```

1. Setiap perubahan model harus disertai file migrasi dengan `downgrade()` yang berfungsi.
2. Saat startup, bot membuat backup jika ada migrasi tertunda, lalu menjalankan `alembic upgrade head`.
   Jika backup atau migrasi gagal, bot tidak jalan.
3. `tests/integration/test_migrations.py` gagal jika model dan migrasi tidak cocok.

Riwayat migrasi dimulai lagi dari `p1a2b3c4d5e6`. Migrasi lama khusus SQLite dan hanya ada di riwayat git.

---

## 5. Retensi dan Backup

Belum ada penghapusan pesan otomatis; semua riwayat disimpan.

| Backup | Kapan | Lokasi | Jumlah disimpan |
|---|---|---|---|
| Sebelum migrasi | Saat startup, jika ada migrasi tertunda | `storage/backups/` | 5 |
| Sebelum reset keuangan | Setiap reset | `storage/backups/snapshots/` | 10 |
| Harian | Cron `scripts/backup_offsite.sh` | `storage/backups/daily/` dan `~/nara-backups/` | 7 file, dan 30 hari di host |

Semuanya format custom `pg_dump` dan diperiksa setelah dibuat. Cara memulihkan ada di [DEPLOY.md](../DEPLOY.md).

---

## References

- [ADR-009: PostgreSQL](./adr/ADR-009_postgresql.md)
- [DOC-008: Domain Model](./08_domain_model.md)
- [DOC-005: Architecture Overview](./05_architecture_overview.md)
