"""Dependency Injection Container — wires all services, use cases, and feature modules."""

import asyncio
import sys
from datetime import timedelta
from pathlib import Path
from typing import Any, TypeVar, cast

import structlog
from sqlalchemy.ext.asyncio import AsyncEngine

from whatsapp_platform.application.interfaces.container import IContainer
from whatsapp_platform.application.interfaces.event_bus import IEventBus
from whatsapp_platform.application.interfaces.messaging_gateway import IMessagingGateway
from whatsapp_platform.application.services.event_bus import InMemoryEventBus
from whatsapp_platform.application.services.feature_registry import FeatureRegistry
from whatsapp_platform.application.services.typing_indicator import TypingIndicator
from whatsapp_platform.application.use_cases.get_conversation import (
    GetConversationHistoryUseCase,
)
from whatsapp_platform.application.use_cases.manage_group import GroupManagementUseCase
from whatsapp_platform.application.use_cases.manage_session import ManageSessionUseCase
from whatsapp_platform.application.use_cases.receive_message import (
    ReceiveMessageUseCase,
)
from whatsapp_platform.application.use_cases.send_media import SendMediaUseCase
from whatsapp_platform.application.use_cases.send_message import SendMessageUseCase
from whatsapp_platform.domain.repositories.contact_repository import IContactRepository
from whatsapp_platform.domain.repositories.conversation_repository import (
    IConversationRepository,
)
from whatsapp_platform.domain.repositories.message_repository import IMessageRepository
from whatsapp_platform.domain.repositories.session_repository import ISessionRepository
from whatsapp_platform.domain.value_objects.jid import JID
from whatsapp_platform.infrastructure.ai.ai_store import AIStore
from whatsapp_platform.infrastructure.config.settings import Settings
from whatsapp_platform.infrastructure.database.base import (
    create_engine_and_session_factory,
    ensure_postgres_url,
)
from whatsapp_platform.infrastructure.database.pg_backup import (
    backup_before_migration,
    snapshot_database,
)
from whatsapp_platform.infrastructure.database.repositories.contact_repo import (
    SQLAlchemyContactRepository,
)
from whatsapp_platform.infrastructure.database.repositories.conversation_repo import (
    SQLAlchemyConversationRepository,
)
from whatsapp_platform.infrastructure.database.repositories.message_repo import (
    SQLAlchemyMessageRepository,
)
from whatsapp_platform.infrastructure.database.repositories.session_repo import (
    SQLAlchemySessionRepository,
)
from whatsapp_platform.infrastructure.neonize.gateway import NeonizeGateway

T = TypeVar("T")
logger = structlog.get_logger()

PROJECT_ROOT = Path(__file__).resolve().parents[2]
BACKUP_ROOT = PROJECT_ROOT / "storage" / "backups"


