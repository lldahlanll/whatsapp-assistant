#!/usr/bin/env python3
"""Rekonsiliasi data finance (BACA-SAJA): cek konsistensi saldo & referensi di PostgreSQL.

Usage:
    python scripts/reconcile_finance.py [--owner JID]

Database diambil dari DATABASE_URL.

Yang diperiksa:
  * Saldo rekening vs akumulasi transaksi. Saldo awal rekening tidak punya baris transaksi,
    jadi yang dilaporkan adalah "saldo awal tersirat" = saldo - total mutasi. Nilai selain 0
    wajar jika rekening dibuat dengan saldo awal; yang perlu dicurigai adalah nilai negatif.
  * Saldo minus, referensi yatim (rekening/kategori hilang), kategori & idempotency_key ganda.

Exit code: 0 = tidak ada masalah, 1 = ada temuan (WARNING/ERROR), 2 = DB tidak bisa dibuka.
Skrip berjalan dalam transaksi READ ONLY, jadi PostgreSQL sendiri menolak perubahan.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection

from whatsapp_platform.infrastructure.config.settings import Settings
from whatsapp_platform.infrastructure.database.base import DatabaseConfigError, create_engine_and_session_factory


@dataclass
class Finding:
    level: str  # "ERROR" | "WARNING" | "INFO"
    message: str


@dataclass
class Report:
    findings: list[Finding] = field(default_factory=list)

    def add(self, level: str, message: str) -> None:
        self.findings.append(Finding(level, message))

    @property
    def has_problems(self) -> bool:
        return any(f.level in ("ERROR", "WARNING") for f in self.findings)


def _dec(value: Any) -> Decimal:
    return Decimal(value or 0)


def _tx_deltas(row: RowMapping) -> dict[str, Decimal]:
    """Pengaruh satu baris transaksi ke saldo rekening. Baris reversal membalik arahnya."""
    amount = _dec(row["amount"])
    sign = -1 if row["reversal_of_id"] else 1
    kind = row["transaction_type"]
    if kind == "income":
        return {row["account_id"]: sign * amount}
    if kind == "expense":
        return {row["account_id"]: -sign * amount}
    if kind == "transfer":
        deltas = {row["account_id"]: -sign * amount}
        if row["transfer_to_account_id"]:
            deltas[row["transfer_to_account_id"]] = sign * amount
        return deltas
    return {}


@asynccontextmanager
async def read_only_connection(database_url: str) -> AsyncIterator[AsyncConnection]:
    engine, _ = create_engine_and_session_factory(database_url)
    try:
        async with engine.connect() as conn:
            # REPEATABLE READ: semua tabel dibaca dari satu titik waktu walau bot sedang menulis.
            await conn.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            yield conn
    finally:
        await engine.dispose()


async def reconcile(conn: AsyncConnection, owner: str | None = None) -> Report:
    report = Report()

    async def fetch(sql: str) -> list[RowMapping]:
        # owner None = semua pemilik; filter lewat parameter, tanpa merangkai SQL
        return list((await conn.execute(text(sql), {"owner": owner})).mappings())

    account_rows = await fetch(
        "SELECT * FROM finance_accounts WHERE (CAST(:owner AS text) IS NULL OR owner_jid = :owner)"
    )
    accounts = {r["id"]: r for r in account_rows}
    category_rows = await fetch(
        "SELECT id FROM finance_categories WHERE (CAST(:owner AS text) IS NULL OR owner_jid = :owner)"
    )
    categories = {r["id"] for r in category_rows}

    net: dict[str, Decimal] = {}
    tx_count = 0
    for tx in await fetch(
        "SELECT * FROM finance_transactions WHERE (CAST(:owner AS text) IS NULL OR owner_jid = :owner)"
    ):
        tx_count += 1
        # Baris yang dihapus (soft delete) sudah dikembalikan saldonya; abaikan agar tidak terhitung ganda.
        if tx["deleted_at"] is not None:
            continue
        for acc_id in (tx["account_id"], tx["transfer_to_account_id"]):
            if acc_id and acc_id not in accounts:
                label = tx["human_tx_id"] or tx["id"]
                report.add("ERROR", f"Transaksi {label} merujuk rekening yang tidak ada ({acc_id})")
        if tx["category_id"] and tx["category_id"] not in categories:
            report.add("WARNING", f"Transaksi {tx['human_tx_id'] or tx['id']} merujuk kategori yang tidak ada")
        for acc_id, delta in _tx_deltas(tx).items():
            net[acc_id] = net.get(acc_id, Decimal("0")) + delta

    for acc_id, acc in accounts.items():
        balance = _dec(acc["balance"])
        implied_opening = balance - net.get(acc_id, Decimal("0"))
        label = f"{acc['name']} ({acc['owner_jid']})"
        if balance < 0:
            report.add("ERROR", f"Saldo minus pada {label}: {balance}")
        if implied_opening < 0:
            report.add(
                "ERROR",
                f"{label}: saldo {balance} lebih kecil dari total mutasi {net.get(acc_id, 0)} "
                f"(saldo awal tersirat {implied_opening}) — saldo tidak konsisten dengan transaksi",
            )
        elif implied_opening != 0:
            report.add("INFO", f"{label}: saldo awal tersirat {implied_opening} (normal jika dibuat dengan saldo awal)")

    for row in await fetch(
        "SELECT owner_jid, category_type, name, COUNT(*) c FROM finance_categories "
        "WHERE (CAST(:owner AS text) IS NULL OR owner_jid = :owner) GROUP BY 1,2,3 HAVING COUNT(*) > 1"
    ):
        where = f"{row['owner_jid']} / {row['category_type']} / {row['name']}"
        report.add("ERROR", f"Kategori ganda: {where} ({row['c']}x)")

    for row in await fetch(
        "SELECT owner_jid, idempotency_key, COUNT(*) c FROM finance_transactions "
        "WHERE idempotency_key IS NOT NULL AND (CAST(:owner AS text) IS NULL OR owner_jid = :owner) "
        "GROUP BY 1,2 HAVING COUNT(*) > 1"
    ):
        report.add("ERROR", f"idempotency_key ganda: {row['owner_jid']} / {row['idempotency_key']} ({row['c']}x)")

    report.add("INFO", f"Diperiksa: {len(accounts)} rekening, {tx_count} transaksi")
    return report


async def _run(database_url: str, owner: str | None) -> Report:
    async with read_only_connection(database_url) as conn:
        return await reconcile(conn, owner)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Rekonsiliasi data finance (baca-saja).")
    parser.add_argument("--owner", help="Batasi ke satu owner JID")
    args = parser.parse_args(argv)

    try:
        report = asyncio.run(_run(Settings().database_url, args.owner))
    except (SQLAlchemyError, DatabaseConfigError, OSError, TimeoutError) as exc:
        print(f"Tidak bisa membaca database: {exc}", file=sys.stderr)
        return 2

    for finding in report.findings:
        print(f"[{finding.level}] {finding.message}")
    print("\nHASIL:", "ADA TEMUAN" if report.has_problems else "OK")
    return 1 if report.has_problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
