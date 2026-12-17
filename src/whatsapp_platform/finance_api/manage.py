"""Perintah pemilik untuk login aplikasi Cashflow.

``python -m whatsapp_platform.finance_api.manage authenticator``
    Buat rahasia authenticator baru: tampilkan QR, minta satu kode untuk memastikan, lalu cetak
    baris untuk .env.finance-api. Tidak menyentuh database atau file apa pun.

``python -m whatsapp_platform.finance_api.manage cabut-perangkat``
    HP hilang: cabut semua HP yang terikat beserta sesinya, saat itu juga.
"""

import argparse
import asyncio
import sys
from collections.abc import Callable
from datetime import UTC, datetime
from typing import TextIO

import segno

from whatsapp_platform.finance_api.auth import FinanceApiAuth
from whatsapp_platform.finance_api.settings import load_settings
from whatsapp_platform.finance_api.totp import decode_secret, matching_step, new_secret, provisioning_uri
from whatsapp_platform.infrastructure.database.base import create_engine_and_session_factory

VERIFY_ATTEMPTS = 3


def _grouped(secret: str) -> str:
    return " ".join(secret[i : i + 4] for i in range(0, len(secret), 4))


def setup_authenticator(
    read: Callable[[str], str] = input,
    out: TextIO | None = None,
    clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    secret: str | None = None,
) -> int:
    out = out or sys.stdout
    secret = secret or new_secret()
    key = decode_secret(secret)
    print("Pindai QR ini dengan aplikasi authenticator (Google Authenticator, Authy, dan sejenisnya):\n", file=out)
    segno.make(provisioning_uri(secret), error="m").terminal(out=out, compact=True)
    print(f"\nAtau ketik kuncinya secara manual: {_grouped(secret)}\n", file=out)

    for _ in range(VERIFY_ATTEMPTS):
        code = read("Masukkan kode 6 digit dari aplikasi untuk memastikan: ").strip()
        if matching_step(key, code, clock()) is not None:
            break
        print("Kode tidak cocok. Pastikan jam HP otomatis, lalu coba kode berikutnya.", file=out)
    else:
        print("\nGagal dipastikan. Hapus entri Cashflow di aplikasi authenticator, lalu ulangi perintah ini.", file=out)
        return 1

    print(
        "\nBerhasil. Ganti baris ini di .env.finance-api, lalu buat ulang container finance-api:\n"
        "docker compose --profile finance-api up -d --no-deps --no-build --force-recreate finance-api\n\n"
        f"FINANCE_API_TOTP_SECRET={secret}",
        file=out,
    )
    return 0


async def revoke_devices(out: TextIO | None = None) -> int:
    out = out or sys.stdout
    settings = load_settings()
    engine, session_factory = create_engine_and_session_factory(settings.database_url.get_secret_value())
    try:
        auth = FinanceApiAuth(session_factory, settings.owner_phone, settings.totp_key, lambda: datetime.now(UTC))
        count = await auth.revoke_all()
    finally:
        await engine.dispose()
    print(f"{count} HP dicabut. Aplikasi di HP itu harus masuk lagi dengan nomor dan kode authenticator.", file=out)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m whatsapp_platform.finance_api.manage")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("authenticator", help="buat rahasia authenticator baru")
    commands.add_parser("cabut-perangkat", help="cabut semua HP yang terikat (HP hilang)")
    args = parser.parse_args(argv)
    if args.command == "authenticator":
        return setup_authenticator()
    return asyncio.run(revoke_devices())


if __name__ == "__main__":
    raise SystemExit(main())
