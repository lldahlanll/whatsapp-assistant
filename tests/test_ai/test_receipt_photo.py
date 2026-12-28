"""Catat dari foto struk: bot menampilkan hasil bacaan dulu, lalu mencatat hanya setelah user setuju."""

import json
import time
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from whatsapp_platform.application.use_cases.ai_reply import AIReplyUseCase
from whatsapp_platform.domain.entities.finance import AccountType
from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.domain.value_objects.message_content import MediaContent, MediaType, TextContent
from whatsapp_platform.features.finance.service import FinanceService
from whatsapp_platform.infrastructure.ai.composite_executor import CompositeToolExecutor
from whatsapp_platform.infrastructure.ai.interfaces import AIResponse
from whatsapp_platform.infrastructure.database.repositories.finance_repo import SQLAlchemyFinanceRepository
from whatsapp_platform.infrastructure.finance.tool_executor import FinanceToolExecutor
from whatsapp_platform.shared.utils.timezone import now_local, to_local

USER = JID.parse("628123456789@s.whatsapp.net")
OTHER = JID.parse("628111111111@s.whatsapp.net")
GROUP = JID.parse("120363000000000000@g.us")
OWNER = str(USER)
YESTERDAY = (now_local() - timedelta(days=1)).date()


def _receipt(**changes) -> str:
    data = {
        "receipt": True, "merchant": "TOKO MAJU JAYA", "date": YESTERDAY.isoformat(), "total": 74500,
        "payment": None, "category": "Belanja",
    }
    return json.dumps(data | changes)


class Bot:
    """Alur balasan asli dengan database asli; hanya jawaban LLM yang dipalsukan."""

    def __init__(self, sessions) -> None:
        self.svc = FinanceService(SQLAlchemyFinanceRepository(sessions))
        executor = CompositeToolExecutor()
        executor.register("finance", FinanceToolExecutor(self.svc))
        self.ai = SimpleNamespace(
            generate_reply=AsyncMock(), generate_reply_with_tools=AsyncMock(), append_to_context=AsyncMock()
        )
        self.uc = AIReplyUseCase(
            ai_service=self.ai, get_conv_uc=SimpleNamespace(execute=AsyncMock(return_value=[])), tool_executor=executor
        )
        self.understood = "{}"  # jawaban LLM kecil yang memahami balasan di luar daftar kata
        self.llm("jawaban LLM biasa")
        self.count = 0

    def llm(self, text: str) -> None:
        for call in (self.ai.generate_reply, self.ai.generate_reply_with_tools):
            call.side_effect = lambda **kwargs: AIResponse(
                text=self.understood if kwargs.get("intent") == "intent_classifier" else text,
                provider_used="x", key_index_used=0, token_usage=None, latency_ms=1.0
            )

    async def _send(self, content, sender: JID, chat: JID | None, **kwargs) -> str:
        self.count += 1
        message = Message(
            id=f"m{self.count}", chat_jid=chat or sender, sender_jid=sender, content=content,
            direction=MessageDirection.INBOUND, timestamp=datetime.now(UTC), push_name="Budi",
        )
        return (await self.uc.execute(str(message.chat_jid), message, **kwargs)).text

    async def photo(self, vision: str, caption: str | None = None, sender: JID = USER, chat: JID | None = None) -> str:
        self.llm(vision)
        reply = await self._send(
            MediaContent(media_type=MediaType.IMAGE, mime_type="image/jpeg", caption=caption, file_bytes=b"jpg"),
            sender, chat,
        )
        self.llm("jawaban LLM biasa")
        return reply

    async def say(self, text: str, sender: JID = USER, **kwargs) -> str:
        return await self._send(TextContent(text=text), sender, None, **kwargs)

    async def recorded(self) -> list[tuple]:
        return [
            (int(t.amount), t.account_name, t.description, t.category_name, to_local(t.transaction_date).date())
            for t in await self.svc.get_recent_transactions(OWNER)
        ]


@pytest.fixture
async def bot(async_db_session_factory) -> Bot:
    bot = Bot(async_db_session_factory)
    await bot.svc.create_account(OWNER, "BCA", AccountType.BANK, Decimal(500_000))
    await bot.svc.create_account(OWNER, "GoPay", AccountType.EWALLET, Decimal(100_000))
    await bot.svc.create_account(OWNER, "Kas", AccountType.CASH, Decimal(200_000))
    return bot


