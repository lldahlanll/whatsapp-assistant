# ADR-009 · PostgreSQL sebagai Satu-satunya Database Bot

> **Status:** Accepted
> **Date:** 2026-12-14
> **Deciders:** Pemilik project

Menggantikan bagian database aplikasi pada ADR-005 (SQLite untuk development, PostgreSQL untuk production).

## Context

Data keuangan akan dibaca aplikasi Flutter untuk memantau cashflow. Sebelumnya bot memakai dua file SQLite:
`session.db` dan `ai_data.db`. SQLite hanya mengizinkan satu penulis, menyimpan uang sebagai bilangan pecahan biner,
dan tidak bisa dibatasi aksesnya per akun.

## Decision

- Semua data bot (percakapan, keuangan, pengingat, AI) ada di satu database PostgreSQL 17.
- PostgreSQL juga dipakai di development dan test. SQLite tidak didukung lagi.
- Bot memakai akun `whatsapp_app` tanpa hak admin. Port database tidak dibuka ke luar jaringan Docker.
- Penulisan data keuangan diantrekan per pemilik dengan `pg_advisory_xact_lock`.
- Sesi login WhatsApp (`storage/<session>.db`) tetap file SQLite, karena dikelola Neonize.
- Aplikasi Flutter membaca lewat API, bukan langsung ke database. API itu dirancang terpisah.

## Consequences

**Positif:**
- Uang disimpan eksak (`NUMERIC(18,2)`) dan waktu selalu UTC (`TIMESTAMPTZ`).
- Transfer, hapus, dan reset yang bersamaan tidak menghasilkan saldo salah atau deadlock.
- Akses aplikasi lain bisa dibatasi lewat akun database sendiri.

**Negatif:**
- Ada satu container tambahan yang harus hidup sebelum bot.
- Test database membutuhkan Docker.
- Versi utama `pg_dump` di image bot harus sama dengan versi server.

## Alternatives Considered

| Alternatif | Alasan Tidak Dipilih |
|------------|---------------------|
| Tetap SQLite, tambah API saja | Saldo tetap pecahan biner, dan akses baca dari luar tidak bisa dibatasi per akun |
| Mendukung SQLite dan PostgreSQL | Setiap query harus benar di dua database, padahal hanya satu yang dipakai |
