"""System readiness and public-safe diagnostics."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from ai_webgis_agent.core import RuntimeSettings
from ai_webgis_agent.core.observability import (
    recent_run_status_counts,
    recent_run_summaries,
    sanitize_diagnostics,
)
from ai_webgis_agent.modules.analysis.service import GENERATED_DATA_DIR, GENERATED_DATA_URL_PREFIX

from .schema import DebugStatusResponse, GeneratedOutputReadiness, HealthResponse, ProviderReadiness


def build_health_response(settings: RuntimeSettings) -> HealthResponse:
    return HealthResponse(
        model_configured=settings.model_configured,
        model=settings.deepseek_model,
        providers=_provider_readiness(settings),
        generated_output=_generated_output_readiness(),
        recent_run_status_counts=recent_run_status_counts(),
    )


def build_debug_status(settings: RuntimeSettings) -> DebugStatusResponse:
    payload: dict[str, Any] = {
        "status": "ok",
        "version": "0.1.0",
        "providers": _provider_readiness(settings),
        "generated_output": _generated_output_readiness(),
        "recent_run_status_counts": recent_run_status_counts(),
        "recent_runs": recent_run_summaries(limit=10),
    }
    return DebugStatusResponse.model_validate(sanitize_diagnostics(payload))


def _provider_readiness(settings: RuntimeSettings) -> dict[str, ProviderReadiness]:
    return {
        "deepseek": ProviderReadiness(
            configured=settings.model_configured,
            model=settings.deepseek_model,
        ),
        "amap": ProviderReadiness(
            configured=settings.amap_configured,
        ),
    }


def _generated_output_readiness() -> GeneratedOutputReadiness:
    path = Path(GENERATED_DATA_DIR)
    exists = path.exists()
    writable = os.access(path if exists else path.parent, os.W_OK)
    return GeneratedOutputReadiness(
        available=bool((exists and path.is_dir() and writable) or (not exists and writable)),
        exists=exists,
        writable=bool(writable),
        directory_name=path.name,
        public_url_prefix=GENERATED_DATA_URL_PREFIX,
    )
