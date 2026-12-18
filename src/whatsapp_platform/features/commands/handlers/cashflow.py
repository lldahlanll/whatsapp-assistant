"""`!cashflow`: kode untuk memasang authenticator aplikasi HP Fluxa (dulu bernama Cashflow)."""

from datetime import datetime

from whatsapp_platform.features.cashflow.pairing import CashflowPairingService, PairingOutcome, PairingReply
from whatsapp_platform.features.commands.base import BaseCommandHandler
from whatsapp_platform.features.commands.context import CommandContext
from whatsapp_platform.shared.utils.timezone import to_local

_GROUP_TEXT = "Kirim perintah ini lewat chat pribadi."


def _when(moment: datetime | None) -> str:
    return to_local(moment).strftime("%d-%m-%Y %H:%M") if moment else ""


def _message(reply: PairingReply, prefix: str) -> str:
    command = f"{prefix}cashflow"
    match reply.outcome:
        case PairingOutcome.CODE:
            code = reply.code or ""
            return f"Kode pemasangan Fluxa: {code[:3]} {code[3:]}\nBerlaku 10 menit. Jangan berikan ke siapa pun."
        case PairingOutcome.ALREADY_ENROLLED:
            return (
                f"Authenticator sudah terpasang. Untuk menggantinya, kirim {command} ganti. "
                "Penggantian baru bisa dilakukan 24 jam setelahnya."
            )
        case PairingOutcome.RESET_REQUESTED:
            return (
                f"Permintaan ganti authenticator dicatat. Mulai {_when(reply.available_at)} kirim {command} "
                f"untuk mendapat kode. Bukan Anda? Kirim {command} batal."
            )
        case PairingOutcome.RESET_PENDING:
            return f"Penggantian baru bisa mulai {_when(reply.available_at)}. Bukan Anda? Kirim {command} batal."
        case PairingOutcome.RESET_CANCELLED:
            return "Permintaan ganti authenticator dibatalkan."
        case PairingOutcome.NOTHING_TO_CANCEL:
            return "Tidak ada permintaan ganti authenticator."
        case PairingOutcome.TOO_MANY:
            return "Terlalu sering, coba lagi nanti."


class CashflowCommandHandler(BaseCommandHandler):
    def __init__(self, service: CashflowPairingService) -> None:
        self._service = service

    @property
    def command_name(self) -> str:
        return "cashflow"

    @property
    def description(self) -> str:
        return "Pasang authenticator aplikasi Fluxa (!cashflow, !cashflow ganti, !cashflow batal)"

    async def handle(self, ctx: CommandContext) -> None:
        if ctx.message.chat_jid.is_group:
            await ctx.reply(_GROUP_TEXT)
            return
        jid = str(ctx.message.sender_jid)
        action = ctx.command.args[0].lower() if ctx.command.args else ""
        if action == "ganti":
            reply = await self._service.request_reset(jid)
        elif action == "batal":
            reply = await self._service.cancel_reset(jid)
        else:
            reply = await self._service.request_code(jid)
        text = _message(reply, ctx.command.prefix)
        if reply.code is None:
            await ctx.reply(text)
            return
        # Kode hanya ada di chat WhatsApp: riwayat pesan bot (yang juga dibaca AI) menyimpan versi tersamar.
        stored = text.replace(f"{reply.code[:3]} {reply.code[3:]}", "••• •••")
        await ctx.send_message_uc.execute(str(ctx.message.chat_jid), text, stored_text=stored)