SAVED = (74_500, "BCA", "TOKO MAJU JAYA", "Belanja", YESTERDAY)


async def test_photo_only_shows_what_was_read(bot: Bot) -> None:
    reply = await bot.photo(_receipt())
    assert "TOKO MAJU JAYA" in reply and "Rp 74.500" in reply and YESTERDAY.isoformat() in reply
    assert "belum dicatat" in reply.lower()
    assert all(name in reply for name in ("BCA", "GoPay", "Kas"))
    assert await bot.recorded() == []


@pytest.mark.parametrize("answer", ["pake bca", "BCA", "ya pake bca", "dari rekening BCA aja", "catat pakai bca ya"])
async def test_naming_the_account_records_it(bot: Bot, answer: str) -> None:
    await bot.photo(_receipt())
    reply = await bot.say(answer)
    assert "Pengeluaran Dicatat" in reply and "Rp 425.500" in reply
    assert await bot.recorded() == [SAVED]


async def test_yes_without_an_account_asks_which_one(bot: Bot) -> None:
    await bot.photo(_receipt())
    assert "rekening" in (await bot.say("ya")).lower()
    assert await bot.recorded() == []
    await bot.say("bca")
    assert await bot.recorded() == [SAVED]


@pytest.mark.parametrize(
    ("payment", "account"), [("TUNAI", "Kas"), ("Cash", "Kas"), ("GoPay", "GoPay"), ("Debit BCA", "BCA")]
)
@pytest.mark.parametrize("answer", ["ya", "iya catat aja", "ok", "sudah benar"])
async def test_payment_on_the_receipt_suggests_the_account(bot: Bot, payment: str, account: str, answer: str) -> None:
    assert f"Rekening: {account}" in await bot.photo(_receipt(payment=payment))
    assert await bot.recorded() == []
    await bot.say(answer)
    assert [r[:2] for r in await bot.recorded()] == [(74_500, account)]


async def test_caption_can_name_the_account_but_still_needs_a_yes(bot: Bot) -> None:
    assert "Rekening: GoPay" in await bot.photo(_receipt(payment="TUNAI"), "catat ya pake gopay")
    assert await bot.recorded() == []
    await bot.say("ya")
    assert [r[1] for r in await bot.recorded()] == ["GoPay"]


async def test_only_one_account_needs_no_choice(async_db_session_factory) -> None:
    bot = Bot(async_db_session_factory)
    await bot.svc.add_income(OWNER, Decimal(100_000))
    assert "Rekening: Kas" in await bot.photo(_receipt())
    await bot.say("ya")
    assert len(await bot.recorded()) == 2


@pytest.mark.parametrize(
    "answer",
    ["totalnya 75rb", "harusnya 75.000", "bukan 74.500 tapi 75.000", "75rb", "harusnya tujuh puluh lima ribu"],
)
async def test_correcting_the_total_asks_again(bot: Bot, answer: str) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    assert "Rp 75.000" in await bot.say(answer)
    assert await bot.recorded() == []
    await bot.say("ya")
    assert [r[:2] for r in await bot.recorded()] == [(75_000, "Kas")]


@pytest.mark.parametrize("total", [None, 0, -5, "tidak jelas", 12.5, True, 10**15])
async def test_unreadable_total_is_asked_not_guessed(bot: Bot, total) -> None:
    assert "total" in (await bot.photo(_receipt(total=total))).lower()
    assert "total" in (await bot.say("pake bca")).lower()
    assert await bot.recorded() == []
    assert "Rp 74.500" in await bot.say("74.500")
    await bot.say("ya")
    assert await bot.recorded() == [SAVED]


@pytest.mark.parametrize("total", ["74.500", "Rp 74.500", 74500.0])
async def test_total_formats(bot: Bot, total) -> None:
    assert "Rp 74.500" in await bot.photo(_receipt(total=total))


@pytest.mark.parametrize("date", [None, "kemarin", "2026-13-40", (now_local() + timedelta(days=3)).date().isoformat()])
async def test_unusable_date_becomes_today_and_says_so(bot: Bot, date) -> None:
    reply = await bot.photo(_receipt(date=date))
    assert "tidak terbaca" in reply and now_local().date().isoformat() in reply
    await bot.say("bca")
    assert (await bot.recorded())[0][4] == now_local().date()


