"""finance_api_authenticator — authenticator aplikasi Cashflow dan kode pemasangan dari bot.

Revision ID: r1a2b3c4d5e6
Revises: q1a2b3c4d5e6
Create Date: 2026-12-17

Authenticator dipasang dari aplikasi setelah dibuktikan dengan kode dari bot (`!cashflow`), menggantikan
FINANCE_API_TOTP_SECRET (lihat docs/superpowers/specs/2026-12-17-finance-api-authenticator-setup-design.md).
Hak akses finance_reader diberikan oleh scripts/setup_finance_reader.sh.
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "r1a2b3c4d5e6"
down_revision: str | Sequence[str] | None = "q1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "finance_api_authenticator",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("owner_jid", sa.String(length=64), nullable=False),
        sa.Column("secret", sa.String(length=64), nullable=False),
        sa.Column("enrolled_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("reset_requested_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_table(
        "finance_api_pairings",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("jid", sa.String(length=64), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cancelled_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("enrollment_token_hash", sa.String(length=64), nullable=True),
        sa.Column("pending_secret", sa.String(length=64), nullable=True),
        sa.Column("enrollment_expires_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("enrollment_token_hash"),
    )
    op.create_index("ix_finance_api_pairings_jid", "finance_api_pairings", ["jid"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_finance_api_pairings_jid", table_name="finance_api_pairings")
    op.drop_table("finance_api_pairings")
    op.drop_table("finance_api_authenticator")
