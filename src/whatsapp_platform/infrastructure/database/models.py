"""SQLAlchemy ORM models."""

from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Boolean, Identity, Index, Integer, Numeric, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column

from whatsapp_platform.infrastructure.database.base import Base
from whatsapp_platform.infrastructure.database.types import SafeString, SafeText, UTCDateTime


class SessionModel(Base):
    __tablename__ = "whatsapp_sessions"

    id: Mapped[str] = mapped_column(SafeString(100), primary_key=True)
    phone_number: Mapped[str | None] = mapped_column(SafeString(50), nullable=True)
    status: Mapped[str] = mapped_column(
        SafeString(50), nullable=False, default="INITIALIZING"
    )
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=lambda: datetime.now(UTC)
    )
    last_connected_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    reconnect_attempts: Mapped[int] = mapped_column(Integer, default=0)


class MessageModel(Base):
    __tablename__ = "whatsapp_messages"

    id: Mapped[str] = mapped_column(SafeString(100), primary_key=True)
    chat_jid: Mapped[str] = mapped_column(SafeString(100), nullable=False, index=True)
    sender_jid: Mapped[str] = mapped_column(SafeString(100), nullable=False)
    text_content: Mapped[str | None] = mapped_column(SafeText, nullable=True)
    media_type: Mapped[str] = mapped_column(SafeString(30), nullable=False, default="TEXT")
    direction: Mapped[str] = mapped_column(SafeString(20), nullable=False)
    status: Mapped[str] = mapped_column(SafeString(20), nullable=False, default="PENDING")
    timestamp: Mapped[datetime] = mapped_column(
        UTCDateTime, default=lambda: datetime.now(UTC), index=True
    )
    push_name: Mapped[str | None] = mapped_column(SafeString(100, truncate=True), nullable=True)
    is_from_me: Mapped[bool] = mapped_column(Boolean, default=False)


class ContactModel(Base):
    __tablename__ = "whatsapp_contacts"

    jid: Mapped[str] = mapped_column(SafeString(100), primary_key=True)
    name: Mapped[str | None] = mapped_column(SafeString(100, truncate=True), nullable=True)
    push_name: Mapped[str | None] = mapped_column(SafeString(100, truncate=True), nullable=True)
    is_business: Mapped[bool] = mapped_column(Boolean, default=False)


class ConversationModel(Base):
    """Represents a WhatsApp conversation (chat thread)."""

    __tablename__ = "whatsapp_conversations"

    jid: Mapped[str] = mapped_column(SafeString(100), primary_key=True)
    display_name: Mapped[str | None] = mapped_column(SafeString(200, truncate=True), nullable=True)
    last_message_at: Mapped[datetime | None] = mapped_column(
        UTCDateTime, nullable=True, index=True
    )
    unread_count: Mapped[int] = mapped_column(Integer, default=0)
    is_group: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=lambda: datetime.now(UTC)
    )


class FinanceAccountModel(Base):
    """Rekening / dompet milik seorang user."""

    __tablename__ = "finance_accounts"

    id: Mapped[str] = mapped_column(SafeString(36), primary_key=True)
    owner_jid: Mapped[str] = mapped_column(SafeString(100), nullable=False, index=True)
    name: Mapped[str] = mapped_column(SafeString(100), nullable=False)
    account_type: Mapped[str] = mapped_column(SafeString(30), nullable=False, default="cash")
    currency: Mapped[str] = mapped_column(SafeString(10), nullable=False, default="IDR")
    balance: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False, default=Decimal("0"))
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=lambda: datetime.now(UTC))


class FinanceCategoryModel(Base):
    """Kategori pemasukan / pengeluaran."""

    __tablename__ = "finance_categories"
    # Satu nama kategori per tipe per user; mencegah duplikat saat seed default berjalan bersamaan.
    __table_args__ = (
        Index("uq_finance_categories_owner_type_name", "owner_jid", "category_type", "name", unique=True),
    )

    id: Mapped[str] = mapped_column(SafeString(36), primary_key=True)
    owner_jid: Mapped[str] = mapped_column(SafeString(100), nullable=False, index=True)
    name: Mapped[str] = mapped_column(SafeString(100), nullable=False)
    category_type: Mapped[str] = mapped_column(SafeString(20), nullable=False)
    icon: Mapped[str | None] = mapped_column(SafeString(10), nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=lambda: datetime.now(UTC))


