"""Tests for health check endpoints."""

import pytest
import pytest_asyncio
from httpx import ASGITransport, AsyncClient

from tests.test_api.conftest import MockContainer
from whatsapp_platform.application.interfaces.messaging_gateway import IMessagingGateway
from whatsapp_platform.infrastructure.config.settings import Settings
from whatsapp_platform.infrastructure.database.base import Base, create_engine_and_session_factory
from whatsapp_platform.presentation.api.app import create_api_app


@pytest_asyncio.fixture
async def health_env():
    """Client + gateway, so tests can flip the WhatsApp connection state."""
    engine, session_factory = create_engine_and_session_factory("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    settings = Settings(
        app_env="development",
        session_name="test-session",
        database_url="sqlite+aiosqlite:///:memory:",
        api_key="test-key",
    )
    container = MockContainer(settings, session_factory)
    gateway = container.resolve(IMessagingGateway)
    async with AsyncClient(transport=ASGITransport(app=create_api_app(container)), base_url="http://test") as client:
        yield client, gateway
    await engine.dispose()


@pytest.mark.asyncio
async def test_health_liveness(api_client: AsyncClient) -> None:
    """GET /health returns 200 with running status."""
    response = await api_client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["success"] is True
    assert "running" in data["message"].lower()


@pytest.mark.asyncio
async def test_health_readiness_when_whatsapp_connected(health_env) -> None:
    """GET /health/ready returns 200 only when WhatsApp is actually connected."""
    client, gateway = health_env
    await gateway.connect()

    response = await client.get("/health/ready")

    assert response.status_code == 200
    assert response.json()["success"] is True


@pytest.mark.asyncio
async def test_health_readiness_fails_when_whatsapp_disconnected(health_env) -> None:
    """A running process that lost WhatsApp must not report ready."""
    client, gateway = health_env
    await gateway.disconnect()

    response = await client.get("/health/ready")

    assert response.status_code == 503
    assert "whatsapp" in response.text.lower()


@pytest.mark.asyncio
async def test_health_liveness_ignores_whatsapp_state(health_env) -> None:
    """Liveness stays 200 so the API process itself is not reported dead."""
    client, gateway = health_env
    await gateway.disconnect()

    response = await client.get("/health")

    assert response.status_code == 200


@pytest.mark.asyncio
async def test_health_process_time_header(api_client: AsyncClient) -> None:
    """Response includes X-Process-Time header."""
    response = await api_client.get("/health")
    assert "x-process-time" in response.headers
