"""Bentuk jawaban API. Field boleh ditambah; mengubah atau menghapusnya butuh /v2."""

from datetime import datetime
from decimal import Decimal
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field

from whatsapp_platform.domain.entities.finance import (
    BudgetProgress,
    CategorySummary,
    FinanceAccount,
    FinanceCategory,
    FinanceTransaction,
    MonthlySummary,
)
from whatsapp_platform.finance_api.auth import LoginGrant, SessionGrant
from whatsapp_platform.shared.utils.timezone import to_local


def money(value: Decimal | int) -> str:
    """Uang dikirim sebagai teks supaya tidak menjadi bilangan pecahan biner di aplikasi."""
    return f"{value:.2f}"


def local_time(value: datetime) -> str:
    return to_local(value).isoformat(timespec="seconds")


class AccountBalance(BaseModel):
    id: str
    name: str
    type: str
    classification: str
    balance: str


class Balance(BaseModel):
    total: str
    available: str
    investment: str
    accounts: list[AccountBalance]

    @classmethod
    def build(cls, accounts: list[FinanceAccount]) -> Self:
        return cls(
            total=money(sum(a.balance for a in accounts)),
            available=money(sum(a.balance for a in accounts if a.is_available_balance)),
            investment=money(sum(a.balance for a in accounts if a.is_investment)),
            accounts=[
                AccountBalance(
                    id=a.id,
                    name=a.name,
                    type=a.account_type.value,
                    classification=a.classification,
                    balance=money(a.balance),
                )
                for a in accounts
            ],
        )


class Cashflow(BaseModel):
    income: str
    expense: str
    net: str

    @classmethod
    def build(cls, summary: MonthlySummary) -> Self:
        return cls(
            income=money(summary.total_income), expense=money(summary.total_expense), net=money(summary.net)
        )


class TrendMonth(BaseModel):
    month: str
    income: str
    expense: str
    net: str

    @classmethod
    def build(cls, summary: MonthlySummary) -> Self:
        return cls(month=f"{summary.year}-{summary.month:02d}", **Cashflow.build(summary).model_dump())


class CategoryTotal(BaseModel):
    id: str | None
    name: str
    icon: str | None
    total: str
    count: int

    @classmethod
    def build(cls, category: CategorySummary) -> Self:
        return cls(
            id=category.category_id,
            name=category.category_name,
            icon=category.category_icon,
            total=money(category.total),
            count=category.transaction_count,
        )


class Budget(BaseModel):
    category_id: str
    category: str
    icon: str | None
    amount: str
    spent: str
    remaining: str
    percentage: float
    status: str

    @classmethod
    def build(cls, progress: BudgetProgress) -> Self:
        return cls(
            category_id=progress.budget.category_id,
            category=progress.budget.category_name or "Lainnya",
            icon=progress.budget.category_icon,
            amount=money(progress.budget.amount),
            spent=money(progress.spent),
            remaining=money(progress.remaining),
            percentage=round(progress.percentage, 1),
            status=progress.status,
        )


class Transaction(BaseModel):
    id: str
    type: str
    amount: str
    description: str | None
    date: str
    account: str | None
    transfer_to_account: str | None
    category: str | None
    icon: str | None

    @classmethod
    def build(cls, tx: FinanceTransaction) -> Self:
        return cls(
            id=tx.human_tx_id or tx.id,
            type=tx.transaction_type.value,
            amount=money(tx.amount),
            description=tx.description,
            date=local_time(tx.transaction_date),
            account=tx.account_name,
            transfer_to_account=tx.transfer_to_account_name,
            category=tx.category_name,
            icon=tx.category_icon,
        )


class Summary(BaseModel):
    month: str
    generated_at: str
    balance: Balance
    cashflow: Cashflow
    trend: list[TrendMonth]
    categories: list[CategoryTotal]
    income_categories: list[CategoryTotal]
    budgets: list[Budget]
    recent_transactions: list[Transaction]


class TransactionPage(BaseModel):
    items: list[Transaction]
    next_cursor: str | None


class AccountOption(BaseModel):
    id: str
    name: str
    type: str
    active: bool

    @classmethod
    def build(cls, account: FinanceAccount) -> Self:
        return cls(id=account.id, name=account.name, type=account.account_type.value, active=account.is_active)


class CategoryOption(BaseModel):
    id: str
    name: str
    icon: str | None
    type: str

    @classmethod
    def build(cls, category: FinanceCategory) -> Self:
        return cls(id=category.id, name=category.name, icon=category.icon, type=category.category_type.value)


class Filters(BaseModel):
    accounts: list[AccountOption]
    categories: list[CategoryOption]


class GuideExample(BaseModel):
    label: str
    command: str


class Guide(BaseModel):
    """Panduan singkat di aplikasi. Contohnya bisa diketuk untuk dikirim ke bot lewat WhatsApp."""

    title: str
    examples: list[GuideExample]
    notes: list[str]


class Health(BaseModel):
    status: str


# ── Login aplikasi ────────────────────────────────────────────────────────────


class LoginRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone: Annotated[str, Field(min_length=1, max_length=32)]
    # [0-9], bukan \d: \d juga menerima angka dari aksara lain.
    code: Annotated[str, Field(pattern=r"^[0-9]{6}$")]
    device_name: Annotated[str, Field(max_length=60)] = ""


class PairingRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    phone: Annotated[str, Field(min_length=1, max_length=32)]
    pairing_code: Annotated[str, Field(pattern=r"^[0-9]{6}$")]


class PairingResponse(BaseModel):
    enrollment_token: str
    secret: str
    otpauth_uri: str


class EnrollRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enrollment_token: Annotated[str, Field(min_length=1, max_length=64)]
    code: Annotated[str, Field(pattern=r"^[0-9]{6}$")]
    device_name: Annotated[str, Field(max_length=60)] = ""


class SessionInfo(BaseModel):
    idle_timeout_seconds: int
    expires_at: str

    @classmethod
    def build(cls, grant: SessionGrant) -> Self:
        return cls(
            idle_timeout_seconds=int(grant.idle_timeout.total_seconds()), expires_at=local_time(grant.expires_at)
        )


class SessionResponse(BaseModel):
    access_token: str
    session: SessionInfo

    @classmethod
    def build(cls, grant: SessionGrant) -> Self:
        return cls(access_token=grant.access_token, session=SessionInfo.build(grant))


class LoginResponse(SessionResponse):
    device_token: str

    @classmethod
    def from_login(cls, grant: LoginGrant) -> Self:
        return cls(
            device_token=grant.device_token,
            access_token=grant.session.access_token,
            session=SessionInfo.build(grant.session),
        )
