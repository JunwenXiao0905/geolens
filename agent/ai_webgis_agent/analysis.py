# Backward compatibility - imports from modules/analysis
from ai_webgis_agent.modules.analysis import service as _service

BufferAnalysisError = _service.BufferAnalysisError
BufferAnalysisResult = _service.BufferAnalysisResult
GENERATED_DATA_DIR = _service.GENERATED_DATA_DIR
GENERATED_DATA_URL_PREFIX = _service.GENERATED_DATA_URL_PREFIX


def _sync_service_config() -> None:
    _service.GENERATED_DATA_DIR = GENERATED_DATA_DIR
    _service.GENERATED_DATA_URL_PREFIX = GENERATED_DATA_URL_PREFIX


def generate_buffer_analysis(*args, **kwargs):
    _sync_service_config()
    return _service.generate_buffer_analysis(*args, **kwargs)


async def generate_buffer_analysis_async(*args, **kwargs):
    _sync_service_config()
    return await _service.generate_buffer_analysis_async(*args, **kwargs)

__all__ = ["BufferAnalysisError", "BufferAnalysisResult", "generate_buffer_analysis", "generate_buffer_analysis_async", "GENERATED_DATA_DIR", "GENERATED_DATA_URL_PREFIX"]
