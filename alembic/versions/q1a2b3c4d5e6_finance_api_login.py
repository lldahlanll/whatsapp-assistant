"""finance_api_login — perangkat, sesi, dan status login aplikasi Cashflow.

Revision ID: q1a2b3c4d5e6
Revises: p1a2b3c4d5e6
Create Date: 2026-12-17

Login nomor + authenticator menggantikan token tunggal (lihat
docs/superpowers/specs/2026-12-17-finance-api-login-design.md). Hak akses finance_reader
untuk tabel ini diberikan oleh scripts/setup_finance_reader.sh.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "q1a2b3c4d5e6"
down_revision: str | Sequence[str] | None = "p1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "finance_api_devices",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=60), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_table(
        "finance_api_sessions",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("device_id", sa.String(length=36), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("token_hash"),
    )
    op.create_index("ix_finance_api_sessions_device", "finance_api_sessions", ["device_id"], unique=False)
    op.create_table(
        "finance_api_login_state",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("failed_attempts", sa.Integer(), nullable=False),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_totp_step", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )


def downgrade() -> None:
    op.drop_table("finance_api_login_state")
    op.drop_index("ix_finance_api_sessions_device", table_name="finance_api_sessions")
    op.drop_table("finance_api_sessions")
    op.drop_table("finance_api_devices")