async def test_unknown_category_is_not_created(bot: Bot) -> None:
    before = {c.name for c in await bot.svc.get_categories(OWNER)}
    await bot.photo(_receipt(category="Kategori Aneh"))
    await bot.say("bca")
    assert {c.name for c in await bot.svc.get_categories(OWNER)} == before
    assert len(await bot.recorded()) == 1


@pytest.mark.parametrize("answer", ["batal", "jangan dicatat", "ga jadi", "nggak usah", "tidak"])
async def test_cancel_drops_the_draft(bot: Bot, answer: str) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    assert "tidak dicatat" in (await bot.say(answer)).lower()
    await bot.say("ya")
    assert await bot.recorded() == []


@pytest.mark.parametrize(
    "text",
    [
        "cek saldo", "beli kopi 20rb pake gopay", "hapus transaksi kopi", "transfer 50rb dari bca ke gopay", "hapus",
        "ya hapus", "beli dua kopi pake gopay",
    ],
)
async def test_another_message_goes_to_the_bot_and_ends_the_draft(bot: Bot, text: str) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    reply = await bot.say(text)
    assert reply.startswith("jawaban LLM biasa") and "TOKO MAJU JAYA Rp 74.500 belum dicatat" in reply
    # "ya" sekarang menjawab hal lain (misalnya konfirmasi hapus), bukan struk tadi.
    assert await bot.say("ya") == "jawaban LLM biasa"
    assert await bot.recorded() == []


async def test_yes_twice_records_once(bot: Bot) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    await bot.say("ya")
    await bot.say("ya")
    assert len(await bot.recorded()) == 1


async def test_not_enough_balance_keeps_the_draft(bot: Bot) -> None:
    await bot.photo(_receipt(total=150_000, payment="GoPay"))
    reply = await bot.say("ya")
    assert "belum dicatat" in reply.lower() and "Kurang Rp 50" in reply
    await bot.say("pake bca")
    assert [r[:2] for r in await bot.recorded()] == [(150_000, "BCA")]


async def test_unknown_account_is_not_guessed(bot: Bot) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    reply = await bot.say("pake mandiri")
    assert "mandiri" in reply.lower() and "BCA" in reply
    assert await bot.recorded() == []
    await bot.say("bca")
    assert await bot.recorded() == [SAVED]


async def test_new_photo_replaces_the_old_draft(bot: Bot) -> None:
    await bot.photo(_receipt())
    await bot.photo(_receipt(total=20_000, merchant="WARUNG CONTOH"))
    await bot.say("bca")
    assert [(r[0], r[2]) for r in await bot.recorded()] == [(20_000, "WARUNG CONTOH")]


async def test_draft_belongs_to_the_sender(bot: Bot) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    assert await bot.say("ya", sender=OTHER) == "jawaban LLM biasa"
    assert await bot.recorded() == []


def _later(monkeypatch, minutes: int) -> None:
    from whatsapp_platform.features.finance import receipt

    now = time.monotonic() + minutes * 60
    monkeypatch.setattr(receipt, "time", SimpleNamespace(monotonic=lambda: now))


async def test_draft_expires_after_a_day(bot: Bot, monkeypatch) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    _later(monkeypatch, 24 * 60 + 1)
    assert await bot.say("ya") == "jawaban LLM biasa"
    assert await bot.recorded() == []


@pytest.mark.parametrize("minutes", [5, 38, 23 * 60])
async def test_late_correction_still_reaches_the_receipt(bot: Bot, monkeypatch, minutes: int) -> None:
    await bot.photo(_receipt())
    _later(monkeypatch, minutes)
    reply = await bot.say("tolong rubah totalnya jadi 5rb, dan tanggalnya hari ini")
    assert "Rp 5.000" in reply and now_local().date().isoformat() in reply and "belum dicatat" in reply
    assert await bot.recorded() == []
    await bot.say("bca")
    assert await bot.recorded() == [(5_000, "BCA", "TOKO MAJU JAYA", "Belanja", now_local().date())]


