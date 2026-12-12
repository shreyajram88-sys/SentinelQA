"""HTTP routes for the initial application foundation."""

from fastapi import APIRouter

from sentinelqa.api.schemas import HealthResponse

router = APIRouter()


@router.get("/health", response_model=HealthResponse, tags=["health"])
def health() -> HealthResponse:
    """Report process liveness without contacting external services."""
    return HealthResponse()
