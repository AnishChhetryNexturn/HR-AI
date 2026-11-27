from fastapi import APIRouter

from hr_ai.interfaces.api.schemas import HealthResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Return liveness status."""
    return HealthResponse(status="ok")


@router.get("/ready", response_model=HealthResponse)
def ready() -> HealthResponse:
    """Return readiness status."""
    return HealthResponse(status="ready")
