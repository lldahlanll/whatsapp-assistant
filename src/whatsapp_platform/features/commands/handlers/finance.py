"""FinanceCommandHandler — !finance command with sub-command routing."""

from __future__ import annotations

import re
from decimal import Decimal

import structlog

from whatsapp_platform.domain.entities.finance import AccountType
from whatsapp_platform.domain.exceptions import DomainException
from whatsapp_platform.features.commands.base import BaseCommandHandler
from whatsapp_platform.features.commands.context import CommandContext
from whatsapp_platform.features.finance.formatter import (
    FINANCE_SYSTEM_ERROR,
    format_accounts_list,
    format_audit_log,
    format_balance,
    format_budget_alert,
    format_budget_list,
    format_budget_progress,
    format_finance_error,
    format_monthly_report,
    format_transaction_added,
    format_transactions_list,
)
from whatsapp_platform.features.finance.parser import (
    parse_amount_from_text,
    parse_description_without_amount,
)
from whatsapp_platform.features.finance.service import (
    FinanceService,
    FinanceServiceError,
    InsufficientBalanceError,
)
from whatsapp_platform.shared.utils.timezone import now_local

logger = structlog.get_logger()

_INCOME_SUBCOMMANDS = ("masuk", "income", "pemasukan", "in", "tambah", "topup", "top-up")
_EXPENSE_SUBCOMMANDS = ("keluar", "expense", "pengeluaran", "out")
_TRANSFER_SUBCOMMANDS = ("transfer", "tf", "trf")

# Di grup hanya pencatatan yang diizinkan (balasannya tidak memuat saldo),
# selaras dengan GROUP_BLOCKED_TOOLS di jalur AI.
_GROUP_ALLOWED_SUBCOMMANDS = frozenset(
    _INCOME_SUBCOMMANDS + _EXPENSE_SUBCOMMANDS + _TRANSFER_SUBCOMMANDS
)

_CATEGORY_TYPE_WORDS: dict[str, str] = {
    "keluar": "expense", "pengeluaran": "expense", "expense": "expense",
    "masuk": "income", "pemasukan": "income", "income": "income",
}

_GROUP_PRIVATE_ONLY_TEXT = (
    "Data keuangan pribadi hanya bisa dilihat dan dikelola lewat chat pribadi.\n"
    "Di grup kamu hanya bisa mencatat transaksi (`masuk`, `keluar`, `transfer`)."
)

_HELP_TEXT = (
    "*PANDUAN PERINTAH FINANCE*\n"
    "━━━━━━━━━━━━━━━━━━\n"
    "*Pemasukan / Tambah Saldo:*\n"
    "  `!finance masuk 5jt gaji`\n"
    "  `!finance tambah 500rb freelance`\n"
    "  `!finance topup 100rb GoPay`\n"
    "\n"
    "*Pengeluaran:*\n"
    "  `!finance keluar 50rb makan siang`\n"
    "  `!finance keluar 150k bensin BCA`\n"
    "\n"
    "*Transfer:*\n"
    "  `!finance transfer 100rb BCA BRI`\n"
    "\n"
    "*Kategori:*\n"
    "  `!finance kategori` — daftar kategori\n"
    "  `!finance kategori tambah keluar Kopi` — kategori pengeluaran baru\n"
    "  `!finance kategori tambah masuk Sewa Kos` — kategori pemasukan baru\n"
    "  `!finance kategori hapus Kopi` — hapus kategori buatan sendiri\n"
    "  _Setelah dibuat, kategori bisa dipakai untuk transaksi & budget._\n"
    "\n"
    "*Budget / Anggaran:*\n"
    "  `!finance budget` — lihat semua budget bulan ini\n"
    "  `!finance budget makan 1jt` — atur budget (otomatis berulang tiap bulan)\n"
    "  `!finance budget makan` — cek progres budget\n"
    "  `!finance budget hapus makan` — hapus budget & hentikan perulangan\n"
    "  `!finance dihapus` — riwayat data yang dihapus (transaksi, rekening, budget)\n"
    "  _Bot memberi peringatan saat pemakaian budget melewati 80% dan 100%._\n"
    "\n"
    "*Saldo & Laporan:*\n"
    "  `!finance saldo` — lihat semua saldo\n"
    "  `!finance riwayat [n]` — transaksi terakhir\n"
    "  `!finance laporan [bulan]` — laporan bulanan\n"
    "\n"
    "*Rekening:*\n"
    "  `!finance rekening` — daftar rekening\n"
    "  `!finance rekening baru BCA bank 5jt`\n"
    "  `!finance rekening baru GoPay ewallet 200rb`\n"
    "  `!finance rekening hapus BCA` — hapus rekening (perlu konfirmasi)\n"
    "  _Format baru: baru <nama> [tipe] [saldo_awal]_\n"
    "  _Tipe: cash · bank · ewallet · savings · deposit · investment_\n"
    "\n"
    "*Reset (Hapus Semua Data):*\n"
    "  `!finance reset` — preview data yang akan dihapus\n"
    "  `!finance reset YA` — hapus semua data (tidak bisa dibatalkan)\n"
    "\n"
    "━━━━━━━━━━━━━━━━━━\n"
    "_Atau cukup ngobrol natural dengan Nara:_\n"
    "  _'buat rekening BCA dengan saldo awal 5 juta'_\n"
    "  _'tambah saldo BCA 500rb'_\n"
    "  _'catat pengeluaran 50rb buat makan'_\n"
    "  _'berapa saldo aku sekarang?'_\n"
    "  _'budget makan bulan ini 1 juta'_\n"
    "  _'laporan keuangan bulan ini'_\n"
    "  _'hapus rekening BCA'_\n"
    "  _'reset semua data keuangan aku'_"
)