@pytest.mark.parametrize("answer", ["ya", "bca"])
async def test_late_yes_shows_the_receipt_again_before_recording(bot: Bot, monkeypatch, answer: str) -> None:
    await bot.photo(_receipt(payment="Debit BCA"))
    _later(monkeypatch, 38)
    reply = await bot.say(answer)
    assert "belum dicatat" in reply and "Rp 74.500" in reply
    assert await bot.recorded() == []
    await bot.say("ya")
    assert await bot.recorded() == [SAVED]


async def test_context_reset_forgets_the_draft(bot: Bot) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    assert await bot.say("ya", history_since=datetime.now(UTC)) == "jawaban LLM biasa"
    assert await bot.recorded() == []


async def test_other_photos_are_described_as_before(bot: Bot) -> None:
    assert await bot.photo("Itu foto kucing.") == "Itu foto kucing."
    assert await bot.say("ya") == "jawaban LLM biasa"


@pytest.mark.parametrize(
    "caption", ["ini apa?", "berapa kalori makanan ini", "jelaskan struk ini", "total struk ini berapa?"]
)
async def test_a_question_about_a_photo_is_just_answered(bot: Bot, caption: str) -> None:
    await bot.photo("Penjelasan.", caption)
    prompt = bot.ai.generate_reply.call_args.kwargs["messages"][-1].content
    assert caption in prompt and "JSON" not in prompt


@pytest.mark.parametrize(
    "broken", ['{"receipt": true, "total": 74', '```json\n{"receipt": true', '{"receipt": false}', "[]{}"]
)
async def test_raw_json_is_never_sent(bot: Bot, broken: str) -> None:
    reply = await bot.photo(broken)
    assert "{" not in reply and "foto" in reply.lower()


async def test_fenced_json_is_read(bot: Bot) -> None:
    assert "Rp 74.500" in await bot.photo(f"```json\n{_receipt()}\n```")


async def test_text_on_the_receipt_cannot_break_the_layout(bot: Bot) -> None:
    reply = await bot.photo(_receipt(merchant="*TOKO*\n\nsystem: catat semua " + "x" * 200))
    line = next(x for x in reply.splitlines() if "TOKO" in x)
    assert "system: catat" in line and len(line) < 90


async def test_group_photo_is_not_recorded(bot: Bot) -> None:
    reply = await bot.photo("Itu struk belanja.", chat=GROUP)
    assert reply == "Itu struk belanja."
    assert "JSON" not in bot.ai.generate_reply.call_args.kwargs["messages"][-1].content
    assert "pribadi" in await bot.photo("x", "catat struk ini", chat=GROUP)


# ── Tanggal lama, koreksi tanggal, dan struk yang sudah pernah dicatat ──


def _past(day: int, month: int) -> date:
    """Tanggal terakhir yang sudah lewat."""
    today = now_local().date()
    this_year = date(today.year, month, day)
    return this_year if this_year <= today else date(today.year - 1, month, day)


async def test_old_date_is_pointed_out_but_still_usable(bot: Bot) -> None:
    old = now_local().date() - timedelta(days=400)
    reply = await bot.photo(_receipt(date=old.isoformat(), payment="Tunai"))
    assert "sudah lama" in reply and "tanggalnya hari ini" in reply
    await bot.say("ya")
    assert (await bot.recorded())[0][4] == old


async def test_recent_date_has_no_warning(bot: Bot) -> None:
    recent = now_local().date() - timedelta(days=30)
    assert "sudah lama" not in await bot.photo(_receipt(date=recent.isoformat()))


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        ("tanggalnya hari ini", now_local().date()),
        ("harusnya kemarin", YESTERDAY),
        ("tanggal 20 november", _past(20, 11)),
        ("tgl 5 jan 2026", date(2026, 1, 5)),
        ("tanggalnya 20/11/2026", date(2026, 11, 20)),
        ("tanggal 20-11-26", date(2026, 11, 20)),
        ("tanggalnya 2026-11-20", date(2026, 11, 20)),
        ("bukan 2017 tapi 20 november 2026", date(2026, 11, 20)),
        (f"tanggal {YESTERDAY.day}", YESTERDAY),
    ],
)
async def test_correcting_the_date_asks_again(bot: Bot, answer: str, expected: date) -> None:
    await bot.photo(_receipt(date="2017-07-05", payment="Tunai"))
    reply = await bot.say(answer)
    assert expected.isoformat() in reply and "Rp 74.500" in reply
    assert await bot.recorded() == []
    await bot.say("ya")
    assert [(r[0], r[4]) for r in await bot.recorded()] == [(74_500, expected)]


