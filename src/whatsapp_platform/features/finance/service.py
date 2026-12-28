"""FinanceService — business logic layer for personal finance tracking."""

from __future__ import annotations

import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import TYPE_CHECKING

import structlog

from whatsapp_platform.domain.entities.finance import (
    AccountType,
    BudgetAlert,
    BudgetProgress,
    CategoryType,
    FinanceAccount,
    FinanceAuditEntry,
    FinanceBudget,
    FinanceCategory,
    FinanceTransaction,
    MonthlySummary,
    TransactionType,
)
from whatsapp_platform.domain.exceptions import (
    FinanceBalanceConflictError,
    FinanceTransactionChangedError,
    FinanceTransactionConflictError,
)
from whatsapp_platform.features.finance.default_categories import (
    ALL_DEFAULT_CATEGORIES,
    EXPENSE_KEYWORD_MAP,
    INCOME_KEYWORD_MAP,
)
from whatsapp_platform.features.finance.parser import (
    guess_category_from_text,
)
from whatsapp_platform.shared.utils.timezone import month_bounds_utc, now_local, to_local

if TYPE_CHECKING:
    from whatsapp_platform.domain.repositories.finance_repository import IFinanceRepository

logger = structlog.get_logger()


class FinanceServiceError(Exception):
    pass


class AccountNotFoundError(FinanceServiceError):
    pass


class AccountRequiredError(FinanceServiceError):
    pass


class InsufficientBalanceError(FinanceServiceError):
    pass


class InvalidAmountError(FinanceServiceError):
    pass


class TransactionNotFoundError(FinanceServiceError):
    pass


class TransactionAlreadyReversedError(FinanceServiceError):
    pass


class TransactionChangedError(FinanceServiceError):
    pass


class CategoryNotFoundError(FinanceServiceError):
    pass


class CategoryAlreadyExistsError(FinanceServiceError):
    pass


class CategoryInUseError(FinanceServiceError):
    pass


class BudgetNotFoundError(FinanceServiceError):
    pass


class ReversalTransactionError(FinanceServiceError):
    """Baris pembatalan (reversal) tidak boleh di-reverse, diubah, atau dihapus."""

    def __init__(self, tx: FinanceTransaction) -> None:
        super().__init__(
            f"Transaksi '{tx.human_tx_id or tx.id}' adalah pembatalan dari transaksi lain "
            "dan tidak bisa diubah, dihapus, atau dibatalkan lagi."
        )



# Kolom uang NUMERIC(18,2): nominal dibulatkan 2 desimal dan dibatasi agar saldo tidak melebihi kolom.
DEFAULT_CASH_NAME = "Kas"
CASH_NAMES = frozenset({"kas", "cash", "tunai", "kas tunai", "uang tunai", "uang cash", "duit cash"})
MAX_AMOUNT = Decimal("1000000000000")  # 1 triliun
_CENTS = Decimal("0.01")

# Kategori buatan user: batas jumlah per user dan panjang nama.
MAX_CUSTOM_CATEGORIES = 50
CATEGORY_NAME_MAX_LEN = 40
ACCOUNT_NAME_MAX_LEN = 100  # batas kolom finance_accounts.name
DEFAULT_CUSTOM_CATEGORY_ICON = "🏷️"


def _parse_category_type(value: str | CategoryType | None) -> CategoryType | None:
    """'pengeluaran'/'expense'/'keluar' -> EXPENSE, 'pemasukan'/'income'/'masuk' -> INCOME."""
    if value is None or isinstance(value, CategoryType):
        return value
    v = str(value).strip().lower()
    if v in ("expense", "pengeluaran", "keluar", "out", "spending"):
        return CategoryType.EXPENSE
    if v in ("income", "pemasukan", "masuk", "in", "pendapatan"):
        return CategoryType.INCOME
    if not v:
        return None
    raise FinanceServiceError(
        f"Tipe kategori '{value}' tidak valid. Gunakan 'pengeluaran' atau 'pemasukan'."
    )


# Persentase pemakaian budget yang memicu peringatan saat pertama kali terlewati.
BUDGET_ALERT_THRESHOLDS: tuple[int, ...] = (80, 100)


def _normalize_amount(amount: Decimal, too_small_message: str) -> Decimal:
    """Bulatkan ke 2 desimal; tolak nominal <= 0, bukan angka, atau di atas batas."""
    try:
        if not amount.is_finite():
            raise InvalidAmountError("Jumlah tidak valid.")
        normalized = amount.quantize(_CENTS, rounding=ROUND_HALF_UP)
    except (ArithmeticError, AttributeError) as exc:
        raise InvalidAmountError("Jumlah tidak valid.") from exc
    if normalized <= 0:
        raise InvalidAmountError(too_small_message)
    if normalized > MAX_AMOUNT:
        raise InvalidAmountError("Jumlah terlalu besar (maksimal Rp 1.000.000.000.000).")
    return normalized


@contextmanager
def _translate_conflicts() -> Iterator[None]:
    """Ubah konflik dari repository (cek atomik di DB) menjadi error yang ramah user."""
    try:
        yield
    except FinanceBalanceConflictError as exc:
        raise InsufficientBalanceError(
            "Saldo rekening tidak mencukupi (saldo berubah saat diproses). Cek saldo lalu coba lagi."
        ) from exc
    except FinanceTransactionChangedError as exc:
        raise TransactionChangedError(
            "Transaksi ini baru saja berubah, jadi koreksi ini tidak disimpan. Cek riwayat lalu coba lagi."
        ) from exc
    except FinanceTransactionConflictError as exc:
        raise TransactionAlreadyReversedError("Transaksi sudah pernah di-reverse.") from exc


def _generate_human_tx_id() -> str:
    now = now_local()
    return f"TXN-{now.strftime('%Y%m%d')}-{uuid.uuid4().hex[:6].upper()}"


