"""Health check router.

Provides liveness and readiness endpoints for monitoring and orchestration.
"""

from fastapi import APIRouter, HTTPException, Request, status

from whatsapp_platform.application.interfaces.messaging_gateway import IMessagingGateway
from whatsapp_platform.presentation.api.schemas.common_schemas import SuccessResponse

router = APIRouter(tags=["Health"])


@router.get(
    "/health",
    response_model=SuccessResponse,
    summary="Liveness check",
    description="Returns 200 OK if the API server is alive.",
)
async def health_liveness() -> SuccessResponse:
    return SuccessResponse(message="WhatsApp Platform API is running")


@router.get(
    "/health/ready",
    response_model=SuccessResponse,
    summary="Readiness check",
    description="Returns 200 only if the application is initialized AND connected to WhatsApp.",
)
async def health_readiness(request: Request) -> SuccessResponse:
    container = getattr(request.app.state, "container", None)
    if container is None:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Application container is not initialized",
        )

    try:
        gateway: IMessagingGateway = container.resolve(IMessagingGateway)  # type: ignore[type-abstract]
        connected = await gateway.is_connected()
    except Exception:
        connected = False
    if not connected:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="WhatsApp is not connected",
        )
    return SuccessResponse(message="WhatsApp Platform is ready")
