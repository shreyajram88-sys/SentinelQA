"""Validated HTTP response schemas."""

from pydantic import BaseModel, ConfigDict


class HealthResponse(BaseModel):
    """Minimal liveness response; no downstream checks are performed."""

    model_config = ConfigDict(extra="forbid")
    status: str = "ok"
    service: str = "SentinelQA"
