"""Persistensi AI di PostgreSQL: konfigurasi per chat, konteks LLM, dan memori pengguna."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from whatsapp_platform.features.ai.config_store import AIChatConfig
from whatsapp_platform.infrastructure.ai.interfaces import ProviderMessage
from whatsapp_platform.infrastructure.database.models import (
    AIChatConfigModel,
    AIChatContextModel,
    AIUserMemoryModel,
)


class AIStore:
    """Async storage for per-chat AI configurations, LLM context and user memory.

    Setiap method berjalan dalam satu transaksi database.
    """

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    # ------------------------------------------------------------------
    # Config Store operations
    # ------------------------------------------------------------------

    async def load_all_configs(self) -> dict[str, AIChatConfig]:
        """Load all chat configurations into memory."""
        async with self._session_factory() as session:
            rows = (await session.execute(select(AIChatConfigModel))).scalars()
            return {
                row.chat_id: AIChatConfig(
                    enabled=row.ai_enabled,
                    model=row.model,
                    notice_sent=row.notice_sent,
                    context_reset_at=row.context_reset_at,
                )
                for row in rows
            }

    async def save_config(self, chat_id: str, config: AIChatConfig) -> None:
        """Upsert a single chat's AI configuration."""
        values = {
            "ai_enabled": config.enabled,
            "model": config.model,
            "notice_sent": config.notice_sent,
            "context_reset_at": config.context_reset_at,
            "updated_at": datetime.now(UTC),
        }
        stmt = (
            insert(AIChatConfigModel)
            .values(chat_id=chat_id, **values)
            .on_conflict_do_update(index_elements=[AIChatConfigModel.chat_id], set_=values)
        )
        async with self._session_factory.begin() as session:
            await session.execute(stmt)

    # ------------------------------------------------------------------
    # Context Cache operations
    # ------------------------------------------------------------------

    async def load_all_context(self) -> dict[str, list[ProviderMessage]]:
        """Load all LLM context history into memory grouped by chat_id."""
        result: dict[str, list[ProviderMessage]] = {}
        async with self._session_factory() as session:
            rows = await session.execute(select(AIChatContextModel).order_by(AIChatContextModel.id))
            for row in rows.scalars():
                # role hanya pernah ditulis dari ProviderMessage, jadi nilainya selalu sah.
                message = ProviderMessage(role=row.role, content=row.content)  # type: ignore[arg-type]
                result.setdefault(row.chat_id, []).append(message)
        return result

    async def append_context_message(self, chat_id: str, message: ProviderMessage) -> None:
        """Persist a single context message."""
        async with self._session_factory.begin() as session:
            session.add(AIChatContextModel(chat_id=chat_id, role=message.role, content=message.content))

    async def delete_context_for_chat(self, chat_id: str) -> None:
        """Delete all context history rows for a specific chat_id (!ai reset)."""
        async with self._session_factory.begin() as session:
            await session.execute(delete(AIChatContextModel).where(AIChatContextModel.chat_id == chat_id))

    async def trim_context_for_chat(self, chat_id: str, max_messages: int) -> None:
        """Keep only the N most recent messages of one chat."""
        newest = (
            select(AIChatContextModel.id)
            .where(AIChatContextModel.chat_id == chat_id)
            .order_by(AIChatContextModel.id.desc())
            .limit(max_messages)
        )
        async with self._session_factory.begin() as session:
            await session.execute(
                delete(AIChatContextModel).where(
                    AIChatContextModel.chat_id == chat_id, AIChatContextModel.id.not_in(newest)
                )
            )

    # ------------------------------------------------------------------
    # User Memory operations
    # ------------------------------------------------------------------

    async def load_all_memories(self) -> dict[tuple[str, str], list[str]]:
        """Load all user memory entries grouped by (chat_id, user_id), oldest first."""
        result: dict[tuple[str, str], list[str]] = {}
        async with self._session_factory() as session:
            rows = await session.execute(select(AIUserMemoryModel).order_by(AIUserMemoryModel.id))
            for row in rows.scalars():
                result.setdefault((row.chat_id, row.user_id), []).append(row.content)
        return result

    async def replace_memories(self, chat_id: str, user_id: str, entries: list[str]) -> None:
        """Replace all memory entries for one (chat_id, user_id) scope atomically."""
        async with self._session_factory.begin() as session:
            await session.execute(
                delete(AIUserMemoryModel).where(
                    AIUserMemoryModel.chat_id == chat_id, AIUserMemoryModel.user_id == user_id
                )
            )
            # Satu per satu agar id mengikuti urutan entri.
            for entry in entries:
                await session.execute(
                    insert(AIUserMemoryModel).values(chat_id=chat_id, user_id=user_id, content=entry)
                )