class FinanceTransactionModel(Base):
    """Transaksi keuangan (pemasukan, pengeluaran, transfer)."""

    __tablename__ = "finance_transactions"
    # Nama index mengikuti migrasi a1b2c3d4e5f6 agar `alembic check` tidak melihat perbedaan.
    __table_args__ = (
        Index("ix_finance_transactions_date", "transaction_date"),
        # Anti-dobel atomik: satu idempotency_key hanya boleh sekali per user.
        Index(
            "uq_finance_transactions_owner_idem",
            "owner_jid",
            "idempotency_key",
            unique=True,
            postgresql_where=text("idempotency_key IS NOT NULL"),
        ),
    )

    id: Mapped[str] = mapped_column(SafeString(36), primary_key=True)
    human_tx_id: Mapped[str | None] = mapped_column(SafeString(30), nullable=True, index=True)
    idempotency_key: Mapped[str | None] = mapped_column(SafeString(100), nullable=True, index=True)
    owner_jid: Mapped[str] = mapped_column(SafeString(100), nullable=False, index=True)
    account_id: Mapped[str] = mapped_column(SafeString(36), nullable=False, index=True)
    transaction_type: Mapped[str] = mapped_column(SafeString(20), nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    category_id: Mapped[str | None] = mapped_column(SafeString(36), nullable=True)
    description: Mapped[str | None] = mapped_column(SafeText, nullable=True)
    transaction_date: Mapped[datetime] = mapped_column(
        UTCDateTime, nullable=False, default=lambda: datetime.now(UTC)
    )
    transfer_to_account_id: Mapped[str | None] = mapped_column(SafeString(36), nullable=True)
    is_reversed: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    reversal_of_id: Mapped[str | None] = mapped_column(SafeString(36), nullable=True)
    # Soft delete: baris tetap ada sebagai jejak audit (is_reversed=True juga di-set agar laporan mengabaikannya).
    deleted_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=lambda: datetime.now(UTC))


class FinanceBudgetModel(Base):
    """Budget pengeluaran per kategori per bulan."""

    __tablename__ = "finance_budgets"
    __table_args__ = (
        UniqueConstraint(
            "owner_jid", "category_id", "month", "year",
            name="uq_finance_budgets_owner_cat_month_year"
        ),
        Index("ix_finance_budgets_period", "year", "month"),
    )

    id: Mapped[str] = mapped_column(SafeString(36), primary_key=True)
    owner_jid: Mapped[str] = mapped_column(SafeString(100), nullable=False, index=True)
    category_id: Mapped[str] = mapped_column(SafeString(36), nullable=False, index=True)
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2), nullable=False)
    month: Mapped[int] = mapped_column(Integer, nullable=False)
    year: Mapped[int] = mapped_column(Integer, nullable=False)
    is_recurring: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(
        UTCDateTime, default=lambda: datetime.now(UTC), onupdate=lambda: datetime.now(UTC)
    )


class FinanceAuditLogModel(Base):
    """Jejak audit penghapusan data finance (snapshot baris sebelum dihapus)."""

    __tablename__ = "finance_audit_log"
    __table_args__ = (Index("ix_finance_audit_log_owner_created", "owner_jid", "created_at"),)

    id: Mapped[str] = mapped_column(SafeString(36), primary_key=True)
    owner_jid: Mapped[str] = mapped_column(SafeString(100), nullable=False)
    # transaction | account | budget | category
    entity_type: Mapped[str] = mapped_column(SafeString(20), nullable=False)
    entity_id: Mapped[str | None] = mapped_column(SafeString(36), nullable=True)
    # delete | reset
    action: Mapped[str] = mapped_column(SafeString(20), nullable=False)
    summary: Mapped[str] = mapped_column(SafeText, nullable=False, default="")
    snapshot: Mapped[str] = mapped_column(SafeText, nullable=False, default="{}")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=lambda: datetime.now(UTC))


