"""Perintah pemilik untuk login aplikasi Cashflow.

``python -m whatsapp_platform.finance_api.manage cabut-perangkat``
    HP hilang: cabut semua HP yang terikat beserta sesinya, saat itu juga.

Authenticator dipasang dari aplikasi dengan kode dari bot (``!cashflow``), bukan dari sini.
"""

import argparse
import asyncio
import sys
from datetime import UTC, datetime
from typing import TextIO

from whatsapp_platform.finance_api.auth import FinanceApiAuth
from whatsapp_platform.finance_api.settings import load_settings
from whatsapp_platform.infrastructure.database.base import create_engine_and_session_factory


async def revoke_devices(out: TextIO | None = None) -> int:
    out = out or sys.stdout
    settings = load_settings()
    engine, session_factory = create_engine_and_session_factory(settings.database_url.get_secret_value())
    try:
        auth = FinanceApiAuth(session_factory, settings.owner_phone, settings.owner_jid, lambda: datetime.now(UTC))
        count = await auth.revoke_all()
    finally:
        await engine.dispose()
    print(f"{count} HP dicabut. Aplikasi di HP itu harus masuk lagi dengan nomor dan kode authenticator.", file=out)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m whatsapp_platform.finance_api.manage")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("cabut-perangkat", help="cabut semua HP yang terikat (HP hilang)")
    parser.parse_args(argv)
    return asyncio.run(revoke_devices())


if __name__ == "__main__":
    raise SystemExit(main())