def _command_idempotency_key(ctx: CommandContext) -> str | None:
    """Event pesan yang sama diproses dua kali tidak boleh mencatat transaksi dua kali."""
    return f"cmd:{ctx.message.id[:64]}" if ctx.message.id else None


class FinanceCommandHandler(BaseCommandHandler):

    def __init__(self, finance_service: FinanceService) -> None:
        self._svc = finance_service

    @property
    def command_name(self) -> str:
        return "finance"

    @property
    def description(self) -> str:
        return "Pencatatan keuangan pribadi (!finance saldo/masuk/keluar/transfer/laporan)"

    async def handle(self, ctx: CommandContext) -> None:
        owner_jid = str(ctx.message.sender_jid)
        args = ctx.command.args

        if not args or args[0].lower() in ("help", "bantuan", "panduan"):
            await ctx.reply(_HELP_TEXT)
            return

        sub = args[0].lower()
        rest = args[1:]
        is_group = ctx.message.chat_jid.is_group

        if is_group and sub not in _GROUP_ALLOWED_SUBCOMMANDS:
            await ctx.reply(_GROUP_PRIVATE_ONLY_TEXT)
            return

        try:
            if sub in ("saldo", "balance", "kas"):
                await self._handle_balance(ctx, owner_jid)

            elif sub in _INCOME_SUBCOMMANDS:
                await self._handle_income(ctx, owner_jid, rest)

            elif sub in _EXPENSE_SUBCOMMANDS:
                await self._handle_expense(ctx, owner_jid, rest)

            elif sub in _TRANSFER_SUBCOMMANDS:
                await self._handle_transfer(ctx, owner_jid, rest)

            elif sub in ("riwayat", "history", "transaksi", "tx"):
                await self._handle_history(ctx, owner_jid, rest)

            elif sub in ("laporan", "report", "rekap"):
                await self._handle_report(ctx, owner_jid, rest)

            elif sub in ("rekening", "account", "rek", "acc"):
                await self._handle_account(ctx, owner_jid, rest)

            elif sub in ("kategori", "category", "categories", "cat"):
                await self._handle_categories(ctx, owner_jid, rest)

            elif sub in ("budget", "anggaran"):
                await self._handle_budget(ctx, owner_jid, rest)

            elif sub in ("dihapus", "deleted", "audit", "sampah"):
                await self._handle_audit(ctx, owner_jid, rest)

            elif sub in ("reset", "hapus_semua", "clear_all"):
                await self._handle_reset(ctx, owner_jid, rest)

            else:
                await ctx.reply(
                    f"Sub-command `{sub}` tidak dikenali.\n"
                    "Ketik `!finance help` untuk melihat panduan penggunaan."
                )

        except InsufficientBalanceError as exc:
            # Pesan asli memuat nominal saldo; jangan bocorkan di grup.
            await ctx.reply(
                "Saldo rekening tidak mencukupi. Cek detail saldo lewat chat pribadi."
                if is_group
                else format_finance_error(exc)
            )
        except FinanceServiceError as exc:
            await ctx.reply(format_finance_error(exc))
        except (DomainException, ValueError) as exc:
            await ctx.reply(format_finance_error(exc))
        except Exception as exc:
            # Galat database bisa memuat SQL dan nominal; cukup di log, jangan dikirim ke chat.
            logger.error("Finance command failed", sub=sub, error_type=type(exc).__name__, exc_info=True)
            await ctx.reply(FINANCE_SYSTEM_ERROR)

    # ── Sub-command handlers ──────────────────────────────────────────────────

    async def _handle_balance(self, ctx: CommandContext, owner_jid: str) -> None:
        data = await self._svc.get_total_balance(owner_jid)
        await ctx.reply(format_balance(data))

    async def _extract_account_and_clean_desc(
        self, owner_jid: str, text: str, description: str | None
    ) -> tuple[str | None, str | None]:
        """Cari apakah nama salah satu rekening pengguna disebut di teks."""
        accounts = await self._svc.get_accounts(owner_jid)
        if not accounts:
            return None, description

        matched_account = None
        for acc in accounts:
            pattern = rf"\b{re.escape(acc.name)}\b"
            if re.search(pattern, text, re.IGNORECASE):
                matched_account = acc
                break

        if matched_account:
            if description:
                pattern = rf"(?:ke|dari|di)?\s*\b{re.escape(matched_account.name)}\b"
                cleaned = re.sub(pattern, "", description, flags=re.IGNORECASE).strip()
                description = cleaned or None
            return matched_account.id, description

        if len(accounts) == 1:
            return accounts[0].id, description

        return None, description

    async def _handle_income(
        self, ctx: CommandContext, owner_jid: str, rest: list[str]
    ) -> None:
        if not rest:
            await ctx.reply("Contoh: `!finance masuk 5jt gaji bulan ini` atau `!finance tambah 100rb BCA`")
            return
        text = " ".join(rest)
        amount = parse_amount_from_text(text)
        if not amount or amount <= 0:
            await ctx.reply(
                "Jumlah tidak terbaca. Contoh: `!finance masuk 5jt gaji`"
            )
            return
        description = parse_description_without_amount(text) or None
        account_id, description = await self._extract_account_and_clean_desc(
            owner_jid, text, description
        )
        tx = await self._svc.add_income(
            owner_jid=owner_jid,
            amount=amount,
            description=description,
            account_id=account_id,
            idempotency_key=_command_idempotency_key(ctx),
        )
        await ctx.reply(format_transaction_added(tx))

    async def _handle_expense(
        self, ctx: CommandContext, owner_jid: str, rest: list[str]
    ) -> None:
        if not rest:
            await ctx.reply("Contoh: `!finance keluar 50rb makan siang`")
            return
        text = " ".join(rest)
        amount = parse_amount_from_text(text)
        if not amount or amount <= 0:
            await ctx.reply(
                "Jumlah tidak terbaca. Contoh: `!finance keluar 50rb makan`"
            )
            return
        description = parse_description_without_amount(text) or None
        account_id, description = await self._extract_account_and_clean_desc(
            owner_jid, text, description
        )
        tx = await self._svc.add_expense(
            owner_jid=owner_jid,
            amount=amount,
            description=description,
            account_id=account_id,
            idempotency_key=_command_idempotency_key(ctx),
        )
        reply = format_transaction_added(tx)
        alert = await self._svc.get_budget_alert(owner_jid, tx)
        if alert:
            reply = f"{reply}\n\n{format_budget_alert(alert)}"
        await ctx.reply(reply)

    async def _handle_transfer(
        self, ctx: CommandContext, owner_jid: str, rest: list[str]
    ) -> None:
        if len(rest) < 3:
            await ctx.reply(
                "Format: `!finance transfer <jumlah> <dari> <ke>`\n"
                "Contoh: `!finance transfer 500rb BCA BRI`"
            )
            return
        text = " ".join(rest)
        amount = parse_amount_from_text(text)
        if not amount or amount <= 0:
            await ctx.reply("Jumlah tidak terbaca.")
            return

        from_name = rest[-2]
        to_name = rest[-1]

        from_acc = await self._svc.find_account_by_name(owner_jid, from_name)
        to_acc = await self._svc.find_account_by_name(owner_jid, to_name)

        if not from_acc:
            await ctx.reply(
                f"Rekening *{from_name}* tidak ditemukan.\n"
                "Lihat rekening dengan `!finance rekening`."
            )
            return
        if not to_acc:
            await ctx.reply(
                f"Rekening *{to_name}* tidak ditemukan.\n"
                "Lihat rekening dengan `!finance rekening`."
            )
            return

        tx = await self._svc.transfer(
            owner_jid=owner_jid,
            amount=amount,
            from_account_id=from_acc.id,
            to_account_id=to_acc.id,
            idempotency_key=_command_idempotency_key(ctx),
        )
        await ctx.reply(format_transaction_added(tx))

    async def _handle_history(
        self, ctx: CommandContext, owner_jid: str, rest: list[str]
    ) -> None:
        limit = 10
        if rest:
            try:
                limit = min(int(rest[0]), 30)
            except ValueError:
                pass
        transactions = await self._svc.get_recent_transactions(owner_jid, limit=limit)
        await ctx.reply(format_transactions_list(transactions))

    async def _handle_audit(
        self, ctx: CommandContext, owner_jid: str, rest: list[str]
    ) -> None:
        limit = 15
        if rest:
            try:
                limit = max(1, min(int(rest[0]), 30))
            except ValueError:
                pass
        entries = await self._svc.get_audit_log(owner_jid, limit=limit)
        await ctx.reply(format_audit_log(entries))

    async def _handle_report(
        self, ctx: CommandContext, owner_jid: str, rest: list[str]
    ) -> None:
        import calendar

        month = None
        year = None
        if rest:
            month_map = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
            month_map_id = {
                "jan": 1, "feb": 2, "mar": 3, "apr": 4, "mei": 5, "jun": 6,
                "jul": 7, "agu": 8, "sep": 9, "okt": 10, "nov": 11, "des": 12,
                "januari": 1, "februari": 2, "maret": 3, "april": 4,
                "juni": 6, "juli": 7, "agustus": 8, "september": 9,
                "oktober": 10, "november": 11, "desember": 12,
            }
            arg = rest[0].lower()
            if arg in month_map:
                month = month_map[arg]
            elif arg in month_map_id:
                month = month_map_id[arg]
            else:
                try:
                    month = int(arg)
                except ValueError:
                    pass

        summary = await self._svc.get_monthly_report(owner_jid, year=year, month=month)
        await ctx.reply(format_monthly_report(summary))

    async def _handle_account(
        self, ctx: CommandContext, owner_jid: str, rest: list[str]
    ) -> None:
        if not rest or rest[0].lower() in ("list", "daftar", "semua"):
            accounts = await self._svc.get_accounts(owner_jid)
            await ctx.reply(format_accounts_list(accounts))
            return

        if rest[0].lower() == "baru":
            if len(rest) < 2:
                await ctx.reply(
                    "Format: `!finance rekening baru <nama> [tipe] [saldo_awal]`\n"
                    "Tipe: `cash`, `bank`, `ewallet`, `savings`, `deposit`, `investment`\n"
                    "Contoh:\n"
                    "  `!finance rekening baru BCA bank 5jt`\n"
                    "  `!finance rekening baru GoPay ewallet 200rb`\n"
                    "  `!finance rekening baru Kas` _(saldo awal 0)_"
                )
                return
            name = rest[1]
            acc_type = AccountType.CASH
            initial_balance = Decimal("0")

            type_map = {
                "cash": AccountType.CASH, "kas": AccountType.CASH, "tunai": AccountType.CASH, "fisik": AccountType.CASH,
                "bank": AccountType.BANK,
                "ewallet": AccountType.EWALLET, "dompet": AccountType.EWALLET,
                "savings": AccountType.SAVINGS, "tabungan": AccountType.SAVINGS,
                "deposit": AccountType.DEPOSIT, "deposito": AccountType.DEPOSIT,
                "investment": AccountType.INVESTMENT, "investasi": AccountType.INVESTMENT,
            }

            # Parse tipe dan saldo awal dari sisa argumen (urutan bebas)
            for token in rest[2:]:
                parsed = parse_amount_from_text(token)
                if parsed is not None and parsed > 0:
                    initial_balance = parsed
                elif token.lower() in type_map:
                    acc_type = type_map[token.lower()]

            acc = await self._svc.create_account(
                owner_jid, name, acc_type, initial_balance
            )
            saldo_str = f"Rp {int(initial_balance):,}".replace(",", ".")
            await ctx.reply(
                f"*Rekening baru berhasil dibuat!*\n"
                f"Nama: {acc.name}\n"
                f"Tipe: {acc.account_type.value}\n"
                f"Saldo awal: {saldo_str}"
            )
            return

        if rest[0].lower() in ("hapus", "delete", "remove"):
            if len(rest) < 2:
                await ctx.reply(
                    "Format: `!finance rekening hapus <nama_rekening> [YA]`\n"
                    "Contoh:\n"
                    "  `!finance rekening hapus BCA` _(akan meminta konfirmasi)_\n"
                    "  `!finance rekening hapus BCA YA` _(langsung konfirmasi)_"
                )
                return

            confirm_keywords = {"--konfirmasi", "-y", "--yes", "ya", "yes", "confirm", "konfirmasi"}
            tokens = [t for t in rest[1:] if t.lower() not in confirm_keywords]
            has_confirmation = any(t.lower() in confirm_keywords for t in rest[1:])
            target_name = " ".join(tokens).strip()

            if not target_name:
                await ctx.reply("Nama rekening belum ditentukan. Contoh: `!finance rekening hapus BCA`")
                return

            acc = await self._svc.find_account_by_name(owner_jid, target_name)
            if not acc:
                await ctx.reply(
                    f"Rekening *{target_name}* tidak ditemukan.\n"
                    "Lihat daftar rekening dengan `!finance rekening`."
                )
                return

            saldo_str = f"Rp {int(acc.balance):,}".replace(",", ".")

            if not has_confirmation:
                await ctx.reply(
                    "*KONFIRMASI HAPUS REKENING*\n"
                    "━━━━━━━━━━━━━━━━━━\n"
                    f"Apakah Anda yakin ingin menghapus rekening berikut?\n\n"
                    f"Nama: *{acc.name}*\n"
                    f"Tipe: *{acc.account_type.value}*\n"
                    f"Sisa Saldo: *{saldo_str}*\n\n"
                    "_Rekening akan dinonaktifkan dari daftar rekening aktif._\n\n"
                    "Ketik perintah berikut untuk konfirmasi:\n"
                    f"`!finance rekening hapus {acc.name} YA`\n"
                    f"_(atau `!finance rekening hapus {acc.name} --konfirmasi`)_"
                )
                return

            deleted_acc = await self._svc.delete_account(owner_jid, acc.id)
            await ctx.reply(
                "*Rekening Berhasil Dihapus!*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                f"Nama: {deleted_acc.name}\n"
                f"Tipe: {deleted_acc.account_type.value}\n"
                f"Saldo Terakhir: {saldo_str}"
            )
            return

        accounts = await self._svc.get_accounts(owner_jid)
        await ctx.reply(format_accounts_list(accounts))

    async def _handle_reset(
        self, ctx: CommandContext, owner_jid: str, rest: list[str]
    ) -> None:
        confirm_keywords = {"ya", "yes", "iya", "konfirmasi", "confirm", "-y", "--yes"}
        has_confirmation = any(t.lower() in confirm_keywords for t in rest)

        if not has_confirmation:
            # Tampilkan preview tanpa menghapus
            preview = await self._svc.get_reset_preview(owner_jid)
            await ctx.reply(
                "*RESET DATA FINANCE*\n"
                "━━━━━━━━━━━━━━━━━━\n"
                "Data berikut akan dihapus permanen:\n\n"
                f"  Rekening: *{preview['accounts']}*\n"
                f"  Transaksi: *{preview['transactions']}*\n"
                f"  Budget: *{preview['budgets']}*\n"
                f"  Kategori: *{preview['categories']}*\n\n"
                "_Aksi ini tidak dapat dibatalkan!_\n\n"
                "Ketik perintah berikut untuk konfirmasi:\n"
                "`!finance reset YA`"
            )
            return

        # Eksekusi reset
        counts = await self._svc.reset_all_data(owner_jid)
        await ctx.reply(
            "*Reset Data Finance Selesai!*\n"
            "━━━━━━━━━━━━━━━━━━\n"
            "Data yang telah dihapus:\n\n"
            f"  Rekening: *{counts.get('accounts', 0)}*\n"
            f"  Transaksi: *{counts.get('transactions', 0)}*\n"
            f"  Budget: *{counts.get('budgets', 0)}*\n"
            f"  Kategori: *{counts.get('categories', 0)}*\n\n"
            "_Data finance kamu sudah bersih dari nol._\n"
            "Kategori default akan dibuat otomatis saat pertama kali digunakan."
        )

    async def _handle_categories(
        self, ctx: CommandContext, owner_jid: str, rest: list[str] | None = None
    ) -> None:
        rest = rest or []
        action = rest[0].lower() if rest else ""

        if action in ("tambah", "baru", "buat", "add", "new"):
            args = rest[1:]
            category_type = "expense"
            if args and args[0].lower() in _CATEGORY_TYPE_WORDS:
                category_type = _CATEGORY_TYPE_WORDS[args[0].lower()]
                args = args[1:]
            if not args:
                await ctx.reply(
                    "Format: `!finance kategori tambah [keluar|masuk] <nama>`\n"
                    "Contoh: `!finance kategori tambah keluar Kopi`"
                )
                return
            cat = await self._svc.create_category(owner_jid, " ".join(args), category_type)
            label = "pengeluaran" if cat.category_type.value == "expense" else "pemasukan"
            await ctx.reply(
                f"Kategori {label} *{cat.icon or ''} {cat.name}* berhasil dibuat.\n"
                f"Atur budget-nya: `!finance budget {cat.name} <nominal>`"
                if label == "pengeluaran"
                else f"Kategori {label} *{cat.icon or ''} {cat.name}* berhasil dibuat."
            )
            return

        if action in ("hapus", "delete", "remove"):
            args = rest[1:]
            category_type = None
            if args and args[0].lower() in _CATEGORY_TYPE_WORDS:
                category_type = _CATEGORY_TYPE_WORDS[args[0].lower()]
                args = args[1:]
            if not args:
                await ctx.reply("Format: `!finance kategori hapus <nama>`")
                return
            cat = await self._svc.delete_category(owner_jid, " ".join(args), category_type)
            await ctx.reply(f"Kategori *{cat.name}* berhasil dihapus.")
            return

        categories = await self._svc.get_categories(owner_jid)
        expense_cats = [c for c in categories if c.category_type.value == "expense"]
        income_cats = [c for c in categories if c.category_type.value == "income"]

        def _line(c) -> str:
            return f"  • {c.name}" + ("" if c.is_default else " _(buatan sendiri)_")

        lines = ["*Kategori Keuangan*", "━━━━━━━━━━━━━━━━━━"]
        lines.append("*Pengeluaran:*")
        lines.extend(_line(c) for c in expense_cats)
        lines.append("")
        lines.append("*Pemasukan:*")
        lines.extend(_line(c) for c in income_cats)
        lines.append("")
        lines.append("_Tambah kategori: `!finance kategori tambah keluar <nama>`_")

        await ctx.reply("\n".join(lines))

    async def _handle_budget(
        self, ctx: CommandContext, owner_jid: str, rest: list[str]
    ) -> None:
        now = now_local()

        # 1. List budgets: "!finance budget" or "!finance budget list" or "!finance budget semua"
        if not rest or rest[0].lower() in ("list", "daftar", "semua"):
            budgets = await self._svc.list_budgets(owner_jid)
            await ctx.reply(format_budget_list(budgets, now.month, now.year))
            return

        # 2. Delete budget: "!finance budget hapus <kategori>"
        if rest[0].lower() in ("hapus", "delete", "remove"):
            if len(rest) < 2:
                await ctx.reply("Format: `!finance budget hapus <kategori>`\nContoh: `!finance budget hapus makan`")
                return
            category_name = " ".join(rest[1:])
            await self._svc.delete_budget(owner_jid, category_name)
            await ctx.reply(f"Budget untuk kategori *{category_name}* berhasil dihapus "
                "dan tidak akan diulang lagi bulan depan.")
            return

        # 3. Check if an amount is present -> Create / Update budget
        text = " ".join(rest)
        amount = parse_amount_from_text(text)
        if amount is not None and amount > 0:
            category_name = parse_description_without_amount(text)
            if not category_name:
                category_name = rest[0]
            progress = await self._svc.set_budget(owner_jid, category_name, amount)
            await ctx.reply(f"*Budget Berhasil Diatur!*\n\n{format_budget_progress(progress)}")
            return

        # 4. No amount -> View single budget progress: "!finance budget <kategori>"
        category_name = text
        progress = await self._svc.get_budget_progress(owner_jid, category_name)
        if not progress:
            await ctx.reply(
                f"ℹ️ Belum ada budget untuk kategori *{category_name}* bulan ini.\n"
                f"Gunakan `!finance budget {category_name} <nominal>` untuk membuatnya."
            )
        else:
            await ctx.reply(format_budget_progress(progress))

