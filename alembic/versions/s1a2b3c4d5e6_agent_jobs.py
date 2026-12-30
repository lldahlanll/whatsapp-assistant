"""agent_jobs — tugas riset web `!agent` yang dikerjakan Hermes.

Revision ID: s1a2b3c4d5e6
Revises: r1a2b3c4d5e6
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa

from alembic import op

revision: str = "s1a2b3c4d5e6"
down_revision: str | Sequence[str] | None = "r1a2b3c4d5e6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "agent_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("owner_jid", sa.String(length=100), nullable=False),
        sa.Column("chat_jid", sa.String(length=100), nullable=False),
        sa.Column("short_id", sa.Integer(), nullable=False),
        sa.Column("question", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("run_id", sa.String(length=100), nullable=True),
        sa.Column("result", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("send_failures", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("owner_jid", "short_id", name="uq_agent_jobs_owner_short_id"),
    )
    op.create_index("ix_agent_jobs_status", "agent_jobs", ["status", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_agent_jobs_status", table_name="agent_jobs")
    op.drop_table("agent_jobs")
