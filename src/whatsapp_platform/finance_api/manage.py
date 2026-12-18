"""Perintah pemilik untuk login aplikasi HP Fluxa.

``python -m whatsapp_platform.finance_api.manage cabut-perangkat``
    HP hilang: cabut semua HP yang terikat beserta sesinya, saat itu juga.

``python -m whatsapp_platform.finance_api.manage buka-kunci``
    Login terkunci karena terlalu banyak kode salah: buka sekarang dan mulai hitungan dari 0.

``python -m whatsapp_platform.finance_api.manage ganti-authenticator``
    Ganti authenticator tanpa menunggu 24 jam: setelahnya ``!cashflow`` langsung memberi kode pemasangan.

Authenticator dipasang dari aplikasi dengan kode dari bot (``!cashflow``), bukan dari sini.
"""

import argparse
import asyncio
import sys
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import TextIO

from whatsapp_platform.finance_api.auth import FinanceApiAuth
from whatsapp_platform.finance_api.settings import load_settings
from whatsapp_platform.infrastructure.database.base import create_engine_and_session_factory


async def _with_auth[T](
    action: Callable[[FinanceApiAuth], Awaitable[T]], clock: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> T:
    settings = load_settings()
    engine, session_factory = create_engine_and_session_factory(settings.database_url.get_secret_value())
    try:
        return await action(FinanceApiAuth(session_factory, settings.owner_phone, settings.owner_jid, clock))
    finally:
        await engine.dispose()


async def revoke_devices(out: TextIO | None = None) -> int:
    out = out or sys.stdout
    count = await _with_auth(lambda auth: auth.revoke_all())
    print(f"{count} HP dicabut. Aplikasi di HP itu harus masuk lagi dengan nomor dan kode authenticator.", file=out)
    return 0


async def unlock_login(out: TextIO | None = None, clock: Callable[[], datetime] = lambda: datetime.now(UTC)) -> int:
    out = out or sys.stdout
    if await _with_auth(lambda auth: auth.unlock_login(), clock):
        print("Login dibuka. Masuk dengan nomor dan kode authenticator.", file=out)
    else:
        print("Login tidak sedang terkunci; hitungan kode salah dikembalikan ke 0.", file=out)
    return 0


async def approve_authenticator_reset(
    out: TextIO | None = None, clock: Callable[[], datetime] = lambda: datetime.now(UTC)
) -> int:
    out = out or sys.stdout
    if await _with_auth(lambda auth: auth.approve_authenticator_reset(), clock):
        print(
            "Penggantian authenticator disetujui. Dalam 48 jam, kirim !cashflow dari WhatsApp pemilik untuk kode "
            "pemasangan. Authenticator lama tetap berlaku sampai yang baru terpasang; !cashflow batal membatalkan.",
            file=out,
        )
    else:
        print("Belum ada authenticator. Cukup kirim !cashflow ke bot untuk kode pemasangan.", file=out)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m whatsapp_platform.finance_api.manage")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("cabut-perangkat", help="cabut semua HP yang terikat (HP hilang)")
    commands.add_parser("buka-kunci", help="buka login yang terkunci karena kode salah")
    commands.add_parser("ganti-authenticator", help="ganti authenticator tanpa menunggu 24 jam")
    args = parser.parse_args(argv)
    if args.command == "buka-kunci":
        return asyncio.run(unlock_login())
    if args.command == "ganti-authenticator":
        return asyncio.run(approve_authenticator_reset())
    return asyncio.run(revoke_devices())


if __name__ == "__main__":
    raise SystemExit(main())
