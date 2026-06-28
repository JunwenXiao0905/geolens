"""Frontend-state resolution for trusted target-recognition inputs."""

from dataclasses import dataclass
from typing import Any

from ai_webgis_agent.capabilities.target_recognition.catalog import (
    TrustedImageryCatalogEntry,
    TrustedImageryCatalogError,
    get_trusted_imagery,
)


TARGET_RECOGNITION_TASK_TYPES = {
    "target_extract_buildings",
    "target_segment_water",
    "target_describe_view",
}


class TargetRecognitionStateError(RuntimeError):
    """Raised when frontend state cannot resolve a trusted coverage layer."""


@dataclass(frozen=True)
class TargetRecognitionContext:
    task_type: str
    imagery: TrustedImageryCatalogEntry
    coverage_layer: dict[str, Any]
    coverage_bounds: dict[str, float]
    viewport: dict[str, float]


def is_target_recognition_task(task_type: str | None) -> bool:
    return str(task_type or "") in TARGET_RECOGNITION_TASK_TYPES


def _is_valid_bounds(value: Any) -> bool:
    if not isinstance(value, dict):
        return False
    return all(isinstance(value.get(key), (int, float)) for key in ("west", "south", "east", "north"))


def bounds_intersect(a: dict[str, float], b: dict[str, float]) -> bool:
    return not (a["east"] < b["west"] or a["west"] > b["east"] or a["north"] < b["south"] or a["south"] > b["north"])


def bounds_intersection(a: dict[str, float], b: dict[str, float]) -> dict[str, float]:
    return {
        "west": max(a["west"], b["west"]),
        "south": max(a["south"], b["south"]),
        "east": min(a["east"], b["east"]),
        "north": min(a["north"], b["north"]),
    }


def resolve_frontend_target_context(frontend_state: dict[str, Any], task_type: str) -> TargetRecognitionContext:
    viewport = frontend_state.get("viewport")
    if not _is_valid_bounds(viewport):
        raise TargetRecognitionStateError("缺少当前地图视角范围，请调整地图后重试。")

    layers = frontend_state.get("layers")
    if not isinstance(layers, list):
        raise TargetRecognitionStateError("缺少已加载图层状态，请先加载 WHU 或 NAIP demo 影像覆盖图层。")

    has_supported_layer_outside_view = False
    for layer in layers:
        if not isinstance(layer, dict) or layer.get("visible") is False:
            continue
        if layer.get("resultKind") != "imagery_coverage":
            continue
        supported_tasks = layer.get("supportedTasks") or []
        if task_type not in supported_tasks:
            continue

        imagery_id = str(layer.get("imageryId") or "")
        try:
            imagery = get_trusted_imagery(imagery_id)
        except TrustedImageryCatalogError:
            continue

        coverage_bounds = imagery.bounds.model_dump()
        if not bounds_intersect(coverage_bounds, viewport):
            has_supported_layer_outside_view = True
            continue
        target_viewport = bounds_intersection(coverage_bounds, viewport)

        return TargetRecognitionContext(
            task_type=task_type,
            imagery=imagery,
            coverage_layer={
                "id": layer.get("id"),
                "name": layer.get("name"),
                "datasetId": layer.get("datasetId"),
                "imageryId": imagery.imagery_id,
            },
            coverage_bounds=coverage_bounds,
            viewport=target_viewport,
        )

    if has_supported_layer_outside_view:
        raise TargetRecognitionStateError("当前视角不在已加载的 demo 影像覆盖范围内，请缩放到 WHU 或 NAIP 覆盖面后重试。")
    raise TargetRecognitionStateError("当前视角没有可用的目标识别影像覆盖。请先加载 WHU 建筑物或 NAIP 水体 demo 影像覆盖图层。")
