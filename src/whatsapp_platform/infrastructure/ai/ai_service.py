"""Layanan utama AI untuk mengelola kunci API, perputaran provider,
riwayat percakapan, dan pencatatan pemakaian harian.
"""

from __future__ import annotations

import asyncio
import json
import re
import time
from collections import defaultdict
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

import structlog

from whatsapp_platform.infrastructure.ai.claim_guard import (
    UNBACKED_CLAIM_REPLY,
    is_save_claim,
    is_unbacked_finance_claim,
)
from whatsapp_platform.infrastructure.ai.compact_formatter import compact_tool_result
from whatsapp_platform.infrastructure.ai.constants import (
    DEFAULT_MODELS,
    NINEROUTER_INTENT_MODEL_MAP,
    SUPPORTED_MODELS,
)
from whatsapp_platform.infrastructure.ai.finance_fast_path import try_finance_mutation_fast_path
from whatsapp_platform.infrastructure.ai.interfaces import (
    AIResponse,
    AllProvidersExhaustedError,
    ILLMProvider,
    ProviderError,
    ProviderMessage,
    RateLimitError,
)
from whatsapp_platform.infrastructure.ai.key_pool import KeyPool
from whatsapp_platform.infrastructure.ai.metrics_logger import log_ai_metrics
from whatsapp_platform.infrastructure.ai.provider_strategy import IProviderStrategy
from whatsapp_platform.infrastructure.ai.tool_policy import count_amounts
from whatsapp_platform.infrastructure.ai.tool_schema import ToolDefinition

if TYPE_CHECKING:
    from whatsapp_platform.infrastructure.ai.ai_store import AIStore

logger = structlog.get_logger()

RECORD_TOOL_NAMES = frozenset({"finance_add_expense", "finance_add_income", "finance_transfer"})
MAX_ITERATIONS_PER_MESSAGE = 8
MORE_TRANSACTIONS_HINT = (
    "\nIf the user's message contains another transaction or request that is not done yet, call its tool now."
)
OTHER_REQUEST_HINT = (
    "\nThe user asked for both a reminder and a transaction. If one of them is not done yet, call its tool now."
)
_ASKS_HISTORY = re.compile(r"\b(?:riwayat|histori|history|tampilkan|listkan)\b", re.IGNORECASE)
NOT_RECORDED_HINT = (
    "\nNothing has been recorded by this lookup. If the user asked to record a transaction, call its tool now; "
    "otherwise answer from this data."
)


class DailyUsageCounter:
    """Penghitung pemakaian AI harian untuk setiap provider."""

    def __init__(self) -> None:
        self._counts: dict[tuple[str, str], int] = defaultdict(int)
        self._lock = asyncio.Lock()

    async def increment(self, provider: str) -> None:
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        async with self._lock:
            self._counts[(provider, today)] += 1

    async def get_stats(self) -> dict[str, dict[str, int]]:
        """Mengembalikan statistik jumlah pemakaian per hari."""
        async with self._lock:
            result: dict[str, dict[str, int]] = defaultdict(dict)
            for (provider, date), count in self._counts.items():
                result[provider][date] = count
            return dict(result)


class _ProviderCircuitBreaker:
    """Pengaman otomatis untuk mengistirahatkan sementara provider yang semua kunci API-nya habis limit."""

    def __init__(self) -> None:
        self._cooling_until: dict[str, float] = {}

    def is_cooling(self, provider: str) -> bool:
        return time.monotonic() < self._cooling_until.get(provider, 0.0)

    def trip(self, provider: str, until: float) -> None:
        self._cooling_until[provider] = until

    def cooling_until(self, provider: str) -> float:
        return self._cooling_until.get(provider, 0.0)