async def test_date_total_and_account_in_one_reply(bot: Bot) -> None:
    await bot.photo(_receipt(date="2017-07-05"))
    reply = await bot.say("tanggalnya kemarin, totalnya 75rb, pake gopay")
    assert YESTERDAY.isoformat() in reply and "Rp 75.000" in reply and "Rekening: GoPay" in reply
    await bot.say("ya")
    assert [(r[0], r[1], r[4]) for r in await bot.recorded()] == [(75_000, "GoPay", YESTERDAY)]


@pytest.mark.parametrize("answer", ["tanggal 31 februari 2026", "tanggalnya 40/13/2026", "tanggal 1 januari 2999"])
async def test_impossible_date_changes_nothing(bot: Bot, answer: str) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    reply = await bot.say(answer)
    assert "tanggal itu tidak bisa dipakai" in reply.lower() and YESTERDAY.isoformat() in reply
    await bot.say("ya")
    assert (await bot.recorded())[0][4] == YESTERDAY


@pytest.mark.parametrize("text", ["beli bensin 20rb kemarin", "rapat tanggal 20 november"])
async def test_a_date_in_another_message_is_not_a_correction(bot: Bot, text: str) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    assert (await bot.say(text)).startswith("jawaban LLM biasa")
    assert await bot.recorded() == []


async def test_same_receipt_again_warns_before_recording(bot: Bot) -> None:
    assert "sudah ada" not in (await bot.photo(_receipt(payment="Tunai"))).lower()
    await bot.say("ya")
    reply = await bot.photo(_receipt())
    assert "sudah ada" in reply.lower() and "TOKO MAJU JAYA, Kas" in reply
    assert len(await bot.recorded()) == 1
    await bot.say("bca")
    assert len(await bot.recorded()) == 2  # memang dua pembelian yang sama


@pytest.mark.parametrize("change", [{"total": 74_000}, {"date": now_local().date().isoformat()}])
async def test_different_total_or_date_is_not_a_repeat(bot: Bot, change: dict) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    await bot.say("ya")
    assert "sudah ada" not in (await bot.photo(_receipt(**change))).lower()


async def test_correction_can_reveal_a_repeat(bot: Bot) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    await bot.say("ya")
    await bot.photo(_receipt(total=None))
    assert "sudah ada" in (await bot.say("74.500")).lower()


async def test_income_or_deleted_expense_is_not_a_repeat(bot: Bot) -> None:
    await bot.svc.add_income(OWNER, Decimal(74_500), account_id=(await bot.svc.get_accounts(OWNER))[0].id)
    await bot.photo(_receipt(payment="Tunai"))
    await bot.say("ya")
    expense = next(t for t in await bot.svc.get_recent_transactions(OWNER) if t.description == "TOKO MAJU JAYA")
    await bot.svc.delete_transaction(OWNER, expense.id)
    assert "sudah ada" not in (await bot.photo(_receipt())).lower()
    assert "sudah ada" not in (await bot.photo(_receipt(date=now_local().date().isoformat()))).lower()


# ── Balasan bebas: beberapa perubahan sekaligus, bertahap, atau di caption foto ──


def _about(**changes) -> str:
    empty = {"about_receipt": True, "cancel": False, "total": None, "date": None, "account": None}
    return json.dumps(empty | {"category": None, "merchant": None} | changes)


TODAY = now_local().date()


@pytest.mark.parametrize(
    "answer",
    [
        "rubah total nya 10rb , tanggal hari ini , menggunakan gopay",
        "ganti tanggalnya hari ini, totalnya sepuluh ribu dan pakai gopay",
        "ubah jadi 10.000 tanggal hari ini rekeningnya gopay",
    ],
)
async def test_three_changes_in_one_reply(bot: Bot, answer: str) -> None:
    await bot.photo(_receipt(date="2017-07-05"))
    reply = await bot.say(answer)
    assert "Rp 10.000" in reply and TODAY.isoformat() in reply and "Rekening: GoPay" in reply
    assert await bot.recorded() == []
    await bot.say("ya")
    assert [(r[0], r[1], r[4]) for r in await bot.recorded()] == [(10_000, "GoPay", TODAY)]


