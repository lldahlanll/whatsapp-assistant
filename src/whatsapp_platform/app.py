"""Application Lifecycle runner managing startup and graceful shutdown."""

import asyncio
import logging
import os
import signal
import sys
from importlib.metadata import version as _pkg_version

import structlog
import uvicorn

from whatsapp_platform.application.interfaces.event_bus import IEventBus
from whatsapp_platform.application.interfaces.messaging_gateway import IMessagingGateway
from whatsapp_platform.application.services.feature_registry import FeatureRegistry
from whatsapp_platform.container import Container
from whatsapp_platform.features.ai import AIFeature
from whatsapp_platform.features.commands import CommandsFeature
from whatsapp_platform.features.messaging import MessagingFeature
from whatsapp_platform.features.scheduler import SchedulerFeature
from whatsapp_platform.features.session import SessionFeature
from whatsapp_platform.features.session.watchdog import ConnectionWatchdog
from whatsapp_platform.infrastructure.config.settings import Settings
from whatsapp_platform.infrastructure.logging.setup import setup_logging
from whatsapp_platform.presentation.api.app import create_api_app

logger = structlog.get_logger()

_APP_VERSION = _pkg_version("whatsapp-platform")

# Batas waktu shutdown sebelum hard exit saat watchdog meminta restart.
_RESTART_STOP_TIMEOUT_SECONDS = 20.0


def _hard_exit(code: int) -> None:
    """Keluar paksa setelah log di-flush.

    Thread worker Neonize bukan daemon dan baru selesai jika context Go dibatalkan, jadi keluar
    normal bisa menggantung selamanya dan supervisor (Docker/systemd) tidak pernah me-restart.
    """
    logging.shutdown()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


class Application:
    """Top-level application orchestrator.

    Responsibilities:
    - Setup logging and structured context
    - Initialize the DI container (runs Alembic migrations)
    - Register and initialize feature modules
    - Handle OS signals for graceful shutdown
    - Keep the asyncio event loop alive while the platform runs
    """

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or Settings()
        self.container = Container(self.settings)
        self._running = False
        self._api_task: asyncio.Task[None] | None = None
        self._watchdog: ConnectionWatchdog | None = None
        # Diisi jika proses harus keluar agar supervisor me-restart-nya (lihat main()).
        self.exit_code: int | None = None

    def request_restart(self, code: int = 1) -> None:
        """Minta main() menghentikan aplikasi lalu keluar dengan ``code``."""
        self.exit_code = code

    async def _on_whatsapp_dead(self, down_seconds: float) -> None:
        logger.critical(
            "WhatsApp unreachable — exiting so the supervisor restarts the bot",
            down_seconds=round(down_seconds, 1),
        )
        self.request_restart(1)

    async def start(self) -> None:
        """Start WhatsApp Platform Application."""
        setup_logging(
            log_level=self.settings.log_level,
            app_env=self.settings.app_env,
            log_file_path=self.settings.log_file_path,
            log_file_max_bytes=self.settings.log_file_max_bytes,
            log_file_backup_count=self.settings.log_file_backup_count,
        )
        logger.info(
            "Starting WhatsApp Platform Application",
            version=_APP_VERSION,
            env=self.settings.app_env,
            session=self.settings.session_name,
        )

        await self.container.initialize()
        feature_registry: FeatureRegistry = self.container.resolve(FeatureRegistry)

        feature_registry.register(SessionFeature())
        feature_registry.register(MessagingFeature())
        feature_registry.register(CommandsFeature())
        feature_registry.register(AIFeature())
        feature_registry.register(SchedulerFeature())

        # Dibuat sebelum fitur diinisialisasi: SessionFeature langsung connect, dan event QR
        # pertama harus sudah terpantau agar menunggu scan QR tidak dianggap koneksi mati.
        self._watchdog = ConnectionWatchdog(
            self.container.resolve(IMessagingGateway),  # type: ignore[type-abstract]
            on_dead=self._on_whatsapp_dead,
            timeout_seconds=self.settings.session_watchdog_timeout_seconds,
            awaiting_pairing=self.settings.pairing_method == "code"
            and bool(self.settings.pairing_phone_number),
        )
        self._watchdog.subscribe(self.container.resolve(IEventBus))  # type: ignore[type-abstract]

        await feature_registry.initialize_all(self.container)
        self._watchdog.start()

        for warning in self.settings.mikrotik_security_warnings():
            logger.warning("MikroTik config berisiko", detail=warning, env=self.settings.app_env)

        if self.settings.api_enabled:
            if not self.settings.api_key:
                logger.warning("API_KEY kosong: endpoint /api/v1/* menolak semua request (503) sampai diisi")
            self._api_task = asyncio.create_task(self._run_api_server())
            logger.info(
                "🌐 REST API server starting",
                host=self.settings.api_host,
                port=self.settings.api_port,
                docs_enabled=self.settings.api_docs_enabled,
            )

        self._running = True
        logger.info("🚀 WhatsApp Platform is running — waiting for events...")

    async def _run_api_server(self) -> None:
        """Run uvicorn ASGI server as an asyncio task alongside Neonize."""
        api_app = create_api_app(self.container)
        config = uvicorn.Config(
            app=api_app,
            host=self.settings.api_host,
            port=self.settings.api_port,
            log_level="warning",  # Suppress uvicorn access logs; structlog handles logging
            access_log=False,
        )
        server = uvicorn.Server(config)
        await server.serve()

    async def stop(self) -> None:
        """Graceful shutdown: disconnect gateway, shutdown feature modules."""
        if not self._running:
            return

        logger.info("Stopping WhatsApp Platform Application...")

        if self._watchdog is not None:
            await self._watchdog.stop()

        if self._api_task and not self._api_task.done():
            self._api_task.cancel()
            try:
                await self._api_task
            except asyncio.CancelledError:
                pass

        try:
            gateway: IMessagingGateway = self.container.resolve(IMessagingGateway)  # type: ignore[type-abstract]
            await gateway.disconnect()
        except Exception as exc:
            logger.warning(
                "Error disconnecting gateway during shutdown", error=str(exc), exc_info=True
            )

        feature_registry: FeatureRegistry = self.container.resolve(FeatureRegistry)
        await feature_registry.shutdown_all()

        await self.container.teardown()

        self._running = False
        logger.info("WhatsApp Platform stopped successfully.")


async def main() -> None:
    app = Application()
    loop = asyncio.get_running_loop()

    _shutdown_task: asyncio.Task[None] | None = None

    def _graceful_shutdown() -> None:
        nonlocal _shutdown_task
        logger.info("Received termination signal — initiating graceful shutdown...")
        _shutdown_task = asyncio.create_task(app.stop())

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _graceful_shutdown)
        except NotImplementedError:
            # Windows fallback
            signal.signal(sig, lambda s, f: _graceful_shutdown())

    try:
        await app.start()

        while app._running and app.exit_code is None:
            await asyncio.sleep(1)

    except (KeyboardInterrupt, SystemExit):
        await app.stop()
    except Exception as exc:
        logger.critical(
            "Fatal error in application main loop", error=str(exc), exc_info=True
        )
        await app.stop()
        sys.exit(1)

    if app.exit_code is not None:
        try:
            await asyncio.wait_for(app.stop(), timeout=_RESTART_STOP_TIMEOUT_SECONDS)
        except TimeoutError:
            logger.error("Shutdown timed out before restart — forcing exit")
        except Exception as exc:
            logger.error("Error during shutdown before restart", error=str(exc), exc_info=True)
        _hard_exit(app.exit_code)


if __name__ == "__main__":
    asyncio.run(main())
