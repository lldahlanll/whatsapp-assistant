"""LLM kadang bertanya "yakin mau hapus?" sendiri; itu harus menjadi konfirmasi resmi, jadi cukup satu "ya"."""

import json
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from whatsapp_platform.application.use_cases.ai_reply import AIReplyUseCase
from whatsapp_platform.domain.entities.finance import AccountType
from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.domain.value_objects.message_content import TextContent
from whatsapp_platform.features.finance.service import FinanceService
from whatsapp_platform.infrastructure.ai.composite_executor import CompositeToolExecutor
from whatsapp_platform.infrastructure.ai.interfaces import AIResponse
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository
from whatsapp_platform.infrastructure.finance.tool_executor import FinanceToolExecutor

USER = JID.parse("628123456789@s.whatsapp.net")
LOOKUP = "finance_get_transaction_detail"
DELETE = "finance_delete_transaction"
OFFICIAL = "*Konfirmasi Hapus Transaksi*"


class Bot:
    """Alur balasan, tool, dan database asli; hanya pilihan LLM (tool yang dipanggil dan teksnya) yang dipalsukan."""

    def __init__(self, sessions) -> None:
        self.svc = FinanceService(SQLAlchemyFinanceRepository(sessions))
        self.executor = CompositeToolExecutor()
        self.executor.register("finance", FinanceToolExecutor(self.svc))
        self.ai = SimpleNamespace(
            generate_reply=AsyncMock(), generate_reply_with_tools=AsyncMock(), append_to_context=AsyncMock()
        )
        self.uc = AIReplyUseCase(
            ai_service=self.ai,
            get_conv_uc=SimpleNamespace(execute=AsyncMock(return_value=[])),
            tool_executor=self.executor,
        )

    async def say(self, text: str, llm_text: str, *calls: tuple[str, dict]) -> str:
        async def llm(**kw) -> AIResponse:
            for name, arguments in calls:
                await kw["tool_executor"].execute(
                    tool_name=name, arguments=arguments, user_jid=kw["user_jid"], chat_jid=kw["wa_chat_jid"],
                    message_id=kw["message_id"], user_text=kw["user_text"],
                )
            return AIResponse(text=llm_text, provider_used="x", key_index_used=0, token_usage=None, latency_ms=1.0)

        self.ai.generate_reply_with_tools.side_effect = llm
        message = Message(
            id="m1", chat_jid=USER, sender_jid=USER, content=TextContent(text=text),
            direction=MessageDirection.INBOUND, timestamp=datetime.now(UTC), push_name="Budi",
        )
        return (await self.uc.execute(str(USER), message)).text

    async def confirm(self, amount: int, user_text: str = "ya") -> str:
        """Balasan berikutnya: LLM memanggil tool hapus dengan confirm=True."""
        tx_id = next(t.human_tx_id for t in await self.svc.get_recent_transactions(str(USER)) if t.amount == amount)
        result = await self.executor.execute(
            tool_name=DELETE, arguments={"transaction_id": tx_id, "confirm": True}, user_jid=USER, chat_jid=USER,
            message_id="m2", user_text=user_text,
        )
        return json.loads(result)["status"]

    async def amounts(self) -> list[int]:
        return sorted(int(t.amount) for t in await self.svc.get_recent_transactions(str(USER)))


@pytest.fixture
async def bot(async_db_session_factory) -> Bot:
    bot = Bot(async_db_session_factory)
    account = await bot.svc.create_account(str(USER), "Kas", AccountType.CASH, Decimal(500_000))
    for amount, description in ((50_000, "bensin"), (18_000, "kopi susu"), (12_000, "kopi")):
        await bot.executor.execute(
            tool_name="finance_add_expense",
            arguments={"amount": amount, "account_name": account.name, "description": description},
            user_jid=USER, chat_jid=USER, message_id=f"seed-{amount}",
        )
    return bot


@pytest.mark.parametrize(
    "question",
    [
        "Apakah Anda yakin ingin menghapus transaksi *bensin*?",
        "Apakah kamu yakin ingin menghapus transaksi *bensin* tanggal 27 Des 2026? Balas “ya” untuk menghapus.",
        "Transaksi bensin Rp 50.000 akan dihapus. Balas ya untuk konfirmasi.",
    ],
)
async def test_one_yes_is_enough_when_the_llm_asks_itself(bot: Bot, question: str) -> None:
    reply = await bot.say("hapus transaksi bensin", question, (LOOKUP, {"keyword": "bensin"}))
    assert reply.count("Yakin") == 1 and OFFICIAL in reply and "Rp 50.000" in reply
    assert await bot.amounts() == [12_000, 18_000, 50_000]
    assert await bot.confirm(50_000) == "success"
    assert await bot.amounts() == [12_000, 18_000]


@pytest.mark.parametrize("amount", ["*12 rb*", "Rp 12.000", "Rp12.000", "12000"])
async def test_the_amount_in_the_question_picks_one_of_several(bot: Bot, amount: str) -> None:
    question = f"Apakah kamu yakin ingin menghapus transaksi {amount} pada *26 Des 2026* (kopi, Kas)?"
    reply = await bot.say("hapus transaksi kopi 12rb", question, (LOOKUP, {"keyword": "kopi"}))
    assert OFFICIAL in reply and "Rp 12.000" in reply
    assert await bot.confirm(12_000) == "success"


@pytest.mark.parametrize(
    "reply",
    [
        "Transaksi kopi ada dua: Rp 18.000 dan Rp 12.000. Yakin mau hapus yang mana?",
        "Yakin ingin menghapus transaksi kopi?",
    ],
)
async def test_unclear_choice_is_left_to_the_user(bot: Bot, reply: str) -> None:
    assert await bot.say("hapus transaksi kopi", reply, (LOOKUP, {"keyword": "kopi"})) == reply
    assert await bot.confirm(12_000) == "need_confirmation"


@pytest.mark.parametrize(
    "reply",
    [
        "Transaksi bensin Rp 50.000 dari Kas. Mau diapakan?",
        "Yakin ingin menghapus rekening Kas?",
        "Yakin ingin menghapus semua transaksi?",
    ],
)
async def test_other_replies_are_unchanged(bot: Bot, reply: str) -> None:
    assert await bot.say("hapus transaksi bensin", reply, (LOOKUP, {"keyword": "bensin"})) == reply
    assert await bot.confirm(50_000) == "need_confirmation"


async def test_the_official_question_is_not_asked_twice(bot: Bot) -> None:
    tx_id = next(t.human_tx_id for t in await bot.svc.get_recent_transactions(str(USER)) if t.amount == 50_000)
    official = f"{OFFICIAL}\n\nID: `{tx_id}`\n\nYakin ingin menghapusnya?"
    calls = ((LOOKUP, {"keyword": "bensin"}), (DELETE, {"transaction_id": tx_id}))
    assert await bot.say("hapus transaksi bensin", official, *calls) == official
    assert await bot.confirm(50_000) == "success"


async def test_a_no_still_deletes_nothing(bot: Bot) -> None:
    await bot.say("hapus transaksi bensin", "Yakin ingin menghapus bensin?", (LOOKUP, {"keyword": "bensin"}))
    assert await bot.confirm(50_000, "gak jadi") == "need_confirmation"
    assert await bot.amounts() == [12_000, 18_000, 50_000]
