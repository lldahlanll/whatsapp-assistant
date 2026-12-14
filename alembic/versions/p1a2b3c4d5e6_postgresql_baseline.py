"""postgresql_baseline — skema awal PostgreSQL.

Revision ID: p1a2b3c4d5e6
Revises:
Create Date: 2026-12-14

Menggantikan sembilan migrasi SQLite lama (terakhir i1a2b3c4d5e6, ada di riwayat Git). Data lama
dipindahkan dengan ``python -m whatsapp_platform.infrastructure.database.import_sqlite``.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "p1a2b3c4d5e6"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "ai_chat_config",
        sa.Column("chat_id", sa.Text(), nullable=False),
        sa.Column("ai_enabled", sa.Boolean(), nullable=False),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("notice_sent", sa.Boolean(), nullable=False),
        sa.Column("context_reset_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("chat_id"),
    )
    op.create_table(
        "ai_chat_context",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("chat_id", sa.Text(), nullable=False),
        sa.Column("role", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_chat_context_chat_id", "ai_chat_context", ["chat_id"], unique=False)
    op.create_table(
        "ai_user_memory",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("chat_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_ai_user_memory_scope", "ai_user_memory", ["chat_id", "user_id"], unique=False)
    op.create_table(
        "finance_accounts",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_jid", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("account_type", sa.String(length=30), nullable=False),
        sa.Column("currency", sa.String(length=10), nullable=False),
        sa.Column("balance", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_finance_accounts_owner_jid"), "finance_accounts", ["owner_jid"], unique=False)
    op.create_table(
        "finance_audit_log",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_jid", sa.String(length=100), nullable=False),
        sa.Column("entity_type", sa.String(length=20), nullable=False),
        sa.Column("entity_id", sa.String(length=36), nullable=True),
        sa.Column("action", sa.String(length=20), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("snapshot", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_finance_audit_log_owner_created", "finance_audit_log", ["owner_jid", "created_at"], unique=False
    )
    op.create_table(
        "finance_budgets",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_jid", sa.String(length=100), nullable=False),
        sa.Column("category_id", sa.String(length=36), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("month", sa.Integer(), nullable=False),
        sa.Column("year", sa.Integer(), nullable=False),
        sa.Column("is_recurring", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "owner_jid", "category_id", "month", "year", name="uq_finance_budgets_owner_cat_month_year"
        ),
    )
    op.create_index(op.f("ix_finance_budgets_category_id"), "finance_budgets", ["category_id"], unique=False)
    op.create_index(op.f("ix_finance_budgets_owner_jid"), "finance_budgets", ["owner_jid"], unique=False)
    op.create_index("ix_finance_budgets_period", "finance_budgets", ["year", "month"], unique=False)
    op.create_table(
        "finance_categories",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_jid", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("category_type", sa.String(length=20), nullable=False),
        sa.Column("icon", sa.String(length=10), nullable=True),
        sa.Column("is_default", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_finance_categories_owner_jid"), "finance_categories", ["owner_jid"], unique=False)
    op.create_index(
        "uq_finance_categories_owner_type_name",
        "finance_categories",
        ["owner_jid", "category_type", "name"],
        unique=True,
    )
    op.create_table(
        "finance_transactions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("human_tx_id", sa.String(length=30), nullable=True),
        sa.Column("idempotency_key", sa.String(length=100), nullable=True),
        sa.Column("owner_jid", sa.String(length=100), nullable=False),
        sa.Column("account_id", sa.String(length=36), nullable=False),
        sa.Column("transaction_type", sa.String(length=20), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("category_id", sa.String(length=36), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("transaction_date", sa.DateTime(timezone=True), nullable=False),
        sa.Column("transfer_to_account_id", sa.String(length=36), nullable=True),
        sa.Column("is_reversed", sa.Boolean(), nullable=False),
        sa.Column("reversal_of_id", sa.String(length=36), nullable=True),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_finance_transactions_account_id"), "finance_transactions", ["account_id"], unique=False)
    op.create_index("ix_finance_transactions_date", "finance_transactions", ["transaction_date"], unique=False)
    op.create_index(op.f("ix_finance_transactions_human_tx_id"), "finance_transactions", ["human_tx_id"], unique=False)
    op.create_index(
        op.f("ix_finance_transactions_idempotency_key"), "finance_transactions", ["idempotency_key"], unique=False
    )
    op.create_index(op.f("ix_finance_transactions_owner_jid"), "finance_transactions", ["owner_jid"], unique=False)
    op.create_index(
        "uq_finance_transactions_owner_idem",
        "finance_transactions",
        ["owner_jid", "idempotency_key"],
        unique=True,
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.create_table(
        "scheduled_tasks",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_jid", sa.String(length=100), nullable=False),
        sa.Column("chat_jid", sa.String(length=100), nullable=False),
        sa.Column("short_id", sa.Integer(), nullable=False),
        sa.Column("kind", sa.String(length=20), nullable=False),
        sa.Column("message", sa.Text(), nullable=False),
        sa.Column("recurrence", sa.String(length=20), nullable=False),
        sa.Column("next_run_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("anchor_day", sa.Integer(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("last_run_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("run_count", sa.Integer(), nullable=False),
        sa.Column("fail_count", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_jid", "short_id", name="uq_scheduled_tasks_owner_short_id"),
    )
    op.create_index("ix_scheduled_tasks_due", "scheduled_tasks", ["is_active", "next_run_at"], unique=False)
    op.create_index("ix_scheduled_tasks_owner", "scheduled_tasks", ["owner_jid", "is_active"], unique=False)
    op.create_table(
        "whatsapp_contacts",
        sa.Column("jid", sa.String(length=100), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=True),
        sa.Column("push_name", sa.String(length=100), nullable=True),
        sa.Column("is_business", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("jid"),
    )
    op.create_table(
        "whatsapp_conversations",
        sa.Column("jid", sa.String(length=100), nullable=False),
        sa.Column("display_name", sa.String(length=200), nullable=True),
        sa.Column("last_message_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("unread_count", sa.Integer(), nullable=False),
        sa.Column("is_group", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("jid"),
    )
    op.create_index(
        op.f("ix_whatsapp_conversations_last_message_at"), "whatsapp_conversations", ["last_message_at"], unique=False
    )
    op.create_table(
        "whatsapp_messages",
        sa.Column("id", sa.String(length=100), nullable=False),
        sa.Column("chat_jid", sa.String(length=100), nullable=False),
        sa.Column("sender_jid", sa.String(length=100), nullable=False),
        sa.Column("text_content", sa.Text(), nullable=True),
        sa.Column("media_type", sa.String(length=30), nullable=False),
        sa.Column("direction", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
        sa.Column("push_name", sa.String(length=100), nullable=True),
        sa.Column("is_from_me", sa.Boolean(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(op.f("ix_whatsapp_messages_chat_jid"), "whatsapp_messages", ["chat_jid"], unique=False)
    op.create_index(op.f("ix_whatsapp_messages_timestamp"), "whatsapp_messages", ["timestamp"], unique=False)
    op.create_table(
        "whatsapp_sessions",
        sa.Column("id", sa.String(length=100), nullable=False),
        sa.Column("phone_number", sa.String(length=50), nullable=True),
        sa.Column("status", sa.String(length=50), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_connected_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reconnect_attempts", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("whatsapp_sessions")
    op.drop_index(op.f("ix_whatsapp_messages_timestamp"), table_name="whatsapp_messages")
    op.drop_index(op.f("ix_whatsapp_messages_chat_jid"), table_name="whatsapp_messages")
    op.drop_table("whatsapp_messages")
    op.drop_index(op.f("ix_whatsapp_conversations_last_message_at"), table_name="whatsapp_conversations")
    op.drop_table("whatsapp_conversations")
    op.drop_table("whatsapp_contacts")
    op.drop_index("ix_scheduled_tasks_owner", table_name="scheduled_tasks")
    op.drop_index("ix_scheduled_tasks_due", table_name="scheduled_tasks")
    op.drop_table("scheduled_tasks")
    op.drop_index(
        "uq_finance_transactions_owner_idem",
        table_name="finance_transactions",
        postgresql_where=sa.text("idempotency_key IS NOT NULL"),
    )
    op.drop_index(op.f("ix_finance_transactions_owner_jid"), table_name="finance_transactions")
    op.drop_index(op.f("ix_finance_transactions_idempotency_key"), table_name="finance_transactions")
    op.drop_index(op.f("ix_finance_transactions_human_tx_id"), table_name="finance_transactions")
    op.drop_index("ix_finance_transactions_date", table_name="finance_transactions")
    op.drop_index(op.f("ix_finance_transactions_account_id"), table_name="finance_transactions")
    op.drop_table("finance_transactions")
    op.drop_index("uq_finance_categories_owner_type_name", table_name="finance_categories")
    op.drop_index(op.f("ix_finance_categories_owner_jid"), table_name="finance_categories")
    op.drop_table("finance_categories")
    op.drop_index("ix_finance_budgets_period", table_name="finance_budgets")
    op.drop_index(op.f("ix_finance_budgets_owner_jid"), table_name="finance_budgets")
    op.drop_index(op.f("ix_finance_budgets_category_id"), table_name="finance_budgets")
    op.drop_table("finance_budgets")
    op.drop_index("ix_finance_audit_log_owner_created", table_name="finance_audit_log")
    op.drop_table("finance_audit_log")
    op.drop_index(op.f("ix_finance_accounts_owner_jid"), table_name="finance_accounts")
    op.drop_table("finance_accounts")
    op.drop_index("ix_ai_user_memory_scope", table_name="ai_user_memory")
    op.drop_table("ai_user_memory")
    op.drop_index("ix_ai_chat_context_chat_id", table_name="ai_chat_context")
    op.drop_table("ai_chat_context")
    op.drop_table("ai_chat_config")
