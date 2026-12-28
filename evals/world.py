"""Dunia uji: alur bot asli (AIReplyUseCase + tool + PostgreSQL), hanya WhatsApp-nya yang diganti daftar pesan."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from evals.case import Case, Row, State
from whatsapp_platform.application.use_cases.ai_reply import AIReplyUseCase, strip_emojis
from whatsapp_platform.domain.entities.finance import AccountType
from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.domain.value_objects.message_content import MediaContent, MediaType, TextContent
from whatsapp_platform.features.ai.memory_store import UserMemoryStore
from whatsapp_platform.features.finance.service import FinanceService
from whatsapp_platform.features.scheduler.service import SchedulerService
from whatsapp_platform.infrastructure.ai.composite_executor import CompositeToolExecutor
from whatsapp_platform.infrastructure.ai.memory_executor import MemoryToolExecutor
from whatsapp_platform.infrastructure.ai.reminder_executor import ReminderToolExecutor
from whatsapp_platform.infrastructure.config.settings import Settings
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository
from whatsapp_platform.infrastructure.database.repositories.schedule_repo import SQLAlchemyScheduleRepository
from whatsapp_platform.infrastructure.finance.tool_executor import FinanceToolExecutor
from whatsapp_platform.shared.utils.timezone import to_local

Sessions = async_sessionmaker[AsyncSession]


class RecordingExecutor(CompositeToolExecutor):
    """Mencatat tool yang dipanggil LLM beserta argumen dan statusnya."""

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[dict[str, Any]] = []

    async def execute(self, tool_name: str, arguments: dict[str, Any], *args: Any, **kwargs: Any) -> str:
        result = await super().execute(tool_name, arguments, *args, **kwargs)
        self.calls.append({"tool": tool_name, "args": arguments, "status": json.loads(result).get("status")})
        return result

    @property
    def succeeded(self) -> set[str]:
        return {c["tool"] for c in self.calls if c["status"] == "success"}


@dataclass
class World:
    """Satu user palsu dengan datanya sendiri; kasus lain memakai user lain, jadi aman berjalan bersamaan."""

    sessions: Sessions
    case: Case
    number: int
    messages: list[Message] = field(default_factory=list)  # terbaru dulu, seperti dari database

    def __post_init__(self) -> None:
        self.user = JID.parse(f"62800{self.number:08d}@s.whatsapp.net")
        self.chat = JID.parse(f"1203630{self.number:011d}@g.us") if self.case.group_chat else self.user
        self.finance = FinanceService(SQLAlchemyFinanceRepository(self.sessions))
        self.memory = UserMemoryStore()
        self.executor = RecordingExecutor()
        self.executor.register("finance", FinanceToolExecutor(self.finance))
        self.executor.register("memory", MemoryToolExecutor(self.memory))
        self.executor.register(
            "reminder", ReminderToolExecutor(SchedulerService(SQLAlchemyScheduleRepository(self.sessions)))
        )

    async def execute(self, _chat: str, limit: int = 50) -> list[Message]:
        """Pengganti GetConversationHistoryUseCase."""
        return self.messages[:limit]

    def use_case(self, ai_service: Any, classifier: Any, settings: Settings) -> AIReplyUseCase:
        return AIReplyUseCase(
            ai_service=ai_service,
            get_conv_uc=self,  # type: ignore[arg-type]
            tool_executor=self.executor,
            settings=settings,
            memory_store=self.memory,
            intent_classifier=classifier,
        )

    async def seed(self) -> None:
        owner, svc = str(self.user), self.finance
        ids = {}
        accounts = [("BCA", AccountType.BANK, 5_000_000)]
        if not self.case.one_account:
            accounts += [("GoPay", AccountType.EWALLET, 500_000), ("Kas", AccountType.CASH, 300_000)]
        for name, kind, balance in accounts:
            ids[name] = (await svc.create_account(owner, name, kind, Decimal(balance))).id
        await svc.get_accounts(owner)  # Kas bawaan sudah ada sebelum percakapan dimulai.
        now = datetime.now(UTC)
        for desc, amount, account, days in (
            ("kopi", 12_000, "BCA", 2),
            ("bensin", 50_000, "Kas", 1),
            ("makan siang", 35_000, "BCA", 1),
            ("kopi susu", 18_000, "GoPay", 0),
        ):
            if account in ids:
                await svc.add_expense(
                    owner, Decimal(amount), desc, None, ids[account], date=now - timedelta(days=days)
                )
        await svc.set_budget(owner, "Makanan & Minuman", Decimal(1_000_000))
        await svc.set_budget(owner, "Hiburan", Decimal(300_000))

    async def state(self) -> State:
        owner = {"o": str(self.user)}
        async with self.sessions() as s:
            txs = (await s.execute(text(
                "SELECT t.id, t.transaction_type, t.amount, a.name, b.name, t.transaction_date, c.name, t.description "
                "FROM finance_transactions t JOIN finance_accounts a ON a.id = t.account_id "
                "LEFT JOIN finance_accounts b ON b.id = t.transfer_to_account_id "
                "LEFT JOIN finance_categories c ON c.id = t.category_id "
                "WHERE t.owner_jid = :o AND NOT t.is_reversed AND t.reversal_of_id IS NULL AND t.deleted_at IS NULL"
            ), owner)).all()
            accounts = (await s.execute(text(
                "SELECT name, balance FROM finance_accounts WHERE owner_jid = :o AND is_active"
            ), owner)).all()
            budgets = (await s.execute(text(
                "SELECT c.name, b.amount FROM finance_budgets b JOIN finance_categories c ON c.id = b.category_id "
                "WHERE b.owner_jid = :o"
            ), owner)).all()
            categories = (await s.execute(text(
                "SELECT name FROM finance_categories WHERE owner_jid = :o"
            ), owner)).scalars().all()
            reminders = (await s.execute(text(
                "SELECT message FROM scheduled_tasks WHERE owner_jid = :o AND is_active"
            ), owner)).scalars().all()
        return State(
            txs={
                i: Row(i, kind, int(amount), acc, to, to_local(day).date(), cat, desc)
                for i, kind, amount, acc, to, day, cat, desc in txs
            },
            accounts={name: int(balance) for name, balance in accounts},
            budgets={name: int(amount) for name, amount in budgets},
            categories=set(categories),
            reminders=list(reminders),
            memories=await self.memory.get_all(str(self.chat), str(self.user)),
        )

    def _message(self, body: str, outbound: bool = False) -> Message:
        return Message(
            id=f"eval-{self.number}-{len(self.messages)}", chat_jid=self.chat, sender_jid=self.user,
            content=TextContent(text=body), timestamp=datetime.now(UTC), push_name="Budi",
            direction=MessageDirection.OUTBOUND if outbound else MessageDirection.INBOUND,
        )

    async def say(self, use_case: AIReplyUseCase, body: str) -> str:
        """Kirim satu pesan user dan simpan balasan bot ke riwayat."""
        trigger = self._message(body)
        if self.case.photo and not self.messages:
            data = (Path(__file__).parent / "photos" / f"{self.case.photo}.jpg").read_bytes()
            trigger.content = MediaContent(
                media_type=MediaType.IMAGE, mime_type="image/jpeg", caption=body or None, file_bytes=data
            )
        self.messages.insert(0, trigger)
        reply = strip_emojis((await use_case.execute(str(self.chat), trigger)).text)
        self.messages.insert(0, self._message(reply, outbound=True))
        return reply
