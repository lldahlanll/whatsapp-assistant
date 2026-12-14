"""Tests for AI persistence and context cache trimming (Prioritas 1 & Prioritas 4)."""

from datetime import UTC, datetime

import pytest
from sqlalchemy.exc import IntegrityError

from whatsapp_platform.features.ai.config_store import AIChatConfig, AIChatConfigStore
from whatsapp_platform.infrastructure.ai.ai_service import AIService
from whatsapp_platform.infrastructure.ai.ai_store import AIStore
from whatsapp_platform.infrastructure.ai.interfaces import ProviderMessage
from whatsapp_platform.infrastructure.ai.key_pool import KeyPool
from whatsapp_platform.infrastructure.ai.provider_strategy import FixedPriorityStrategy


class DummyProvider:
    @property
    def provider_name(self):
        return "gemini"

    async def generate(self, messages, api_key, model):
        pass


@pytest.mark.asyncio
async def test_config_store_persistence_across_restart(async_db_session_factory):
    """P1: Config changes persist across process restarts."""
    chat_id = "628123456789@s.whatsapp.net"

    # Store Instance 1: Write configuration
    store1 = AIStore(async_db_session_factory)
    config_store1 = AIChatConfigStore(db_store=store1)
    await config_store1.initialize()

    await config_store1.set_enabled(chat_id, True)
    await config_store1.set_model(chat_id, "gemini-1.5-flash")
    await config_store1.mark_notice_sent(chat_id)

    # Store Instance 2: Simulate restart by loading from same database
    store2 = AIStore(async_db_session_factory)
    config_store2 = AIChatConfigStore(db_store=store2)
    await config_store2.initialize()

    config = await config_store2.get(chat_id)
    assert config.enabled is True
    assert config.model == "gemini-1.5-flash"
    assert config.notice_sent is True


@pytest.mark.asyncio
async def test_context_cache_persistence_across_restart(async_db_session_factory):
    """P1: Context history persists across process restarts."""
    chat_id = "628123456789@s.whatsapp.net"

    # Service Instance 1: Append messages
    store1 = AIStore(async_db_session_factory)
    ai_service1 = AIService(
        providers={"gemini": (DummyProvider(), KeyPool(["k1"]))},
        strategy=FixedPriorityStrategy(["gemini"]),
        db_store=store1,
    )
    await ai_service1.initialize()
    await ai_service1.append_to_context(chat_id, "user", "Halo Bot")
    await ai_service1.append_to_context(chat_id, "assistant", "Halo! Ada yang bisa dibantu?")

    # Service Instance 2: Simulate restart by loading from same DB
    store2 = AIStore(async_db_session_factory)
    ai_service2 = AIService(
        providers={"gemini": (DummyProvider(), KeyPool(["k1"]))},
        strategy=FixedPriorityStrategy(["gemini"]),
        db_store=store2,
    )
    await ai_service2.initialize()

    context = await ai_service2.get_context(chat_id)
    assert len(context) == 2
    assert context[0] == ProviderMessage(role="user", content="Halo Bot")
    assert context[1] == ProviderMessage(role="assistant", content="Halo! Ada yang bisa dibantu?")


@pytest.mark.asyncio
async def test_context_cache_trimming_preserves_system_prompt(async_db_session_factory):
    """P4: Context trimming keeps system prompt and N most recent messages."""
    chat_id = "628123456789@s.whatsapp.net"
    store = AIStore(async_db_session_factory)

    # Limit to max 4 messages
    ai_service = AIService(
        providers={"gemini": (DummyProvider(), KeyPool(["k1"]))},
        strategy=FixedPriorityStrategy(["gemini"]),
        db_store=store,
        max_context_messages=4,
    )
    await ai_service.initialize()

    await ai_service.append_to_context(chat_id, "system", "System Instructions")
    await ai_service.append_to_context(chat_id, "user", "Msg 1")
    await ai_service.append_to_context(chat_id, "assistant", "Resp 1")
    await ai_service.append_to_context(chat_id, "user", "Msg 2")
    await ai_service.append_to_context(chat_id, "assistant", "Resp 2")  # Exceeds max 4!

    context = await ai_service.get_context(chat_id)
    assert len(context) == 4
    assert context[0].role == "system"
    assert context[0].content == "System Instructions"
    assert context[1].content == "Resp 1"
    assert context[2].content == "Msg 2"
    assert context[3].content == "Resp 2"

    # Database also trimmed
    db_context = await store.load_all_context()
    assert len(db_context[chat_id]) == 4


@pytest.mark.asyncio
async def test_clear_context_removes_memory_and_database(async_db_session_factory):
    """P4: clear_context (!ai reset) empties memory cache and database rows."""
    chat_id = "628123456789@s.whatsapp.net"
    store = AIStore(async_db_session_factory)

    ai_service = AIService(
        providers={"gemini": (DummyProvider(), KeyPool(["k1"]))},
        strategy=FixedPriorityStrategy(["gemini"]),
        db_store=store,
    )
    await ai_service.initialize()
    await ai_service.append_to_context(chat_id, "user", "Test message")

    assert len(await ai_service.get_context(chat_id)) == 1

    # Call reset
    await ai_service.clear_context(chat_id)

    # In-memory context is empty
    assert len(await ai_service.get_context(chat_id)) == 0

    # Database rows are deleted
    db_context = await store.load_all_context()
    assert chat_id not in db_context or len(db_context[chat_id]) == 0


async def test_context_trim_only_touches_one_chat(async_db_session_factory) -> None:
    store = AIStore(async_db_session_factory)
    for i in range(3):
        await store.append_context_message("a", ProviderMessage(role="user", content=f"a{i}"))
        await store.append_context_message("b", ProviderMessage(role="user", content=f"b{i}"))
    await store.trim_context_for_chat("a", 1)
    context = await store.load_all_context()
    assert [m.content for m in context["a"]] == ["a2"]
    assert [m.content for m in context["b"]] == ["b0", "b1", "b2"]


async def test_replace_memories_is_atomic(async_db_session_factory) -> None:
    store = AIStore(async_db_session_factory)
    await store.replace_memories("c", "u", ["a", "b"])
    with pytest.raises(IntegrityError):
        await store.replace_memories("c", "u", ["baru", None])  # type: ignore[list-item]
    assert await store.load_all_memories() == {("c", "u"): ["a", "b"]}


async def test_context_reset_at_roundtrips_as_utc(async_db_session_factory) -> None:
    store = AIStore(async_db_session_factory)
    moment = datetime(2026, 12, 1, 17, 30, 5, 123456, tzinfo=UTC)
    await store.save_config("c", AIChatConfig(enabled=True, context_reset_at=moment))
    loaded = (await store.load_all_configs())["c"]
    assert loaded.context_reset_at == moment
    assert loaded.context_reset_at.tzinfo is UTC
