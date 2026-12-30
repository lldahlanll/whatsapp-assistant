"""`!agent`: riset web yang dikerjakan Hermes di latar belakang."""

from collections.abc import Collection

from whatsapp_platform.features.agent.formatter import format_jobs, format_outcome, stored_outcome
from whatsapp_platform.features.agent.service import AgentJobError, AgentService
from whatsapp_platform.features.commands.admin import is_bot_admin
from whatsapp_platform.features.commands.base import BaseCommandHandler
from whatsapp_platform.features.commands.context import CommandContext

_GROUP_TEXT = "Kirim perintah ini lewat chat pribadi."
_ADMIN_TEXT = "Perintah ini khusus admin bot."


def _help(prefix: str) -> str:
    cmd = f"{prefix}agent"
    return (
        "*Riset web*\n"
        f"`{cmd} <pertanyaan>`: cari di internet, hasil dan sumbernya menyusul\n"
        f"`{cmd} status`: daftar tugas\n"
        f"`{cmd} batal 12`: batalkan tugas #12\n"
        f"`{cmd} hasil 12`: kirim ulang hasil #12\n\n"
        "Pertanyaanmu dikirim ke penyedia AI dan mesin pencari, jadi jangan sertakan data pribadi."
    )


class AgentCommandHandler(BaseCommandHandler):
    def __init__(self, service: AgentService, admin_jids: Collection[str]) -> None:
        self._service = service
        self._admin_jids = frozenset(admin_jids)

    @property
    def command_name(self) -> str:
        return "agent"

    @property
    def description(self) -> str:
        return "Riset web di latar belakang (!agent <pertanyaan>, !agent status)"

    async def handle(self, ctx: CommandContext) -> None:
        if ctx.message.chat_jid.is_group:
            await ctx.reply(_GROUP_TEXT)
            return
        if not is_bot_admin(ctx.message, self._admin_jids):
            await ctx.reply(_ADMIN_TEXT)
            return
        try:
            await self._dispatch(ctx)
        except AgentJobError as exc:
            await ctx.reply(str(exc))

    async def _dispatch(self, ctx: CommandContext) -> None:
        owner, chat, prefix = str(ctx.message.sender_jid), str(ctx.message.chat_jid), ctx.command.prefix
        # Hanya bentuk persis yang dianggap sub-perintah; "status pasar properti" tetap pertanyaan riset.
        match [arg.lower() for arg in ctx.command.args]:
            case [] | ["help" | "bantuan"]:
                await ctx.reply(_help(prefix))
            case ["status"]:
                await ctx.reply(format_jobs(await self._service.recent(owner)))
            case ["batal", number] if (short_id := _job_number(number)) is not None:
                job = await self._service.cancel(owner, short_id)
                await ctx.reply(f"Tugas #{job.short_id} dibatalkan.")
            case ["hasil", number] if (short_id := _job_number(number)) is not None:
                job = await self._service.get(owner, short_id)
                if job.finished_at is None or (job.result is None and job.error is None):
                    await ctx.reply(f"Tugas #{short_id} belum punya hasil.")
                    return
                await ctx.send_message_uc.execute(chat, format_outcome(job), stored_text=stored_outcome(job))
            case ["batal" | "hasil"]:
                await ctx.reply(f"Sebutkan nomornya, misalnya `{prefix}agent {ctx.command.args[0].lower()} 12`.")
            case _:
                job = await self._service.create(owner, chat, _question(ctx))
                try:
                    await ctx.reply(
                        f"Tugas #{job.short_id} diterima, hasilnya kukirim ke sini.\n"
                        f"Batalkan dengan `{prefix}agent batal {job.short_id}`."
                    )
                finally:
                    # Setelah balasan ini, supaya hasil tidak pernah mendahuluinya.
                    self._service.wake.set()


def _job_number(text: str) -> int | None:
    digits = text.removeprefix("#")
    return int(digits) if digits.isascii() and digits.isdigit() and len(digits) <= 9 else None


def _question(ctx: CommandContext) -> str:
    """Teks setelah `!agent`, dengan baris baru yang dipertahankan (args sudah kehilangan baris baru)."""
    body = ctx.command.raw_text[len(ctx.command.prefix) :].strip()
    return body[len(ctx.command.name) :].strip()
