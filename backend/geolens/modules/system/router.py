"""System module: 系统状态 API."""

from fastapi import APIRouter

from geolens.dependencies import get_settings
from geolens.modules.system.schema import DebugStatusResponse, HealthResponse
from geolens.modules.system.service import build_debug_status, build_health_response

router = APIRouter(prefix="/system", tags=["system"])


@router.get("/health", response_model=HealthResponse)
async def health_check() -> HealthResponse:
    """系统健康检查."""
    return build_health_response(get_settings())


@router.get("/ready")
async def readiness_check() -> dict:
    """系统就绪检查."""
    settings = get_settings()

    checks = {
        "deepseek_api": bool(settings.deepseek_api_key),
        "gaode_api": bool(settings.gaode_api_key),
    }

    all_ready = all(checks.values())

    return {
        "ready": all_ready,
        "checks": checks,
    }


@router.get("/debug", response_model=DebugStatusResponse)
async def debug_status() -> DebugStatusResponse:
    """Public-safe developer diagnostics."""
    return build_debug_status(get_settings())