class FinanceApiDeviceModel(Base):
    """HP yang terikat ke aplikasi Cashflow. Hanya satu yang aktif (revoked_at kosong)."""

    __tablename__ = "finance_api_devices"

    id: Mapped[str] = mapped_column(SafeString(36), primary_key=True)
    # SHA-256 token perangkat; token aslinya hanya ada di HP.
    token_hash: Mapped[str] = mapped_column(SafeString(64), nullable=False, unique=True)
    name: Mapped[str] = mapped_column(SafeString(60), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    last_used_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class FinanceApiSessionModel(Base):
    """Sesi pemakaian aplikasi setelah biometrik; habis karena diam atau batas waktu."""

    __tablename__ = "finance_api_sessions"
    __table_args__ = (Index("ix_finance_api_sessions_device", "device_id"),)

    id: Mapped[str] = mapped_column(SafeString(36), primary_key=True)
    device_id: Mapped[str] = mapped_column(SafeString(36), nullable=False)
    token_hash: Mapped[str] = mapped_column(SafeString(64), nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    ended_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class FinanceApiLoginStateModel(Base):
    """Satu baris (id=1): penguncian login dan langkah TOTP terakhir yang dipakai."""

    __tablename__ = "finance_api_login_state"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    failed_attempts: Mapped[int] = mapped_column(Integer, nullable=False)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    last_totp_step: Mapped[int | None] = mapped_column(BigInteger, nullable=True)


class FinanceApiAuthenticatorModel(Base):
    """Satu baris (id=1): authenticator yang terpasang untuk aplikasi Cashflow."""

    __tablename__ = "finance_api_authenticator"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=False)
    owner_jid: Mapped[str] = mapped_column(SafeString(64), nullable=False)
    # Rahasia TOTP (base32). Siapa pun yang bisa membaca database ini sudah bisa membaca data keuangannya.
    secret: Mapped[str] = mapped_column(SafeString(64), nullable=False)
    enrolled_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    # Permintaan ganti authenticator lewat `!cashflow ganti`; kode baru boleh diminta 24 jam setelahnya.
    reset_requested_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class FinanceApiPairingModel(Base):
    """Kode pemasangan dari bot (`!cashflow`), lalu rahasia tertunda sampai kode TOTP pertama cocok."""

    __tablename__ = "finance_api_pairings"
    __table_args__ = (Index("ix_finance_api_pairings_jid", "jid"),)

    id: Mapped[str] = mapped_column(SafeString(36), primary_key=True)
    jid: Mapped[str] = mapped_column(SafeString(64), nullable=False)
    # SHA-256 kode 6 angka; kodenya sendiri hanya ada di chat WhatsApp.
    code_hash: Mapped[str] = mapped_column(SafeString(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    enrollment_token_hash: Mapped[str | None] = mapped_column(SafeString(64), nullable=True, unique=True)
    pending_secret: Mapped[str | None] = mapped_column(SafeString(64), nullable=True)
    enrollment_expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)


class ScheduledTaskModel(Base):
    """Pengingat & laporan terjadwal yang dikirim bot secara proaktif."""

    __tablename__ = "scheduled_tasks"
    __table_args__ = (
        Index("ix_scheduled_tasks_due", "is_active", "next_run_at"),
        Index("ix_scheduled_tasks_owner", "owner_jid", "is_active"),
        UniqueConstraint("owner_jid", "short_id", name="uq_scheduled_tasks_owner_short_id"),
    )

    id: Mapped[str] = mapped_column(SafeString(36), primary_key=True)
    owner_jid: Mapped[str] = mapped_column(SafeString(100), nullable=False)
    chat_jid: Mapped[str] = mapped_column(SafeString(100), nullable=False)
    short_id: Mapped[int] = mapped_column(Integer, nullable=False)
    # reminder | finance_report
    kind: Mapped[str] = mapped_column(SafeString(20), nullable=False)
    message: Mapped[str] = mapped_column(SafeText, nullable=False, default="")
    # once | daily | weekdays | weekly | monthly
    recurrence: Mapped[str] = mapped_column(SafeString(20), nullable=False)
    next_run_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    anchor_day: Mapped[int | None] = mapped_column(Integer, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_run_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    run_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    fail_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=lambda: datetime.now(UTC))


class AgentJobModel(Base):
    """Tugas riset web `!agent` yang dikerjakan Hermes."""

    __tablename__ = "agent_jobs"
    __table_args__ = (
        Index("ix_agent_jobs_status", "status", "created_at"),
        UniqueConstraint("owner_jid", "short_id", name="uq_agent_jobs_owner_short_id"),
    )

    id: Mapped[str] = mapped_column(SafeString(36), primary_key=True)
    owner_jid: Mapped[str] = mapped_column(SafeString(100), nullable=False)
    chat_jid: Mapped[str] = mapped_column(SafeString(100), nullable=False)
    short_id: Mapped[int] = mapped_column(Integer, nullable=False)
    question: Mapped[str] = mapped_column(SafeText, nullable=False)
    # queued | running | done | failed | cancelled
    status: Mapped[str] = mapped_column(SafeString(20), nullable=False)
    run_id: Mapped[str | None] = mapped_column(SafeString(100), nullable=True)
    result: Mapped[str | None] = mapped_column(SafeText, nullable=True)
    error: Mapped[str | None] = mapped_column(SafeText, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    delivered_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    send_failures: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class AIChatConfigModel(Base):
    """Pengaturan AI per chat (!ai on/off/model/reset)."""

    __tablename__ = "ai_chat_config"

    chat_id: Mapped[str] = mapped_column(SafeText, primary_key=True)
    ai_enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    model: Mapped[str | None] = mapped_column(SafeText, nullable=True)
    notice_sent: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    context_reset_at: Mapped[datetime | None] = mapped_column(UTCDateTime, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=lambda: datetime.now(UTC))


class AIChatContextModel(Base):
    """Riwayat pesan yang dikirim ke LLM; urutan mengikuti id."""

    __tablename__ = "ai_chat_context"
    __table_args__ = (Index("ix_ai_chat_context_chat_id", "chat_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    chat_id: Mapped[str] = mapped_column(SafeText, nullable=False)
    role: Mapped[str] = mapped_column(SafeText, nullable=False)
    content: Mapped[str] = mapped_column(SafeText, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=lambda: datetime.now(UTC))


class AIUserMemoryModel(Base):
    """Fakta yang diminta pengguna untuk diingat, per (chat, pengguna); urutan mengikuti id."""

    __tablename__ = "ai_user_memory"
    __table_args__ = (Index("ix_ai_user_memory_scope", "chat_id", "user_id"),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    chat_id: Mapped[str] = mapped_column(SafeText, nullable=False)
    user_id: Mapped[str] = mapped_column(SafeText, nullable=False)
    content: Mapped[str] = mapped_column(SafeText, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=lambda: datetime.now(UTC))
