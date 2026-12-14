"""Perilaku dasar koneksi dan tipe kolom PostgreSQL."""

import uuid
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, text, update

from tests.pg import run_sql
from whatsapp_platform.domain.entities.contact import Contact
from whatsapp_platform.domain.entities.message import Message, MessageDirection
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.domain.value_objects.message_content import TextContent
from whatsapp_platform.domain.value_objects.message_status import MessageStatus
from whatsapp_platform.infrastructure.database.base import DatabaseConfigError, create_engine_and_session_factory
from whatsapp_platform.infrastructure.database.models import FinanceAccountModel
from whatsapp_platform.infrastructure.database.repositories.contact_repo import SQLAlchemyContactRepository
from whatsapp_platform.infrastructure.database.repositories.message_repo import SQLAlchemyMessageRepository

CHAT = JID.parse("628111111@s.whatsapp.net")


def _account(**values) -> FinanceAccountModel:
    return FinanceAccountModel(id=str(uuid.uuid4()), owner_jid="o", name="BCA", **values)


@pytest.mark.parametrize("url", ["", "sqlite+aiosqlite:///./storage/session.db", "bukan url"])
def test_non_postgres_url_is_rejected_with_hint(url: str) -> None:
    with pytest.raises(DatabaseConfigError, match=r"DATABASE_URL.*postgresql\+asyncpg://"):
        create_engine_and_session_factory(url)


def test_rejected_url_does_not_leak_password() -> None:
    with pytest.raises(DatabaseConfigError) as exc:
        create_engine_and_session_factory("mysql://bot:rahasia@db/x")
    assert "rahasia" not in str(exc.value)


async def test_timestamps_survive_non_utc_server(pg_url: str) -> None:
    database = pg_url.rsplit("/", 1)[1]
    await run_sql(pg_url, f"ALTER DATABASE \"{database}\" SET timezone = 'Asia/Jakarta'", autocommit=True)
    engine, factory = create_engine_and_session_factory(pg_url)
    moment = datetime(2026, 12, 1, 17, 30, tzinfo=UTC)
    async with factory() as session:
        assert (await session.execute(text("SHOW timezone"))).scalar() == "Asia/Jakarta"
        session.add_all([_account(created_at=moment), _account(created_at=moment.replace(tzinfo=None))])
        await session.commit()
    async with factory() as session:
        stored = (await session.execute(select(FinanceAccountModel.created_at))).scalars().all()
    await engine.dispose()
    assert stored == [moment, moment]
    assert all(value.tzinfo is UTC for value in stored)


async def test_query_works_after_connections_are_killed(pg_url: str) -> None:
    engine, factory = create_engine_and_session_factory(pg_url)
    async with factory() as session:
        await session.execute(text("SELECT 1"))
    await run_sql(
        pg_url,
        "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity "
        "WHERE datname = current_database() AND pid <> pg_backend_pid()",
    )
    async with factory() as session:
        assert (await session.execute(text("SELECT 1"))).scalar() == 1
    await engine.dispose()


async def test_message_with_nul_and_long_push_name_is_saved(async_db_session_factory) -> None:
    repo = SQLAlchemyMessageRepository(async_db_session_factory)
    message = Message(
        id="m1",
        chat_jid=CHAT,
        sender_jid=CHAT,
        content=TextContent(text="ha\x00lo"),
        direction=MessageDirection.INBOUND,
        status=MessageStatus.DELIVERED,
        timestamp=datetime(2026, 12, 1, tzinfo=UTC),
        push_name="x" * 150,
    )
    await repo.save(message)
    saved = await repo.get_by_id("m1")
    assert saved is not None
    assert saved.content == TextContent(text="halo")
    assert saved.push_name == "x" * 100


async def test_long_contact_names_are_truncated(async_db_session_factory) -> None:
    repo = SQLAlchemyContactRepository(async_db_session_factory)
    await repo.save(Contact(jid=CHAT, name="n" * 150, push_name="p" * 150))
    saved = await repo.get_by_jid(CHAT)
    assert saved is not None
    assert (saved.name, saved.push_name) == ("n" * 100, "p" * 100)


async def test_money_is_exact(async_db_session_factory) -> None:
    async with async_db_session_factory() as session:
        session.add(_account(balance=Decimal("0")))
        for _ in range(8):
            await session.execute(
                update(FinanceAccountModel).values(balance=FinanceAccountModel.balance + Decimal("0.10"))
            )
        await session.commit()
        balance = (await session.execute(select(FinanceAccountModel.balance))).scalar()
    assert balance == Decimal("0.80")