class FinanceService:
    def __init__(self, repo: IFinanceRepository) -> None:
        self._repo = repo

    # ── Setup ─────────────────────────────────────────────────────────────────

    async def ensure_defaults(self, owner_jid: str) -> None:
        """Create default categories if user has none yet."""
        categories = await self._repo.get_categories(owner_jid)
        if not categories:
            for cat in ALL_DEFAULT_CATEGORIES:
                await self._repo.create_category(
                    FinanceCategory(
                        id=str(uuid.uuid4()),
                        owner_jid=owner_jid,
                        name=cat["name"],
                        category_type=cat["type"],
                        icon=cat["icon"],
                        is_default=True,
                        created_at=datetime.now(UTC),
                    )
                )
            logger.info("Seeded default categories", owner=owner_jid)

    # ── Accounts ──────────────────────────────────────────────────────────────

    async def create_account(
        self,
        owner_jid: str,
        name: str,
        account_type: AccountType = AccountType.CASH,
        initial_balance: Decimal = Decimal("0"),
        currency: str = "IDR",
    ) -> FinanceAccount:
        if len(name) > ACCOUNT_NAME_MAX_LEN:
            raise FinanceServiceError(f"Nama rekening maksimal {ACCOUNT_NAME_MAX_LEN} karakter.")
        if name.strip().lower() in CASH_NAMES:
            # "buat rekening kas saldo awal 300rb": isi Kas bawaan yang masih kosong, jangan buat Kas kedua.
            for existing in await self._repo.get_accounts(owner_jid):
                if existing.name.lower() in CASH_NAMES and existing.balance == 0:
                    await self._repo.update_account_balance(existing.id, initial_balance)
                    existing.balance = initial_balance
                    return existing
        account = FinanceAccount(
            id=str(uuid.uuid4()),
            owner_jid=owner_jid,
            name=name,
            account_type=account_type,
            currency=currency,
            balance=initial_balance,
            is_active=True,
            created_at=datetime.now(UTC),
        )
        return await self._repo.create_account(account)

    async def _ensure_cash_account(self, owner_jid: str) -> None:
        """Setiap user punya "Kas" bersaldo 0. Bila sudah dihapus user, tidak dibuat lagi."""
        await self._repo.ensure_cash_account(
            FinanceAccount(
                id=str(uuid.uuid4()),
                owner_jid=owner_jid,
                name=DEFAULT_CASH_NAME,
                account_type=AccountType.CASH,
                currency="IDR",
                balance=Decimal("0"),
                is_active=True,
                created_at=datetime.now(UTC),
            ),
            CASH_NAMES,
        )

    async def get_accounts(self, owner_jid: str) -> list[FinanceAccount]:
        await self.ensure_defaults(owner_jid)
        await self._ensure_cash_account(owner_jid)
        return await self._repo.get_accounts(owner_jid)

    async def get_categories(
        self, owner_jid: str, category_type: str | None = None
    ) -> list[FinanceCategory]:
        """Ambil kategori yang tersedia. Pastikan defaults sudah di-seed."""
        await self.ensure_defaults(owner_jid)
        categories = await self._repo.get_categories(owner_jid)
        if category_type:
            ct = category_type.lower()
            categories = [c for c in categories if c.category_type.value == ct]
        return categories

    async def get_total_balance(self, owner_jid: str) -> dict:
        accounts = await self.get_accounts(owner_jid)
        total = sum(a.balance for a in accounts)
        available_balance = sum(a.balance for a in accounts if a.is_available_balance)
        investment_balance = sum(a.balance for a in accounts if a.is_investment)
        return {
            "total": total,
            "available_balance": available_balance,
            "investment_balance": investment_balance,
            "currency": "IDR",
            "accounts": [
                {
                    "id": a.id,
                    "name": a.name,
                    "balance": a.balance,
                    "type": a.account_type.value,
                    "classification": a.classification,
                }
                for a in accounts
            ],
        }

    async def _resolve_account(
        self, owner_jid: str, account_id: str | None
    ) -> FinanceAccount:
        if account_id:
            acc = await self._repo.get_account_by_id(account_id, owner_jid)
            if not acc:
                raise AccountNotFoundError(f"Rekening '{account_id}' tidak ditemukan.")
            return acc

        accounts = await self.get_accounts(owner_jid)
        if not accounts:
            raise AccountNotFoundError(
                "Belum ada rekening/dompet terdaftar. Silakan buat rekening terlebih dahulu "
                "(contoh: 'buat rekening BCA saldo awal 1jt' atau '!finance rekening baru BCA bank 1jt')."
            )
        # Kas yang masih kosong bukan pilihan yang perlu ditanyakan.
        in_use = [a for a in accounts if a.account_type != AccountType.CASH or a.balance != 0] or accounts
        if len(in_use) == 1:
            return in_use[0]

        acc_names = ", ".join(f"'{a.name}'" for a in accounts)
        raise AccountRequiredError(
            f"Rekening/dompet belum ditentukan. Silakan sebutkan rekening yang digunakan ({acc_names})."
        )

    async def find_account_by_name(
        self, owner_jid: str, name: str
    ) -> FinanceAccount | None:
        """Cari rekening aktif berdasarkan nama.

        Urutan: nama persis (tanpa beda huruf besar/kecil), lalu kecocokan kata utuh
        ("tabungan" → "BCA Tabungan", "rekening BCA" → "BCA"). Jika lebih dari satu
        rekening cocok, minta user memilih alih-alih menebak.
        """
        accounts = await self.get_accounts(owner_jid)
        name_lower = name.strip().lower()
        if not name_lower:
            return None

        exact = [a for a in accounts if a.name.lower() == name_lower]
        if exact:
            return exact[0]

        def word_match(needle: str, haystack: str) -> bool:
            return re.search(rf"(?<!\w){re.escape(needle)}(?!\w)", haystack) is not None

        matches = [
            a for a in accounts
            if word_match(name_lower, a.name.lower()) or word_match(a.name.lower(), name_lower)
        ]
        if not matches and name_lower in CASH_NAMES:
            matches = [a for a in accounts if a.account_type == AccountType.CASH]
        if len(matches) > 1:
            names = ", ".join(f"'{a.name}'" for a in matches)
            raise AccountRequiredError(
                f"Ada beberapa rekening yang cocok dengan '{name}': {names}. Sebutkan nama lengkapnya."
            )
        return matches[0] if matches else None

    async def delete_account(
        self, owner_jid: str, name_or_id: str
    ) -> FinanceAccount:
        """Menonaktifkan / menghapus rekening berdasarkan ID atau nama."""
        acc = await self._repo.get_account_by_id(name_or_id, owner_jid)
        if not acc:
            acc = await self.find_account_by_name(owner_jid, name_or_id)

        if not acc:
            raise AccountNotFoundError(f"Rekening '{name_or_id}' tidak ditemukan.")

        success = await self._repo.delete_account(acc.id, owner_jid)
        if not success:
            raise FinanceServiceError(f"Gagal menghapus rekening '{acc.name}'.")

        logger.info("Account deleted/deactivated", owner=owner_jid, account_id=acc.id, name=acc.name)
        return acc

    # ── Categories ────────────────────────────────────────────────────────────

    async def _categories_of_type(
        self, owner_jid: str, category_type: CategoryType
    ) -> list[FinanceCategory]:
        await self.ensure_defaults(owner_jid)
        return [c for c in await self._repo.get_categories(owner_jid) if c.category_type == category_type]

    async def create_category(
        self,
        owner_jid: str,
        name: str,
        category_type: str | CategoryType,
        icon: str | None = None,
    ) -> FinanceCategory:
        """Buat kategori pemasukan/pengeluaran baru milik user."""
        ctype = _parse_category_type(category_type)
        if ctype is None:
            raise FinanceServiceError("Sebutkan tipe kategori: 'pengeluaran' atau 'pemasukan'.")
        clean = " ".join((name or "").split())
        if len(clean) < 2:
            raise FinanceServiceError("Nama kategori minimal 2 karakter.")
        if len(clean) > CATEGORY_NAME_MAX_LEN:
            raise FinanceServiceError(f"Nama kategori maksimal {CATEGORY_NAME_MAX_LEN} karakter.")

        await self.ensure_defaults(owner_jid)
        all_categories = await self._repo.get_categories(owner_jid)
        for c in all_categories:
            if c.category_type == ctype and c.name.lower() == clean.lower():
                raise CategoryAlreadyExistsError(f"Kategori '{c.name}' sudah ada.")
        if sum(1 for c in all_categories if not c.is_default) >= MAX_CUSTOM_CATEGORIES:
            raise FinanceServiceError(
                f"Batas {MAX_CUSTOM_CATEGORIES} kategori buatan sendiri sudah tercapai. "
                "Hapus kategori yang tidak dipakai dulu."
            )

        icon_clean = (icon or "").strip()
        category = await self._repo.create_category(
            FinanceCategory(
                id=str(uuid.uuid4()),
                owner_jid=owner_jid,
                name=clean,
                category_type=ctype,
                icon=icon_clean if 0 < len(icon_clean) <= 8 else DEFAULT_CUSTOM_CATEGORY_ICON,
                is_default=False,
                created_at=datetime.now(UTC),
            )
        )
        logger.info("Category created", owner=owner_jid, name=clean, type=ctype.value)
        return category

    async def delete_category(
        self,
        owner_jid: str,
        name: str,
        category_type: str | CategoryType | None = None,
    ) -> FinanceCategory:
        """Hapus kategori buatan user. Kategori default & yang masih dipakai tidak bisa dihapus."""
        ctype = _parse_category_type(category_type)
        await self.ensure_defaults(owner_jid)
        name_clean = " ".join((name or "").split()).lower()
        matches = [
            c for c in await self._repo.get_categories(owner_jid)
            if c.name.lower() == name_clean and (ctype is None or c.category_type == ctype)
        ]
        if not matches:
            raise CategoryNotFoundError(f"Kategori '{name}' tidak ditemukan.")
        if len(matches) > 1:
            raise FinanceServiceError(
                f"Ada kategori '{matches[0].name}' untuk pemasukan dan pengeluaran. "
                "Sebutkan tipenya (pemasukan/pengeluaran)."
            )
        category = matches[0]
        if category.is_default:
            raise FinanceServiceError(f"Kategori default '{category.name}' tidak bisa dihapus.")

        usage = await self._repo.count_category_usage(owner_jid, category.id)
        if usage["transactions"] or usage["budgets"]:
            parts = []
            if usage["transactions"]:
                parts.append(f"{usage['transactions']} transaksi")
            if usage["budgets"]:
                parts.append(f"{usage['budgets']} budget")
            raise CategoryInUseError(
                f"Kategori '{category.name}' masih dipakai oleh {' dan '.join(parts)}, "
                "jadi tidak bisa dihapus. Hapus/ubah dulu data tersebut."
            )

        await self._repo.delete_category(owner_jid, category.id)
        logger.info("Category deleted", owner=owner_jid, name=category.name)
        return category

    async def _resolve_category(
        self, owner_jid: str, category_name: str | None, tx_type: TransactionType
    ) -> FinanceCategory | None:
        if not category_name:
            return None
        ctype = CategoryType.EXPENSE if tx_type == TransactionType.EXPENSE else CategoryType.INCOME
        name_clean = " ".join(category_name.split()).lower()
        for c in await self._categories_of_type(owner_jid, ctype):
            if c.name.lower() == name_clean:
                return c
        return None

    async def _auto_category(
        self, owner_jid: str, text: str, tx_type: TransactionType
    ) -> FinanceCategory | None:
        if not text:
            return None
        ctype = CategoryType.EXPENSE if tx_type == TransactionType.EXPENSE else CategoryType.INCOME
        categories = await self._categories_of_type(owner_jid, ctype)
        text_lower = text.lower()

        # Kategori buatan user lebih spesifik dari keyword bawaan ("kopi" -> "Kopi", bukan "Makanan").
        # Nama terpanjang dulu agar "Kopi Susu" menang atas "Kopi".
        custom = sorted((c for c in categories if not c.is_default), key=lambda c: -len(c.name))
        for c in custom:
            if re.search(rf"(?<!\w){re.escape(c.name.lower())}(?!\w)", text_lower):
                return c

        keyword_map = (
            EXPENSE_KEYWORD_MAP if tx_type == TransactionType.EXPENSE else INCOME_KEYWORD_MAP
        )
        guessed_name = guess_category_from_text(text, keyword_map)
        if guessed_name:
            for c in categories:
                if c.name.lower() == guessed_name.lower():
                    return c
        return None

    # ── Income ────────────────────────────────────────────────────────────────

    async def add_income(
        self,
        owner_jid: str,
        amount: Decimal,
        description: str | None = None,
        category_name: str | None = None,
        account_id: str | None = None,
        date: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> FinanceTransaction:
        amount = _normalize_amount(amount, "Jumlah pemasukan harus lebih dari 0.")

        if idempotency_key:
            existing = await self._repo.get_transaction_by_idempotency_key(owner_jid, idempotency_key)
            if existing:
                logger.info("Duplicate transaction prevented via idempotency key", key=idempotency_key)
                return existing

        await self.ensure_defaults(owner_jid)
        account = await self._resolve_account(owner_jid, account_id)
        category = await self._resolve_category(owner_jid, category_name, TransactionType.INCOME)
        if not category and description:
            category = await self._auto_category(owner_jid, description, TransactionType.INCOME)

        tx = FinanceTransaction(
            id=str(uuid.uuid4()),
            human_tx_id=_generate_human_tx_id(),
            idempotency_key=idempotency_key,
            owner_jid=owner_jid,
            account_id=account.id,
            transaction_type=TransactionType.INCOME,
            amount=amount,
            category_id=category.id if category else None,
            description=description,
            transaction_date=date or datetime.now(UTC),
            transfer_to_account_id=None,
            is_reversed=False,
            reversal_of_id=None,
            created_at=datetime.now(UTC),
            account_name=account.name,
            category_name=category.name if category else None,
            category_icon=category.icon if category else None,
        )

        with _translate_conflicts():
            saved_tx = await self._repo.save_transaction_atomic(tx, {account.id: amount})
        if saved_tx.account_name is None:
            saved_tx.account_name = account.name
        if saved_tx.category_name is None and category:
            saved_tx.category_name = category.name
            saved_tx.category_icon = category.icon
        logger.info("Income added atomically", owner=owner_jid, amount=str(amount), account=account.name)
        return saved_tx

    # ── Expense ───────────────────────────────────────────────────────────────

    async def add_expense(
        self,
        owner_jid: str,
        amount: Decimal,
        description: str | None = None,
        category_name: str | None = None,
        account_id: str | None = None,
        date: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> FinanceTransaction:
        amount = _normalize_amount(amount, "Jumlah pengeluaran harus lebih dari 0.")

        if idempotency_key:
            existing = await self._repo.get_transaction_by_idempotency_key(owner_jid, idempotency_key)
            if existing:
                logger.info("Duplicate transaction prevented via idempotency key", key=idempotency_key)
                return existing

        await self.ensure_defaults(owner_jid)
        account = await self._resolve_account(owner_jid, account_id)

        if account.balance < amount:
            shortfall = amount - account.balance
            raise InsufficientBalanceError(
                f"Saldo {account.name} Rp {account.balance:,.0f}, sedangkan transaksi Rp {amount:,.0f}. Kurang Rp {shortfall:,.0f}."
            )

        category = await self._resolve_category(owner_jid, category_name, TransactionType.EXPENSE)
        if not category and description:
            category = await self._auto_category(owner_jid, description, TransactionType.EXPENSE)

        tx = FinanceTransaction(
            id=str(uuid.uuid4()),
            human_tx_id=_generate_human_tx_id(),
            idempotency_key=idempotency_key,
            owner_jid=owner_jid,
            account_id=account.id,
            transaction_type=TransactionType.EXPENSE,
            amount=amount,
            category_id=category.id if category else None,
            description=description,
            transaction_date=date or datetime.now(UTC),
            transfer_to_account_id=None,
            is_reversed=False,
            reversal_of_id=None,
            created_at=datetime.now(UTC),
            account_name=account.name,
            category_name=category.name if category else None,
            category_icon=category.icon if category else None,
        )

        with _translate_conflicts():
            saved_tx = await self._repo.save_transaction_atomic(tx, {account.id: -amount})
        if saved_tx.account_name is None:
            saved_tx.account_name = account.name
        if saved_tx.category_name is None and category:
            saved_tx.category_name = category.name
            saved_tx.category_icon = category.icon
        logger.info("Expense added atomically", owner=owner_jid, amount=str(amount), account=account.name)
        return saved_tx

    # ── Transfer ──────────────────────────────────────────────────────────────

    async def transfer(
        self,
        owner_jid: str,
        amount: Decimal,
        from_account_id: str,
        to_account_id: str,
        description: str | None = None,
        date: datetime | None = None,
        idempotency_key: str | None = None,
    ) -> FinanceTransaction:
        amount = _normalize_amount(amount, "Jumlah transfer harus lebih dari 0.")

        if idempotency_key:
            existing = await self._repo.get_transaction_by_idempotency_key(owner_jid, idempotency_key)
            if existing:
                logger.info("Duplicate transfer prevented via idempotency key", key=idempotency_key)
                return existing

        from_acc = await self._repo.get_account_by_id(from_account_id, owner_jid)
        to_acc = await self._repo.get_account_by_id(to_account_id, owner_jid)

        if not from_acc:
            raise AccountNotFoundError("Rekening asal tidak ditemukan.")
        if not to_acc:
            raise AccountNotFoundError("Rekening tujuan tidak ditemukan.")
        if from_acc.id == to_acc.id:
            raise FinanceServiceError("Rekening asal dan tujuan tidak boleh sama.")

        if from_acc.balance < amount:
            shortfall = amount - from_acc.balance
            raise InsufficientBalanceError(
                f"Saldo {from_acc.name} Rp {from_acc.balance:,.0f}, sedangkan transaksi Rp {amount:,.0f}. Kurang Rp {shortfall:,.0f}."
            )

        tx = FinanceTransaction(
            id=str(uuid.uuid4()),
            human_tx_id=_generate_human_tx_id(),
            idempotency_key=idempotency_key,
            owner_jid=owner_jid,
            account_id=from_acc.id,
            transaction_type=TransactionType.TRANSFER,
            amount=amount,
            category_id=None,
            description=description or f"Transfer ke {to_acc.name}",
            transaction_date=date or datetime.now(UTC),
            transfer_to_account_id=to_acc.id,
            is_reversed=False,
            reversal_of_id=None,
            created_at=datetime.now(UTC),
            account_name=from_acc.name,
            transfer_to_account_name=to_acc.name,
        )

        balance_deltas = {from_acc.id: -amount, to_acc.id: amount}
        with _translate_conflicts():
            saved_tx = await self._repo.save_transaction_atomic(tx, balance_deltas)
        if saved_tx.account_name is None:
            saved_tx.account_name = from_acc.name
        if saved_tx.transfer_to_account_name is None:
            saved_tx.transfer_to_account_name = to_acc.name
        logger.info(
            "Transfer recorded atomically",
            owner=owner_jid,
            amount=str(amount),
            from_account=from_acc.name,
            to_account=to_acc.name,
        )
        return saved_tx

    # ── Reversal & Correction ─────────────────────────────────────────────────

    async def reverse_transaction(
        self,
        owner_jid: str,
        tx_id_or_human_id: str,
        reason: str | None = None,
        idempotency_key: str | None = None,
    ) -> FinanceTransaction:
        orig_tx = await self._repo.get_transaction_by_id(tx_id_or_human_id, owner_jid)
        if not orig_tx:
            raise TransactionNotFoundError(f"Transaksi '{tx_id_or_human_id}' tidak ditemukan.")
        if orig_tx.is_reversed:
            raise TransactionAlreadyReversedError(f"Transaksi '{tx_id_or_human_id}' sudah pernah di-reverse.")
        if orig_tx.reversal_of_id:
            raise ReversalTransactionError(orig_tx)

        from_acc = await self._repo.get_account_by_id(orig_tx.account_id, owner_jid)
        if not from_acc:
            raise AccountNotFoundError("Rekening transaksi tidak ditemukan.")

        balance_deltas: dict[str, Decimal] = {}
        if orig_tx.transaction_type == TransactionType.INCOME:
            if from_acc.balance < orig_tx.amount:
                raise InsufficientBalanceError(
                    f"Saldo {from_acc.name} ({from_acc.balance:,.0f}) tidak mencukupi untuk reversal pemasukan."
                )
            balance_deltas[from_acc.id] = -orig_tx.amount
        elif orig_tx.transaction_type == TransactionType.EXPENSE:
            balance_deltas[from_acc.id] = orig_tx.amount
        elif orig_tx.transaction_type == TransactionType.TRANSFER:
            if not orig_tx.transfer_to_account_id:
                raise FinanceServiceError("Transaksi transfer tidak memiliki rekening tujuan.")
            to_acc = await self._repo.get_account_by_id(orig_tx.transfer_to_account_id, owner_jid)
            if not to_acc:
                raise AccountNotFoundError("Rekening tujuan transfer tidak ditemukan.")
            if to_acc.balance < orig_tx.amount:
                raise InsufficientBalanceError(
                    f"Saldo {to_acc.name} ({to_acc.balance:,.0f}) tidak mencukupi untuk membatalkan transfer."
                )
            balance_deltas[from_acc.id] = orig_tx.amount
            balance_deltas[to_acc.id] = -orig_tx.amount

        rev_tx = FinanceTransaction(
            id=str(uuid.uuid4()),
            human_tx_id=_generate_human_tx_id(),
            idempotency_key=idempotency_key,
            owner_jid=owner_jid,
            account_id=orig_tx.account_id,
            transaction_type=orig_tx.transaction_type,
            amount=orig_tx.amount,
            category_id=orig_tx.category_id,
            description=reason or f"Reversal of {orig_tx.human_tx_id or orig_tx.id}",
            transaction_date=datetime.now(UTC),
            transfer_to_account_id=orig_tx.transfer_to_account_id,
            is_reversed=False,
            reversal_of_id=orig_tx.id,
            created_at=datetime.now(UTC),
        )

        with _translate_conflicts():
            saved_rev = await self._repo.reverse_transaction_atomic(
                original_tx_id=orig_tx.id,
                owner_jid=owner_jid,
                reversal_tx=rev_tx,
                balance_deltas=balance_deltas,
            )
        logger.info("Transaction reversed atomically", owner=owner_jid, orig_id=orig_tx.id)
        return saved_rev

    async def correct_transaction(
        self,
        owner_jid: str,
        original_tx_id: str,
        new_amount: Decimal,
        new_description: str | None = None,
        new_category_name: str | None = None,
        new_account_id: str | None = None,
        idempotency_key: str | None = None,
    ) -> FinanceTransaction:
        new_amount = _normalize_amount(new_amount, "Jumlah transaksi harus lebih dari 0.")

        orig_tx = await self._repo.get_transaction_by_id(original_tx_id, owner_jid)
        if not orig_tx:
            raise TransactionNotFoundError(f"Transaksi '{original_tx_id}' tidak ditemukan.")
        if orig_tx.is_reversed:
            raise TransactionAlreadyReversedError(
                f"Transaksi '{orig_tx.human_tx_id or orig_tx.id}' sudah di-reverse dan tidak dapat diubah."
            )
        if orig_tx.reversal_of_id:
            raise ReversalTransactionError(orig_tx)

        # 1. Resolve Account
        target_account_id = new_account_id or orig_tx.account_id
        target_acc = await self._repo.get_account_by_id(target_account_id, owner_jid)
        if not target_acc:
            raise AccountNotFoundError("Rekening transaksi tidak ditemukan.")

        orig_acc = (
            target_acc
            if target_account_id == orig_tx.account_id
            else await self._repo.get_account_by_id(orig_tx.account_id, owner_jid)
        )
        if not orig_acc:
            raise AccountNotFoundError("Rekening transaksi asal tidak ditemukan.")

        # 2. Resolve Category
        target_category_id = orig_tx.category_id
        target_category_name = orig_tx.category_name
        target_category_icon = orig_tx.category_icon

        if new_category_name:
            cat = await self._resolve_category(owner_jid, new_category_name, orig_tx.transaction_type)
            if cat:
                target_category_id = cat.id
                target_category_name = cat.name
                target_category_icon = cat.icon
        elif new_description and not target_category_id:
            cat = await self._auto_category(owner_jid, new_description, orig_tx.transaction_type)
            if cat:
                target_category_id = cat.id
                target_category_name = cat.name
                target_category_icon = cat.icon

        # 3. Validate against current balances (early, friendly errors). The repository
        #    re-checks atomically; balance_updates here are absolute targets that we
        #    convert to deltas below.
        balance_updates: dict[str, Decimal] = {}
        old_amount = orig_tx.amount

        if orig_tx.transaction_type == TransactionType.EXPENSE:
            if target_account_id == orig_tx.account_id:
                # Same account: delta = old_amount - new_amount
                # New balance = current_balance + old_amount - new_amount
                adj = old_amount - new_amount
                new_bal = orig_acc.balance + adj
                if new_bal < 0:
                    shortfall = abs(new_bal)
                    raise InsufficientBalanceError(
                        f"Saldo {orig_acc.name} tidak mencukupi untuk update nominal. Kurang Rp {shortfall:,.0f}."
                    )
                balance_updates[orig_acc.id] = new_bal
            else:
                # Different accounts:
                balance_updates[orig_acc.id] = orig_acc.balance + old_amount
                if target_acc.balance < new_amount:
                    shortfall = new_amount - target_acc.balance
                    raise InsufficientBalanceError(
                        f"Saldo {target_acc.name} Rp {target_acc.balance:,.0f}, sedangkan transaksi Rp {new_amount:,.0f}. Kurang Rp {shortfall:,.0f}."
                    )
                balance_updates[target_acc.id] = target_acc.balance - new_amount

        elif orig_tx.transaction_type == TransactionType.INCOME:
            if target_account_id == orig_tx.account_id:
                new_bal = orig_acc.balance - old_amount + new_amount
                if new_bal < 0:
                    shortfall = abs(new_bal)
                    raise InsufficientBalanceError(
                        f"Saldo {orig_acc.name} tidak mencukupi untuk penyesuaian pemasukan. Kurang Rp {shortfall:,.0f}."
                    )
                balance_updates[orig_acc.id] = new_bal
            else:
                new_orig_bal = orig_acc.balance - old_amount
                if new_orig_bal < 0:
                    shortfall = abs(new_orig_bal)
                    raise InsufficientBalanceError(
                        f"Saldo {orig_acc.name} tidak mencukupi untuk memindahkan pemasukan. Kurang Rp {shortfall:,.0f}."
                    )
                balance_updates[orig_acc.id] = new_orig_bal
                balance_updates[target_acc.id] = target_acc.balance + new_amount

        elif orig_tx.transaction_type == TransactionType.TRANSFER:
            to_acc_id = orig_tx.transfer_to_account_id
            if not to_acc_id:
                raise FinanceServiceError("Transaksi transfer tidak memiliki rekening tujuan.")
            to_acc = await self._repo.get_account_by_id(to_acc_id, owner_jid)
            if not to_acc:
                raise AccountNotFoundError("Rekening tujuan transfer tidak ditemukan.")

            if target_account_id == orig_tx.account_id:
                from_bal = orig_acc.balance + old_amount - new_amount
                if from_bal < 0:
                    shortfall = abs(from_bal)
                    raise InsufficientBalanceError(
                        f"Saldo {orig_acc.name} tidak mencukupi untuk update transfer. Kurang Rp {shortfall:,.0f}."
                    )
                to_bal = to_acc.balance - old_amount + new_amount
                if to_bal < 0:
                    shortfall = abs(to_bal)
                    raise InsufficientBalanceError(
                        f"Saldo {to_acc.name} tidak mencukupi untuk penyesuaian transfer. Kurang Rp {shortfall:,.0f}."
                    )
                balance_updates[orig_acc.id] = from_bal
                balance_updates[to_acc.id] = to_bal
            else:
                from_orig_bal = orig_acc.balance + old_amount
                to_bal = to_acc.balance - old_amount + new_amount
                if to_bal < 0:
                    shortfall = abs(to_bal)
                    raise InsufficientBalanceError(
                        f"Saldo {to_acc.name} tidak mencukupi untuk penyesuaian transfer. Kurang Rp {shortfall:,.0f}."
                    )
                if target_acc.balance < new_amount:
                    shortfall = new_amount - target_acc.balance
                    raise InsufficientBalanceError(
                        f"Saldo {target_acc.name} tidak mencukupi untuk transfer. Kurang Rp {shortfall:,.0f}."
                    )
                balance_updates[orig_acc.id] = from_orig_bal
                balance_updates[target_acc.id] = target_acc.balance - new_amount
                balance_updates[to_acc.id] = to_bal

        # 4. Construct updated FinanceTransaction
        updated_tx = FinanceTransaction(
            id=orig_tx.id,
            human_tx_id=orig_tx.human_tx_id,
            idempotency_key=idempotency_key or orig_tx.idempotency_key,
            owner_jid=orig_tx.owner_jid,
            account_id=target_acc.id,
            transaction_type=orig_tx.transaction_type,
            amount=new_amount,
            category_id=target_category_id,
            description=new_description if new_description is not None else orig_tx.description,
            transaction_date=orig_tx.transaction_date,
            transfer_to_account_id=orig_tx.transfer_to_account_id,
            is_reversed=False,
            reversal_of_id=orig_tx.reversal_of_id,
            created_at=orig_tx.created_at,
            account_name=target_acc.name,
            category_name=target_category_name,
            category_icon=target_category_icon,
            transfer_to_account_name=orig_tx.transfer_to_account_name,
        )

        current_balances = {orig_acc.id: orig_acc.balance, target_acc.id: target_acc.balance}
        if orig_tx.transaction_type == TransactionType.TRANSFER:
            current_balances[to_acc.id] = to_acc.balance
        balance_deltas = {
            acc_id: target - current_balances[acc_id] for acc_id, target in balance_updates.items()
        }
        with _translate_conflicts():
            saved = await self._repo.update_transaction_atomic(
                transaction=updated_tx,
                balance_deltas=balance_deltas,
                original=orig_tx,
            )
        logger.info(
            "Transaction updated atomically",
            owner=owner_jid,
            tx_id=orig_tx.id,
            old_amount=str(old_amount),
            new_amount=str(new_amount),
        )
        return saved

    # Alias update_transaction -> correct_transaction
    update_transaction = correct_transaction

    # ── Reports ───────────────────────────────────────────────────────────────

    async def get_monthly_report(
        self, owner_jid: str, year: int | None = None, month: int | None = None
    ) -> MonthlySummary:
        now = now_local()
        return await self._repo.get_monthly_summary(
            owner_jid,
            year=year or now.year,
            month=month or now.month,
        )

    async def get_recent_transactions(
        self,
        owner_jid: str,
        limit: int = 10,
        account_id: str | None = None,
        transaction_type: str | None = None,
        date_from=None,
        date_to=None,
        category_id: str | None = None,
        keyword: str | None = None,
    ) -> list[FinanceTransaction]:
        return await self._repo.get_transactions(
            owner_jid,
            limit=limit,
            account_id=account_id,
            transaction_type=transaction_type,
            date_from=date_from,
            date_to=date_to,
            category_id=category_id,
            keyword=keyword,
        )

    async def search_transactions(
        self,
        owner_jid: str,
        keyword: str | None = None,
        date=None,
        transaction_type: str | None = None,
        limit: int = 5,
    ) -> list[FinanceTransaction]:
        """Cari transaksi berdasarkan keyword deskripsi. Digunakan sebelum update/delete."""
        return await self._repo.search_transactions(
            owner_jid,
            keyword=keyword,
            date=date,
            transaction_type=transaction_type,
            limit=limit,
        )

    async def delete_transaction(
        self,
        owner_jid: str,
        tx_id_or_human_id: str,
    ) -> bool:
        """Hard delete transaksi dan kembalikan saldo ke kondisi sebelumnya."""
        # Pastikan transaksi ada dulu
        tx = await self._repo.get_transaction_by_id(tx_id_or_human_id, owner_jid)
        if not tx:
            raise TransactionNotFoundError(f"Transaksi '{tx_id_or_human_id}' tidak ditemukan.")
        if tx.is_reversed:
            raise TransactionAlreadyReversedError(
                f"Transaksi '{tx_id_or_human_id}' sudah di-reverse dan tidak dapat dihapus."
            )
        if tx.reversal_of_id:
            raise ReversalTransactionError(tx)
        success = await self._repo.delete_transaction(tx.id, owner_jid)
        if success:
            logger.info("Transaction soft-deleted", owner=owner_jid, tx_id=tx.id)
        return success

    async def get_expense_summary(
        self, owner_jid: str, year: int | None = None, month: int | None = None
    ) -> list:
        now = now_local()
        start, end = month_bounds_utc(year or now.year, month or now.month)

        return await self._repo.get_category_summary(owner_jid, start, end)

    # ── Budgets ───────────────────────────────────────────────────────────────

    async def resolve_expense_category(
        self, owner_jid: str, category_name: str
    ) -> FinanceCategory:
        # Budget hanya untuk kategori pengeluaran; jangan sampai "budget gaji" cocok ke kategori pemasukan.
        categories = await self._categories_of_type(owner_jid, CategoryType.EXPENSE)
        name_clean = " ".join(category_name.split()).lower()

        # 1. Exact match (case-insensitive)
        for c in categories:
            if c.name.lower() == name_clean:
                return c

        # 2. Substring match
        for c in categories:
            if name_clean in c.name.lower() or c.name.lower() in name_clean:
                return c

        # 3. Guess by keyword map
        guessed = guess_category_from_text(name_clean, EXPENSE_KEYWORD_MAP)
        if guessed:
            for c in categories:
                if c.name.lower() == guessed.lower():
                    return c

        raise CategoryNotFoundError(
            f"Kategori pengeluaran '{category_name}' belum ada. "
            "Buat dulu kategorinya, lalu atur budget-nya."
        )

    async def set_budget(
        self,
        owner_jid: str,
        category_name: str,
        amount: Decimal,
        month: int | None = None,
        year: int | None = None,
        recurring: bool = True,
    ) -> BudgetProgress:
        if amount <= 0:
            raise InvalidAmountError("Jumlah budget harus lebih dari 0.")

        now = now_local()
        m = month if month is not None else now.month
        y = year if year is not None else now.year

        if not (1 <= m <= 12):
            raise FinanceServiceError(f"Bulan '{m}' tidak valid. Harus bernilai 1-12.")
        if y < 2000 or y > 2100:
            raise FinanceServiceError(f"Tahun '{y}' tidak valid.")

        category = await self.resolve_expense_category(owner_jid, category_name)

        budget = FinanceBudget(
            id=str(uuid.uuid4()),
            owner_jid=owner_jid,
            category_id=category.id,
            amount=amount,
            month=m,
            year=y,
            created_at=datetime.now(UTC),
            updated_at=datetime.now(UTC),
            category_name=category.name,
            category_icon=category.icon,
            is_recurring=recurring,
        )
        await self._repo.upsert_budget(budget)
        progress = await self._repo.get_budget_progress(owner_jid, category.id, m, y)
        if not progress:
            progress = BudgetProgress(
                budget=budget,
                spent=Decimal("0"),
                remaining=amount,
                percentage=0.0,
                status="aman",
            )
        logger.info("Budget set", owner=owner_jid, category=category.name, amount=str(amount), month=m, year=y)
        return progress

    async def get_budget_progress(
        self,
        owner_jid: str,
        category_name: str,
        month: int | None = None,
        year: int | None = None,
    ) -> BudgetProgress | None:
        now = now_local()
        m = month if month is not None else now.month
        y = year if year is not None else now.year

        if not (1 <= m <= 12):
            raise FinanceServiceError(f"Bulan '{m}' tidak valid. Harus bernilai 1-12.")
        if y < 2000 or y > 2100:
            raise FinanceServiceError(f"Tahun '{y}' tidak valid.")

        category = await self.resolve_expense_category(owner_jid, category_name)
        await self._carry_over_if_current(owner_jid, m, y)
        return await self._repo.get_budget_progress(owner_jid, category.id, m, y)

    async def list_budgets(
        self,
        owner_jid: str,
        month: int | None = None,
        year: int | None = None,
    ) -> list[BudgetProgress]:
        await self.ensure_defaults(owner_jid)
        now = now_local()
        m = month if month is not None else now.month
        y = year if year is not None else now.year

        if not (1 <= m <= 12):
            raise FinanceServiceError(f"Bulan '{m}' tidak valid. Harus bernilai 1-12.")
        if y < 2000 or y > 2100:
            raise FinanceServiceError(f"Tahun '{y}' tidak valid.")

        await self._carry_over_if_current(owner_jid, m, y)
        return await self._repo.list_budgets_with_progress(owner_jid, m, y)

    async def delete_budget(
        self,
        owner_jid: str,
        category_name: str,
        month: int | None = None,
        year: int | None = None,
    ) -> bool:
        now = now_local()
        m = month if month is not None else now.month
        y = year if year is not None else now.year

        if not (1 <= m <= 12):
            raise FinanceServiceError(f"Bulan '{m}' tidak valid. Harus bernilai 1-12.")
        if y < 2000 or y > 2100:
            raise FinanceServiceError(f"Tahun '{y}' tidak valid.")

        category = await self.resolve_expense_category(owner_jid, category_name)
        await self._carry_over_if_current(owner_jid, m, y)
        success = await self._repo.delete_budget(owner_jid, category.id, m, y)
        if not success:
            raise BudgetNotFoundError(
                f"Budget untuk kategori '{category.name}' pada bulan {m}/{y} tidak ditemukan."
            )
        logger.info("Budget deleted", owner=owner_jid, category=category.name, month=m, year=y)
        return True

    async def _carry_over_if_current(self, owner_jid: str, month: int, year: int) -> None:
        """Salin budget berulang ke bulan berjalan (hanya bulan berjalan, tidak ke masa lalu/depan)."""
        now = now_local()
        if (year, month) == (now.year, now.month):
            await self._repo.carry_over_recurring_budgets(owner_jid, month, year)

    async def get_budget_alert(self, owner_jid: str, tx: FinanceTransaction) -> BudgetAlert | None:
        """Peringatan bila pengeluaran ``tx`` membuat kategori BARU melewati 80% / 100% budget.

        Hanya untuk pengeluaran di bulan berjalan. Tidak pernah melempar error: kegagalan
        pengecekan budget tidak boleh menggagalkan pencatatan transaksi.
        """
        try:
            if tx.transaction_type != TransactionType.EXPENSE or not tx.category_id:
                return None
            now = now_local()
            local = to_local(tx.transaction_date)
            if (local.year, local.month) != (now.year, now.month):
                return None
            await self._repo.carry_over_recurring_budgets(owner_jid, now.month, now.year)
            progress = await self._repo.get_budget_progress(
                owner_jid, tx.category_id, now.month, now.year
            )
            if not progress or progress.budget.amount <= 0:
                return None
            before = float((progress.spent - tx.amount) / progress.budget.amount * 100)
            after = progress.percentage
            for threshold in sorted(BUDGET_ALERT_THRESHOLDS, reverse=True):
                if before < threshold <= after:
                    return BudgetAlert(progress=progress, threshold=threshold)
            return None
        except Exception as exc:  # noqa: BLE001
            logger.warning("Budget alert check failed", owner=owner_jid, error=str(exc))
            return None

    # ── Reset ──────────────────────────────────────────────────────────────────

    async def get_audit_log(
        self, owner_jid: str, limit: int = 15, entity_type: str | None = None
    ) -> list[FinanceAuditEntry]:
        """Riwayat data finance yang dihapus (terbaru dulu)."""
        return await self._repo.get_audit_log(owner_jid, limit=limit, entity_type=entity_type)

    async def get_reset_preview(self, owner_jid: str) -> dict[str, int]:
        """Return hitungan data finance yang akan dihapus tanpa menghapusnya."""
        accounts = await self._repo.get_accounts(owner_jid)
        now = now_local()
        transactions = await self._repo.get_transactions(owner_jid, limit=9999)
        budgets = await self._repo.get_budgets(owner_jid, now.month, now.year)
        categories = await self._repo.get_categories(owner_jid)
        return {
            "accounts": len(accounts),
            "transactions": len(transactions),
            "budgets": len(budgets),
            "categories": len(categories),
        }

    async def reset_all_data(self, owner_jid: str) -> dict[str, int]:
        """Hapus semua data finance milik owner_jid. Return jumlah baris yang dihapus."""
        counts = await self._repo.reset_all_data(owner_jid)
        logger.warning(
            "Finance data reset executed",
            owner=owner_jid,
            deleted=counts,
        )
        return counts



