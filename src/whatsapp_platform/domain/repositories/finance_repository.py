"""IFinanceRepository — abstract interface for finance data access."""

from __future__ import annotations

from abc import ABC, abstractmethod
from datetime import datetime
from decimal import Decimal

from whatsapp_platform.domain.entities.finance import (
    BudgetProgress,
    CategorySummary,
    FinanceAccount,
    FinanceAuditEntry,
    FinanceBudget,
    FinanceCategory,
    FinanceTransaction,
    MonthlySummary,
    TransactionType,
)


class IFinanceRepository(ABC):

    # ── Accounts ──────────────────────────────────────────────────────────────

    @abstractmethod
    async def create_account(self, account: FinanceAccount) -> FinanceAccount: ...

    @abstractmethod
    async def ensure_cash_account(self, account: FinanceAccount, cash_names: frozenset[str]) -> None:
        """Simpan ``account`` hanya bila owner belum pernah punya rekening tunai (termasuk yang sudah dihapus)."""
        ...

    @abstractmethod
    async def get_accounts(self, owner_jid: str, include_inactive: bool = False) -> list[FinanceAccount]: ...

    @abstractmethod
    async def get_account_by_id(self, account_id: str, owner_jid: str) -> FinanceAccount | None: ...

    @abstractmethod
    async def update_account_balance(self, account_id: str, new_balance: Decimal) -> None: ...

    @abstractmethod
    async def delete_account(self, account_id: str, owner_jid: str) -> bool: ...

    # ── Categories ────────────────────────────────────────────────────────────

    @abstractmethod
    async def create_category(self, category: FinanceCategory) -> FinanceCategory: ...

    @abstractmethod
    async def get_categories(self, owner_jid: str) -> list[FinanceCategory]: ...

    @abstractmethod
    async def find_category_by_name(
        self, owner_jid: str, name: str
    ) -> FinanceCategory | None: ...

    @abstractmethod
    async def count_category_usage(self, owner_jid: str, category_id: str) -> dict[str, int]:
        """Jumlah transaksi & budget yang memakai kategori: {'transactions': n, 'budgets': n}."""
        ...

    @abstractmethod
    async def delete_category(self, owner_jid: str, category_id: str) -> bool: ...

    # ── Transactions ──────────────────────────────────────────────────────────

    @abstractmethod
    async def add_transaction(self, transaction: FinanceTransaction) -> FinanceTransaction: ...

    @abstractmethod
    async def save_transaction_atomic(
        self, transaction: FinanceTransaction, balance_deltas: dict[str, Decimal]
    ) -> FinanceTransaction:
        """Simpan transaksi dan tambahkan delta ke saldo tiap rekening dalam satu transaksi DB.

        Raises FinanceBalanceConflictError bila rekening tidak ada atau saldo akan minus.
        """

    @abstractmethod
    async def reverse_transaction_atomic(
        self, original_tx_id: str, owner_jid: str, reversal_tx: FinanceTransaction, balance_deltas: dict[str, Decimal]
    ) -> FinanceTransaction:
        """Tandai transaksi asli reversed, simpan reversal, dan terapkan delta saldo secara atomik.

        Raises FinanceTransactionConflictError bila transaksi asli sudah di-reverse,
        FinanceBalanceConflictError bila saldo akan minus.
        """

    @abstractmethod
    async def update_transaction_atomic(
        self, transaction: FinanceTransaction, balance_deltas: dict[str, Decimal], original: FinanceTransaction
    ) -> FinanceTransaction:
        """Perbarui transaksi dan terapkan delta saldo secara atomik (lihat save_transaction_atomic).

        ``original`` adalah transaksi yang dipakai menghitung ``balance_deltas``. Jika nominal atau
        rekeningnya sudah berubah, FinanceTransactionChangedError dilempar dan tidak ada yang disimpan.
        """

    @abstractmethod
    async def get_transaction_by_id(self, tx_id: str, owner_jid: str) -> FinanceTransaction | None: ...

    @abstractmethod
    async def get_transaction_by_idempotency_key(
        self, owner_jid: str, idempotency_key: str
    ) -> FinanceTransaction | None: ...

    @abstractmethod
    async def get_transactions(
        self,
        owner_jid: str,
        limit: int = 10,
        account_id: str | None = None,
        category_id: str | None = None,
        transaction_type: str | None = None,
        date_from: datetime | None = None,
        date_to: datetime | None = None,
        keyword: str | None = None,
    ) -> list[FinanceTransaction]: ...

    @abstractmethod
    async def search_transactions(
        self,
        owner_jid: str,
        keyword: str | None = None,
        date: datetime | None = None,
        transaction_type: str | None = None,
        limit: int = 5,
    ) -> list[FinanceTransaction]:
        """Cari transaksi berdasarkan keyword deskripsi dan/atau tanggal.
        Digunakan sebelum update/delete untuk resolve transaction_id."""
        ...

    @abstractmethod
    async def delete_transaction(
        self,
        tx_id: str,
        owner_jid: str,
    ) -> bool:
        """Hard delete transaksi dan kembalikan saldo ke kondisi sebelumnya.
        Mengembalikan True jika berhasil dihapus."""
        ...

    @abstractmethod
    async def get_transactions_by_period(
        self,
        owner_jid: str,
        start: datetime,
        end: datetime,
        account_id: str | None = None,
    ) -> list[FinanceTransaction]: ...

    @abstractmethod
    async def get_monthly_summary(
        self, owner_jid: str, year: int, month: int
    ) -> MonthlySummary: ...

    @abstractmethod
    async def get_category_summary(
        self,
        owner_jid: str,
        start: datetime,
        end: datetime,
        transaction_type: TransactionType = TransactionType.EXPENSE,
    ) -> list[CategorySummary]: ...

    # ── Budgets ───────────────────────────────────────────────────────────────

    @abstractmethod
    async def upsert_budget(self, budget: FinanceBudget) -> FinanceBudget: ...

    @abstractmethod
    async def get_budget(
        self, owner_jid: str, category_id: str, month: int, year: int
    ) -> FinanceBudget | None: ...

    @abstractmethod
    async def get_budgets(
        self, owner_jid: str, month: int, year: int
    ) -> list[FinanceBudget]: ...

    @abstractmethod
    async def delete_budget(
        self, owner_jid: str, category_id: str, month: int, year: int
    ) -> bool: ...

    @abstractmethod
    async def carry_over_recurring_budgets(
        self, owner_jid: str, month: int, year: int
    ) -> int:
        """Salin budget berulang dari bulan sebelumnya ke (month, year) bila belum ada.

        Return jumlah budget yang dibuat.
        """
        ...

    @abstractmethod
    async def get_budget_progress(
        self, owner_jid: str, category_id: str, month: int, year: int
    ) -> BudgetProgress | None: ...

    @abstractmethod
    async def list_budgets_with_progress(
        self, owner_jid: str, month: int, year: int, include_recurring: bool = False
    ) -> list[BudgetProgress]:
        """``include_recurring``: ikut tampilkan budget berulang yang belum disalin, tanpa menyimpannya."""
        ...

    # ── Reset ─────────────────────────────────────────────────────────────────

    @abstractmethod
    async def reset_all_data(self, owner_jid: str) -> dict[str, int]:
        """Hapus semua data finance milik owner_jid.

        Returns:
            dict berisi jumlah baris yang dihapus per tabel,
            contoh: {'transactions': 5, 'budgets': 2, 'accounts': 3, 'categories': 18}
        """
        ...


    @abstractmethod
    async def get_audit_log(
        self, owner_jid: str, limit: int = 20, entity_type: str | None = None
    ) -> list[FinanceAuditEntry]:
        """Riwayat data finance yang dihapus (terbaru dulu)."""
        ...