class Container(IContainer):
    def __init__(self, settings: Settings | None = None) -> None:
        self._services: dict[type[Any], Any] = {}
        self.settings = settings or Settings()
        self._engine: AsyncEngine | None = None

    async def initialize(self) -> None:
        """Wire all dependencies and register them into the container."""
        logger.info("Initializing DI Container...", app_name=self.settings.app_name)

        self.register(Settings, self.settings)

        ensure_postgres_url(self.settings.database_url)
        await self._run_migrations()
        self._engine, session_factory = create_engine_and_session_factory(
            self.settings.database_url
        )

        session_repo = SQLAlchemySessionRepository(session_factory)
        message_repo = SQLAlchemyMessageRepository(session_factory)
        contact_repo = SQLAlchemyContactRepository(session_factory)
        conversation_repo = SQLAlchemyConversationRepository(session_factory)

        self.register(ISessionRepository, session_repo)
        self.register(IMessageRepository, message_repo)
        self.register(IContactRepository, contact_repo)
        self.register(IConversationRepository, conversation_repo)

        event_bus = InMemoryEventBus()
        gateway = NeonizeGateway(session_name=self.settings.session_name)

        self.register(IEventBus, event_bus)
        self.register(IMessagingGateway, gateway)

        send_msg_uc = SendMessageUseCase(gateway, message_repo, event_bus)
        send_media_uc = SendMediaUseCase(gateway, message_repo, event_bus)
        receive_msg_uc = ReceiveMessageUseCase(
            message_repo, conversation_repo
        )
        manage_session_uc = ManageSessionUseCase(gateway, session_repo)
        get_conv_uc = GetConversationHistoryUseCase(message_repo)
        manage_group_uc = GroupManagementUseCase(gateway)

        self.register(SendMessageUseCase, send_msg_uc)
        self.register(SendMediaUseCase, send_media_uc)
        self.register(ReceiveMessageUseCase, receive_msg_uc)
        self.register(ManageSessionUseCase, manage_session_uc)
        self.register(GetConversationHistoryUseCase, get_conv_uc)
        self.register(GroupManagementUseCase, manage_group_uc)

        import httpx

        from whatsapp_platform.application.use_cases.ai_reply import AIReplyUseCase
        from whatsapp_platform.features.ai.config_store import AIChatConfigStore
        from whatsapp_platform.features.ai.rate_guard import PerChatRateGuard
        from whatsapp_platform.infrastructure.ai.ai_service import AIService
        from whatsapp_platform.infrastructure.ai.constants import (
            DEFAULT_MODELS,
            DEFAULT_PROVIDER_ORDER,
            NINEROUTER_INTENT_MODEL_MAP,
        )
        from whatsapp_platform.infrastructure.ai.interfaces import ILLMProvider
        from whatsapp_platform.infrastructure.ai.key_pool import KeyPool
        from whatsapp_platform.infrastructure.ai.provider_strategy import FixedPriorityStrategy
        from whatsapp_platform.infrastructure.ai.providers.gemini import GeminiProvider
        from whatsapp_platform.infrastructure.ai.providers.groq import GroqProvider
        from whatsapp_platform.infrastructure.ai.providers.ninerouter import NineRouterProvider
        from whatsapp_platform.infrastructure.ai.providers.openrouter import OpenRouterProvider

        self._http_client = httpx.AsyncClient(
            timeout=httpx.Timeout(self.settings.ai_http_timeout_seconds)
        )

        ai_store = AIStore(session_factory)

        providers_map: dict[str, tuple[ILLMProvider, KeyPool]] = {}

        if self.settings.gemini_api_keys:
            gemini_adapter = GeminiProvider(
                self._http_client, cooldown_default=self.settings.ai_cooldown_default_seconds
            )
            gemini_pool = KeyPool(
                cast(list[str], self.settings.gemini_api_keys),
                default_cooldown_seconds=self.settings.ai_cooldown_default_seconds,
            )
            providers_map["gemini"] = (gemini_adapter, gemini_pool)

        if self.settings.groq_api_keys:
            groq_adapter = GroqProvider(
                self._http_client, cooldown_default=self.settings.ai_cooldown_default_seconds
            )
            groq_pool = KeyPool(
                cast(list[str], self.settings.groq_api_keys),
                default_cooldown_seconds=self.settings.ai_cooldown_default_seconds,
            )
            providers_map["groq"] = (groq_adapter, groq_pool)

        if self.settings.openrouter_api_keys:
            openrouter_adapter = OpenRouterProvider(
                self._http_client, cooldown_default=self.settings.ai_cooldown_default_seconds
            )
            openrouter_pool = KeyPool(
                cast(list[str], self.settings.openrouter_api_keys),
                default_cooldown_seconds=self.settings.ai_cooldown_default_seconds,
            )
            providers_map["openrouter"] = (openrouter_adapter, openrouter_pool)

        if self.settings.ninerouter_api_keys and self.settings.ninerouter_base_url:
            ninerouter_adapter = NineRouterProvider(
                client=self._http_client,
                base_url=self.settings.ninerouter_base_url,
                cooldown_default=self.settings.ai_cooldown_default_seconds,
            )
            ninerouter_pool = KeyPool(
                cast(list[str], self.settings.ninerouter_api_keys),
                default_cooldown_seconds=self.settings.ai_cooldown_default_seconds,
            )
            providers_map["ninerouter"] = (ninerouter_adapter, ninerouter_pool)

        chat_model = self.settings.ninerouter_model_chat or NINEROUTER_INTENT_MODEL_MAP["chat"]
        tools_model = self.settings.ninerouter_model_tools or NINEROUTER_INTENT_MODEL_MAP["finance"]
        vision_model = self.settings.ninerouter_model_vision or NINEROUTER_INTENT_MODEL_MAP["image"]
        default_models = {**DEFAULT_MODELS, "ninerouter": chat_model}
        intent_models = {
            "ninerouter": {
                "simple_chat": chat_model,
                "chat": chat_model,
                "finance": tools_model,
                "image": vision_model,
                "memory": tools_model,
            }
        }

        # Voice note: pool terpisah dari chat agar limit audio tidak mendinginkan key chat
        from whatsapp_platform.infrastructure.ai.transcriber import GroqWhisperTranscriber

        transcriber: GroqWhisperTranscriber | None = None
        if self.settings.ai_voice_enabled and self.settings.groq_api_keys:
            transcriber = GroqWhisperTranscriber(
                self._http_client,
                KeyPool(
                    cast(list[str], self.settings.groq_api_keys),
                    default_cooldown_seconds=self.settings.ai_cooldown_default_seconds,
                ),
                model=self.settings.ai_transcription_model,
                language=self.settings.ai_transcription_language,
                cooldown_default=self.settings.ai_cooldown_default_seconds,
            )
        elif self.settings.ai_voice_enabled:
            logger.info("Voice note transcription disabled: GROQ_API_KEYS kosong")

        strategy = FixedPriorityStrategy(DEFAULT_PROVIDER_ORDER)
        ai_service = AIService(
            providers=providers_map,
            strategy=strategy,
            default_models=default_models,
            intent_models=intent_models,
            db_store=ai_store,
            max_context_messages=self.settings.ai_context_window_messages,
        )
        await ai_service.initialize()

        # Finance feature wiring
        from whatsapp_platform.features.finance.service import FinanceService
        from whatsapp_platform.infrastructure.ai.composite_executor import CompositeToolExecutor
        from whatsapp_platform.infrastructure.database.repositories.finance_repo import (
            SQLAlchemyFinanceRepository,
        )
        from whatsapp_platform.infrastructure.finance.tool_executor import FinanceToolExecutor

        finance_repo = SQLAlchemyFinanceRepository(
            session_factory,
            pre_destructive_snapshot=lambda reason: snapshot_database(
                self.settings.database_url, BACKUP_ROOT, reason
            ),
        )
        finance_service = FinanceService(repo=finance_repo)
        finance_tool_executor = FinanceToolExecutor(finance_service=finance_service)

        self.register(SQLAlchemyFinanceRepository, finance_repo)
        self.register(FinanceService, finance_service)
        self.register(FinanceToolExecutor, finance_tool_executor)

        from whatsapp_platform.features.cashflow.pairing import CashflowPairingService

        self.register(CashflowPairingService, CashflowPairingService(session_factory))

        # Composite executor combining all tool domains
        composite_executor = CompositeToolExecutor()
        composite_executor.register("finance", finance_tool_executor)

        from whatsapp_platform.features.ai.memory_store import MemoryLimits, UserMemoryStore
        from whatsapp_platform.infrastructure.ai.memory_executor import MemoryToolExecutor

        memory_store = UserMemoryStore(
            db_store=ai_store,
            limits=MemoryLimits(
                max_entries=self.settings.ai_memory_max_entries,
                max_total_chars=self.settings.ai_memory_max_chars,
            ),
        )
        await memory_store.initialize()
        self.register(UserMemoryStore, memory_store)
        if self.settings.ai_memory_enabled:
            composite_executor.register("memory", MemoryToolExecutor(memory_store))

        # Scheduler: pengingat & laporan terjadwal
        from whatsapp_platform.features.scheduler.service import (
            SchedulerService,
            build_finance_report_text,
        )
        from whatsapp_platform.infrastructure.ai.reminder_executor import ReminderToolExecutor
        from whatsapp_platform.infrastructure.database.repositories.schedule_repo import (
            SQLAlchemyScheduleRepository,
        )

        async def _send_scheduled(chat_jid: str, text: str) -> None:
            await send_msg_uc.execute(chat_jid, text)

        async def _finance_report(owner_jid: str) -> str:
            return await build_finance_report_text(finance_service, owner_jid)

        scheduler_service = SchedulerService(
            repo=SQLAlchemyScheduleRepository(session_factory),
            send=_send_scheduled,
            build_finance_report=_finance_report,
        )
        self.register(SchedulerService, scheduler_service)
        if self.settings.scheduler_enabled:
            composite_executor.register(
                "reminder", ReminderToolExecutor(scheduler_service, is_group_admin=manage_group_uc.is_admin)
            )

        self.register(CompositeToolExecutor, composite_executor)

        # Riset web lewat Hermes (!agent)
        if self.settings.agent_ready:
            from whatsapp_platform.features.agent.service import AgentService
            from whatsapp_platform.infrastructure.agent.hermes_client import HermesClient
            from whatsapp_platform.infrastructure.database.repositories.agent_job_repo import (
                SQLAlchemyAgentJobRepository,
            )

            async def _send_agent_result(chat_jid: str, text: str, stored_text: str) -> None:
                await send_msg_uc.execute(chat_jid, text, stored_text=stored_text)

            self.register(
                AgentService,
                AgentService(
                    repo=SQLAlchemyAgentJobRepository(session_factory),
                    hermes=HermesClient(self._http_client, self.settings.agent_base_url, self.settings.agent_api_key),
                    send=_send_agent_result,
                    is_connected=gateway.is_connected,
                    typing=lambda chat_jid: TypingIndicator(gateway, JID.parse(chat_jid)),
                    timeout=timedelta(minutes=self.settings.agent_timeout_minutes),
                ),
            )

        from whatsapp_platform.infrastructure.ai.intent_classifier import LLMIntentClassifier

        intent_classifier = (
            LLMIntentClassifier(ai_service, timeout_seconds=self.settings.ai_intent_classifier_timeout_seconds)
            if self.settings.ai_intent_classifier_enabled
            else None
        )
        ai_reply_uc = AIReplyUseCase(
            ai_service=ai_service,
            get_conv_uc=get_conv_uc,
            tool_executor=composite_executor,
            context_window_messages=self.settings.ai_context_window_messages,
            max_context_chars=self.settings.ai_max_context_chars,
            memory_store=memory_store,
            intent_classifier=intent_classifier,
        )

        ai_config_store = AIChatConfigStore(
            db_store=ai_store, default_enabled=self.settings.ai_default_enabled
        )
        await ai_config_store.initialize()

        ai_rate_guard = PerChatRateGuard(
            max_requests=self.settings.ai_rate_limit_max_requests,
            window_seconds=self.settings.ai_rate_limit_window_seconds,
            per_user_max_requests=self.settings.ai_rate_limit_per_user_max_requests,
        )

        self.register(AIStore, ai_store)
        self.register(GroqWhisperTranscriber, transcriber)
        self.register(AIService, ai_service)
        self.register(AIReplyUseCase, ai_reply_uc)
        self.register(AIChatConfigStore, ai_config_store)
        self.register(PerChatRateGuard, ai_rate_guard)

        feature_registry = FeatureRegistry()
        self.register(FeatureRegistry, feature_registry)

    async def teardown(self) -> None:
        """Cleanup resources allocated by container (HTTP client, database)."""
        if hasattr(self, "_http_client") and self._http_client:
            await self._http_client.aclose()
            logger.info("Closed container shared HTTP client")

        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None




    def register(self, interface: Any, instance: Any) -> None:
        self._services[interface] = instance

    def resolve(self, interface: type[T] | Any) -> T:
        if interface not in self._services:
            raise KeyError(
                f"Service '{getattr(interface, '__name__', str(interface))}' is not registered in DI Container"
            )
        return self._services[interface]  # type: ignore[no-any-return]

    async def _run_migrations(self) -> None:
        """Run Alembic migrations asynchronously via subprocess.

        Executes `alembic upgrade head` in the project root directory.
        This ensures the database schema is always up-to-date on startup.
        """
        # Backup DB dulu jika ada migrasi tertunda; gagal backup = jangan migrasi.
        try:
            backup_path = await asyncio.to_thread(
                backup_before_migration, self.settings.database_url, PROJECT_ROOT, BACKUP_ROOT
            )
        except Exception as exc:
            raise RuntimeError(f"Database backup before migration failed: {exc}") from exc
        if backup_path:
            logger.info("Database backed up before migration", backup=str(backup_path))

        logger.info("Running Alembic migrations...", cwd=str(PROJECT_ROOT))
        try:
            proc = await asyncio.create_subprocess_exec(
                sys.executable, "-m", "alembic",
                "upgrade",
                "head",
                cwd=str(PROJECT_ROOT),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await proc.communicate()
            if proc.returncode != 0:
                error_msg = stderr.decode().strip()
                logger.error("Alembic migration failed", error=error_msg)
                raise RuntimeError(f"Alembic migration failed: {error_msg}")
            logger.info("Alembic migrations completed", output=stdout.decode().strip())
        except FileNotFoundError as exc:
            raise RuntimeError(
                "'alembic' command not found. Ensure it is installed in the virtual environment."
            ) from exc