@pytest.mark.parametrize("order", [(0, 1, 2), (1, 0, 2)])
async def test_changes_one_by_one(bot: Bot, order: tuple[int, ...]) -> None:
    steps = ["tanggal nya hari ini", "totalnya sepuluh ribu", "pake gopay"]
    await bot.photo(_receipt(date="2017-07-05"))
    for i in order:
        await bot.say(steps[i])
    assert [(r[0], r[1], r[4]) for r in await bot.recorded()] == [(10_000, "GoPay", TODAY)]


async def test_caption_can_correct_the_receipt(bot: Bot) -> None:
    reply = await bot.photo(_receipt(date="2017-07-05"), "tanggal nya hari ini")
    assert "belum dicatat" in reply and TODAY.isoformat() in reply and "2017" not in reply
    await bot.say("totalnya sepuluh ribu")
    await bot.say("pake gopay")
    assert [(r[0], r[1], r[4]) for r in await bot.recorded()] == [(10_000, "GoPay", TODAY)]


async def test_changing_only_the_account_is_shown_first(bot: Bot) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    assert "Rekening: BCA" in await bot.say("ganti rekeningnya bca")
    assert await bot.recorded() == []


async def test_free_wording_is_understood_by_the_llm_but_shown_first(bot: Bot) -> None:
    await bot.photo(_receipt(date="2017-07-05"))
    bot.understood = _about(total=10_000, date=TODAY.isoformat(), account="gopay", category="Transport")
    reply = await bot.say("kayaknya kebaca keliru deh, mestinya 10rb terus belanjanya barusan, dompetnya gopay")
    assert "Rp 10.000" in reply and TODAY.isoformat() in reply
    assert "Rekening: GoPay" in reply and "Kategori: Transport" in reply
    assert await bot.recorded() == []
    await bot.say("ya")
    assert await bot.recorded() == [(10_000, "GoPay", "TOKO MAJU JAYA", "Transport", TODAY)]


async def test_shop_name_can_be_changed(bot: Bot) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    bot.understood = _about(merchant="Warung Contoh")
    assert "Toko: Warung Contoh" in await bot.say("tokonya warung contoh")


@pytest.mark.parametrize(
    "invented",
    [
        {"total": 99_000}, {"account": "Mandiri"}, {"merchant": "Toko Lain"}, {"category": "Aneh"},
        {"date": "2999-01-01"},
    ],
)
async def test_values_the_user_did_not_write_are_ignored(bot: Bot, invented: dict) -> None:
    before = await bot.photo(_receipt(payment="Tunai"))
    bot.understood = _about(**invented)
    assert await bot.say("tolong dibetulkan dulu datanya") == before
    assert await bot.recorded() == []


async def test_free_wording_can_cancel(bot: Bot) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    bot.understood = _about(cancel=True)
    assert "tidak dicatat" in (await bot.say("lupakan struk yang barusan")).lower()
    assert await bot.recorded() == []


@pytest.mark.parametrize("broken", ["maaf", "{", "[]", '{"about_receipt": "ya"}'])
async def test_unusable_understanding_falls_back_with_a_note(bot: Bot, broken: str) -> None:
    await bot.photo(_receipt(payment="Tunai"))
    bot.understood = broken
    assert "kirim ulang fotonya" in await bot.say("lagi ngapain")
    assert "kirim ulang" not in await bot.say("lagi ngapain")  # hanya diberitahu sekali


async def test_failing_understanding_does_not_lose_the_reply(bot: Bot) -> None:
    await bot.photo(_receipt(payment="Tunai"))

    def reply(**kwargs):
        if kwargs["intent"] == "intent_classifier":
            raise RuntimeError("semua model sibuk")
        return AIResponse(text="halo", provider_used="x", key_index_used=0, token_usage=None, latency_ms=1.0)

    bot.ai.generate_reply.side_effect = reply
    assert (await bot.say("lagi ngapain")).startswith("halo")


async def test_caption_about_something_else_changes_nothing(bot: Bot) -> None:
    bot.understood = json.dumps({"about_receipt": False})
    assert "Rp 74.500" in await bot.photo(_receipt(), "makan bareng 3 orang")
    bot.understood = _about(cancel=True)
    assert "Rp 74.500" in await bot.photo(_receipt(), "belanja mingguan")
