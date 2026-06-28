"""System status response schemas."""

from typing import Any

from pydantic import BaseModel, Field


class ProviderReadiness(BaseModel):
    configured: bool
    model: str | None = None


class GeneratedOutputReadiness(BaseModel):
    available: bool
    exists: bool
    writable: bool
    directory_name: str
    public_url_prefix: str


class HealthResponse(BaseModel):
    """Health check response."""

    status: str = "ok"
    version: str = "0.1.0"
    model_configured: bool
    model: str
    providers: dict[str, ProviderReadiness] = Field(default_factory=dict)
    generated_output: GeneratedOutputReadiness
    recent_run_status_counts: dict[str, int] = Field(default_factory=dict)


class DebugStatusResponse(BaseModel):
    status: str = "ok"
    version: str = "0.1.0"
    providers: dict[str, ProviderReadiness]
    generated_output: GeneratedOutputReadiness
    recent_run_status_counts: dict[str, int]
    recent_runs: list[dict[str, Any]]