class AIService:
    """Layanan utama pemproses balasan AI dan manajemen kunci API."""

    def __init__(
        self,
        providers: dict[str, tuple[ILLMProvider, KeyPool]],
        strategy: IProviderStrategy,
        default_models: dict[str, str] | None = None,
        intent_models: dict[str, dict[str, str]] | None = None,
        db_store: AIStore | None = None,
        max_context_messages: int = 20,
    ) -> None:
        """
        Args:
            providers: {provider_name: (adapter, key_pool)}
            strategy:  Provider ordering strategy (e.g. FixedPriorityStrategy)
            default_models: {provider_name: default_model_name}
            intent_models: {provider_name: {intent: model_name}} — per-intent model routing
            db_store:  Optional database store for persisting context history
            max_context_messages: Max messages per chat kept in context before trimming
        """
        self._providers = providers
        self._strategy = strategy
        self._default_models: dict[str, str] = default_models or DEFAULT_MODELS
        self._intent_models: dict[str, dict[str, str]] = (
            intent_models if intent_models is not None else {"ninerouter": dict(NINEROUTER_INTENT_MODEL_MAP)}
        )
        self._circuit_breaker = _ProviderCircuitBreaker()
        self.usage_counter = DailyUsageCounter()
        self._db_store = db_store
        self._max_context_messages = max_context_messages

        self._context_cache: dict[str, list[ProviderMessage]] = {}
        self._context_lock = asyncio.Lock()

    async def initialize(self) -> None:
        """Preload LLM context cache from the database into memory on startup."""
        if self._db_store:
            loaded = await self._db_store.load_all_context()
            async with self._context_lock:
                self._context_cache.update(loaded)

    # Context cache API
    # ------------------------------------------------------------------

    async def get_context(self, chat_jid: str) -> list[ProviderMessage]:
        """Return the current in-memory LLM context for a chat."""
        async with self._context_lock:
            return list(self._context_cache.get(chat_jid, []))

    async def append_to_context(
        self, chat_jid: str, role: str, content: str
    ) -> None:
        """Append a message to the context cache and persist to database with trimming."""
        msg = ProviderMessage(role=role, content=content)  # type: ignore[arg-type]
        async with self._context_lock:
            if chat_jid not in self._context_cache:
                self._context_cache[chat_jid] = []
            self._context_cache[chat_jid].append(msg)
            self._trim_in_memory_context(chat_jid)

        if self._db_store:
            await self._db_store.append_context_message(chat_jid, msg)
            await self._db_store.trim_context_for_chat(chat_jid, self._max_context_messages)

    def _trim_in_memory_context(self, chat_jid: str) -> None:
        """Trim in-memory history keeping system message (if any) and N most recent messages."""
        ctx = self._context_cache.get(chat_jid, [])
        if len(ctx) <= self._max_context_messages:
            return

        if ctx and ctx[0].role == "system":
            system_msg = ctx[0]
            rest = ctx[1:]
            keep_count = max(0, self._max_context_messages - 1)
            self._context_cache[chat_jid] = [system_msg, *rest[-keep_count:]]

        else:
            self._context_cache[chat_jid] = ctx[-self._max_context_messages:]

    async def clear_context(self, chat_jid: str) -> None:
        """Clear the LLM context window for a chat (!ai reset).

        This clears the context used for LLM prompting in memory and database.
        It does NOT delete any messages from the WhatsApp message database.
        """
        async with self._context_lock:
            self._context_cache.pop(chat_jid, None)
        if self._db_store:
            await self._db_store.delete_context_for_chat(chat_jid)
        logger.info("AI context cleared for chat", chat=chat_jid)


    # ------------------------------------------------------------------
    # Core generation
    # ------------------------------------------------------------------

    async def _call_provider_with_retry(
        self,
        chat_jid: str,
        messages: list[ProviderMessage],
        model_override: str | None = None,
        tools: list[ToolDefinition] | None = None,
        intent: str = "chat",
        request_id: str = "",
        llm_call_number: int = 1,
        total_llm_calls: int = 1,
    ) -> AIResponse:
        """Helper to invoke the best provider and key with circuit breaker, rotation, and AI_METRICS logging."""
        available = {
            name: not self._circuit_breaker.is_cooling(name)
            for name in self._providers
        }
        ordered = self._strategy.ordered_providers(available)

        # Override model hanya berlaku untuk provider pemilik model tsb; provider itu dicoba lebih dulu.
        override_owners = self._override_owners(model_override)
        if override_owners:
            ordered = [p for p in ordered if p in override_owners] + [
                p for p in ordered if p not in override_owners
            ]

        if not ordered:
            raise AllProvidersExhaustedError(
                "All providers are in cooldown — no provider available"
            )

        # Calculate payload metrics without logging raw messages
        system_chars = sum(len(m.content) for m in messages if m.role == "system")
        tool_result_chars = sum(len(m.content) for m in messages if m.role == "tool")
        non_system_non_tool = [m for m in messages if m.role in ("user", "assistant")]
        # History messages are non-system/non-tool messages excluding the last trigger message
        history_msgs = non_system_non_tool[:-1] if len(non_system_non_tool) > 1 else []
        history_chars = sum(len(m.content) for m in history_msgs)
        history_count = len(history_msgs)

        tool_count = len(tools) if tools else 0
        tool_def_chars = sum(len(json.dumps(t.to_openai_schema())) for t in tools) if tools else 0

        last_error: Exception | None = None

        for provider_name in ordered:
            adapter, pool = self._providers[provider_name]
            model = self._resolve_model(provider_name, intent, model_override, override_owners)

            for _attempt in range(pool.size()):
                key_info = await pool.next_available_key()
                if key_info is None:
                    until = await pool.all_cooling_until()
                    self._circuit_breaker.trip(provider_name, until)
                    logger.info(
                        "Provider circuit breaker tripped (all keys cooling)",
                        provider=provider_name,
                        cooling_until_in_seconds=max(0.0, until - time.monotonic()),
                    )
                    break

                idx, api_key = key_info
                call_start = time.monotonic()

                try:
                    if tools and adapter.supports_tool_calling:
                        response = await adapter.generate_with_tools(messages, tools, api_key, model)
                    else:
                        response = await adapter.generate(messages, api_key, model)

                    latency_ms = (time.monotonic() - call_start) * 1000
                    response.key_index_used = idx

                    # Log structured AI_METRICS without logging raw text
                    log_ai_metrics(
                        request_id=request_id or "req_" + str(int(call_start)),
                        jid=chat_jid,
                        intent=intent,
                        model=model,
                        provider=provider_name,
                        history_message_count=history_count,
                        history_chars=history_chars,
                        system_prompt_chars=system_chars,
                        tool_count=tool_count,
                        tool_definition_chars=tool_def_chars,
                        tool_result_chars=tool_result_chars,
                        token_usage=response.token_usage,
                        llm_call_number=llm_call_number,
                        total_llm_calls=total_llm_calls,
                        latency_ms=latency_ms,
                    )

                    await self.usage_counter.increment(provider_name)
                    return response

                except RateLimitError as exc:
                    latency_ms = (time.monotonic() - call_start) * 1000
                    await pool.mark_rate_limited(idx, exc.retry_after)
                    last_error = exc
                    logger.warning(
                        "llm_call_rate_limited",
                        provider=provider_name,
                        key_index=idx,
                        retry_after_seconds=exc.retry_after,
                        latency_ms=round(latency_ms, 1),
                        chat=chat_jid,
                    )

                except ProviderError as exc:
                    latency_ms = (time.monotonic() - call_start) * 1000
                    last_error = exc
                    logger.error(
                        "llm_call_provider_error",
                        provider=provider_name,
                        key_index=idx,
                        error=str(exc),
                        latency_ms=round(latency_ms, 1),
                        chat=chat_jid,
                        error_type="non_rate_limit",
                    )
                    break

            if await pool.is_all_cooling():
                until = await pool.all_cooling_until()
                self._circuit_breaker.trip(provider_name, until)

        raise AllProvidersExhaustedError(
            f"All providers exhausted. Last error: {last_error}"
        )

    @staticmethod
    def _override_owners(model_override: str | None) -> set[str]:
        """Provider yang mendaftarkan model override di SUPPORTED_MODELS (kosong jika tidak dikenal)."""
        if not model_override:
            return set()
        return {name for name, models in SUPPORTED_MODELS.items() if model_override in models}

    def _resolve_model(
        self,
        provider_name: str,
        intent: str,
        model_override: str | None,
        override_owners: set[str],
    ) -> str:
        """Pilih model: override (jika milik provider ini) → peta per-intent → default provider."""
        # Override yang tidak terdaftar di whitelist mana pun tetap diteruskan apa adanya.
        if model_override and (provider_name in override_owners or not override_owners):
            return model_override
        intent_model = self._intent_models.get(provider_name, {}).get(intent)
        if intent_model:
            return intent_model
        return self._default_models.get(provider_name, DEFAULT_MODELS.get(provider_name, ""))

    async def generate_reply(
        self,
        chat_jid: str,
        messages: list[ProviderMessage],
        model_override: str | None = None,
        intent: str = "chat",
        request_id: str = "",
    ) -> AIResponse:
        """Generate a reply using the best available provider/key."""
        return await self._call_provider_with_retry(
            chat_jid=chat_jid,
            messages=messages,
            model_override=model_override,
            tools=None,
            intent=intent,
            request_id=request_id,
            llm_call_number=1,
            total_llm_calls=1,
        )

    async def generate_reply_with_tools(
        self,
        chat_jid: str,
        messages: list[ProviderMessage],
        tool_executor: Any,
        tools: list[ToolDefinition],
        user_jid: Any,
        wa_chat_jid: Any,
        model_override: str | None = None,
        max_tool_iterations: int = 3,
        max_tool_result_chars: int = 1000,
        intent: str = "chat",
        request_id: str = "",
        message_id: str | None = None,
        user_text: str | None = None,
    ) -> AIResponse:
        """Generate a reply running an agentic tool calling loop with the executor.

        message_id: ID pesan WhatsApp pemicu; dipakai tool untuk idempotency & konfirmasi.
        user_text: teks asli pesan user pemicu; dipakai tool untuk memverifikasi konfirmasi.
        Hanya tool yang ditawarkan pada giliran ini (``tools``) yang boleh dieksekusi.
        """
        curr_messages = list(messages)
        iterations = 0
        offered_tool_names = {t.name for t in tools}

        async def run_tool(tc: Any) -> str:
            if tc.name not in offered_tool_names:
                logger.warning("Rejected tool call not offered this turn", chat=chat_jid, tool=tc.name)
                return json.dumps({
                    "status": "error",
                    "error": f"Tool '{tc.name}' tidak tersedia untuk permintaan ini.",
                })
            return await tool_executor.execute(
                tool_name=tc.name,
                arguments=tc.arguments,
                user_jid=user_jid,
                chat_jid=wa_chat_jid,
                message_id=message_id,
                user_text=user_text,
            )

        # "makan 30rb dan parkir 5rb": LLM sering memanggil tool satu per satu, jadi jangan berhenti di yang pertama.
        stated_amounts = count_amounts(user_text)
        amounts = max(1, stated_amounts)
        offered = {t.name for t in tools or []}
        may_record = stated_amounts > 0 and not RECORD_TOOL_NAMES.isdisjoint(offered)
        # Permintaan kedua di pesan yang sama: riwayat ditampilkan sesudah mencatat, pengingat dibuat juga.
        history_too = (
            may_record and "finance_get_transactions" in offered and bool(_ASKS_HISTORY.search(user_text or ""))
        )
        reminder_too = may_record and "reminder_create" in offered
        if history_too or reminder_too:
            max_tool_iterations = max(max_tool_iterations, min(amounts + 3, MAX_ITERATIONS_PER_MESSAGE))
        if amounts > 1:
            max_tool_iterations = max(max_tool_iterations, min(amounts + 1, MAX_ITERATIONS_PER_MESSAGE))
        recorded: dict[str, str] = {}
        record_failed = False
        only_lookups = True

        def with_confirmations(final: AIResponse) -> AIResponse:
            """Yang sudah tercatat dilaporkan apa adanya; teks LLM ikut hanya bila bertanya atau ada yang gagal."""
            if recorded and not reminder_too:  # dengan pengingat, teks LLM memuat hasil keduanya
                extra = [final.text] if final.text and (record_failed or "?" in final.text) else []
                final.text = "\n\n".join([*recorded.values(), *extra])
            return final

        while iterations < max_tool_iterations:
            response = await self._call_provider_with_retry(
                chat_jid=chat_jid,
                messages=curr_messages,
                model_override=model_override,
                tools=tools,
                intent=intent,
                request_id=request_id,
                llm_call_number=iterations + 1,
                total_llm_calls=iterations + 1,
            )

            # If LLM did not request any tool calls, return the final text response
            if not response.tool_calls:
                unbacked = (
                    iterations == 0 and intent == "finance" and is_unbacked_finance_claim(user_text, response.text)
                )
                # Setelah tool baca saja, "sudah dicatat" tetap palsu, kecuali user memang menanyakannya.
                false_record = (
                    iterations > 0 and may_record and only_lookups
                    and "?" not in (user_text or "") and is_save_claim(response.text)
                )
                if unbacked or false_record:
                    logger.warning("Blocked unbacked finance success claim", chat=chat_jid, intent=intent)
                    response.text = UNBACKED_CLAIM_REPLY
                return with_confirmations(response)

            # LLM requested tool execution(s)
            logger.info(
                "LLM requested tool calls",
                chat=chat_jid,
                iteration=iterations + 1,
                tool_calls=[{"name": tc.name, "arg_names": sorted(tc.arguments)} for tc in response.tool_calls],
            )
            logger.debug(
                "LLM tool call arguments",
                chat=chat_jid,
                tool_calls=[{"name": tc.name, "args": tc.arguments} for tc in response.tool_calls],
            )

            is_group = bool(getattr(wa_chat_jid, "is_group", False))
            curr_messages.append(
                ProviderMessage(
                    role="assistant",
                    content=response.text or "",
                    tool_calls=response.tool_calls,
                    raw_parts=response.raw_parts,
                )
            )
            all_recorded = True
            replies: list[str | None] = []
            fast_path_reply: str | None = None
            for tc in response.tool_calls:
                tool_output = await run_tool(tc)
                fast_path_reply = try_finance_mutation_fast_path(tc.name, tool_output, is_group=is_group)
                if tc.name in RECORD_TOOL_NAMES:
                    if fast_path_reply:
                        # Kunci argumen: panggilan yang sama persis tidak dikonfirmasi dua kali.
                        recorded[json.dumps([tc.name, tc.arguments], sort_keys=True, default=str)] = fast_path_reply
                    else:
                        record_failed = True
                replies.append(fast_path_reply)
                all_recorded = all_recorded and tc.name in RECORD_TOOL_NAMES and fast_path_reply is not None
                is_lookup = tc.name.startswith("finance_get_")
                only_lookups = only_lookups and is_lookup
                content = compact_tool_result(tc.name, tool_output, max_chars=max_tool_result_chars)
                if is_lookup and may_record and not recorded:
                    content += NOT_RECORDED_HINT
                if amounts > 1 or history_too:
                    content += MORE_TRANSACTIONS_HINT
                if reminder_too:
                    content += OTHER_REQUEST_HINT
                curr_messages.append(
                    ProviderMessage(role="tool", content=content, tool_call_id=tc.id, name=tc.name)
                )

            # Konfirmasi dibuat lokal (tanpa panggilan LLM lagi), kecuali pesan masih memuat transaksi lain.
            local_reply: list[str] | None = None
            if reminder_too:
                pass  # LLM merangkum pengingat dan transaksinya sekaligus.
            elif history_too and all_recorded:
                pass  # Sudah dicatat; riwayat yang diminta belum ditampilkan.
            elif history_too and len(recorded) >= amounts and all(replies):
                lookups = [r for r in replies if r and r not in recorded.values()]
                local_reply = [*recorded.values(), *lookups]
            elif all_recorded and len(recorded) >= amounts:
                local_reply = list(recorded.values())
            elif is_lookup and may_record and len(recorded) < amounts:
                pass  # LLM baru mengecek saldo/riwayat; transaksi yang diminta user belum tercatat.
            elif len(response.tool_calls) == 1 and fast_path_reply and not all_recorded:
                local_reply = [*recorded.values(), fast_path_reply]
            if local_reply:
                logger.info(
                    "Finance mutation fast-path confirmation generated locally (skipped 2nd LLM call)",
                    chat=chat_jid,
                    tool=response.tool_calls[-1].name,
                )
                return AIResponse(
                    text="\n\n".join(local_reply),
                    provider_used=response.provider_used,
                    key_index_used=response.key_index_used,
                    token_usage=response.token_usage,
                    latency_ms=response.latency_ms,
                )

            iterations += 1

        # Fallback if max iterations exceeded: ask LLM for final response without tools
        logger.warning(
            "Max tool calling iterations reached, forcing final text response",
            chat=chat_jid,
            iterations=iterations,
        )
        final = await self._call_provider_with_retry(
            chat_jid=chat_jid,
            messages=curr_messages,
            model_override=model_override,
            tools=None,
            intent=intent,
            request_id=request_id,
            llm_call_number=iterations + 1,
            total_llm_calls=iterations + 1,
        )
        return with_confirmations(final)

    # ------------------------------------------------------------------
    # Observability
    # ------------------------------------------------------------------

    async def get_provider_status(self) -> dict[str, dict]:
        """Return current status for all providers — used by !ai stats and !ai status."""
        status = {}
        for name, (_, pool) in self._providers.items():
            cooling_keys = await pool.get_cooling_keys()
            circuit_breaker_cooling = self._circuit_breaker.is_cooling(name)
            status[name] = {
                "available_keys": pool.size() - len(cooling_keys),
                "total_keys": pool.size(),
                "cooling_keys": cooling_keys,
                "circuit_breaker_active": circuit_breaker_cooling,
                "circuit_breaker_until": (
                    self._circuit_breaker.cooling_until(name)
                    if circuit_breaker_cooling
                    else None
                ),
            }
        return status
