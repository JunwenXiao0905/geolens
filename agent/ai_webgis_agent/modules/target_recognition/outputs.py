"""Generated-output validation for target-recognition results."""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shapely.geometry import shape

from ai_webgis_agent.modules.analysis.service import GENERATED_DATA_DIR, GENERATED_DATA_URL_PREFIX
from ai_webgis_agent.schemas import MapBounds


class TargetRecognitionOutputError(RuntimeError):
    """Raised when a runner output is not a valid public GeoJSON result."""


@dataclass(frozen=True)
class ValidatedGeoJsonOutput:
    source_url: str
    file_path: Path
    bounds: MapBounds
    feature_count: int


def _generated_source_url(file_path: Path) -> str:
    resolved = file_path.resolve()
    generated_root = GENERATED_DATA_DIR.resolve()
    try:
        relative = resolved.relative_to(generated_root)
    except ValueError as exc:
        raise TargetRecognitionOutputError("生成结果必须位于 public/data/ai-webgis-agent/generated 目录下") from exc
    if ".." in relative.parts:
        raise TargetRecognitionOutputError("生成结果路径不安全")
    return f"{GENERATED_DATA_URL_PREFIX}/{relative.as_posix()}"


def _bounds_from_features(features: list[dict[str, Any]]) -> MapBounds:
    west = south = float("inf")
    east = north = float("-inf")
    for feature in features:
        geometry = feature.get("geometry")
        if not geometry:
            continue
        try:
            minx, miny, maxx, maxy = shape(geometry).bounds
        except Exception as exc:
            raise TargetRecognitionOutputError("生成 GeoJSON 包含无效几何") from exc
        west = min(west, minx)
        south = min(south, miny)
        east = max(east, maxx)
        north = max(north, maxy)
    if west == float("inf"):
        raise TargetRecognitionOutputError("生成 GeoJSON 没有可计算范围的几何")
    return MapBounds(west=west, south=south, east=east, north=north)


def validate_generated_geojson_output(file_path: str | Path) -> ValidatedGeoJsonOutput:
    path = Path(file_path)
    if not path.exists():
        raise TargetRecognitionOutputError(f"生成 GeoJSON 文件不存在：{path}")
    if path.suffix.lower() != ".geojson":
        raise TargetRecognitionOutputError("生成结果必须是 .geojson 文件")
    if path.stat().st_size == 0:
        raise TargetRecognitionOutputError(f"生成 GeoJSON 文件为空：{path}")

    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise TargetRecognitionOutputError(f"生成 GeoJSON 不是合法 JSON：{exc.msg}") from exc
    if not isinstance(payload, dict) or payload.get("type") != "FeatureCollection":
        raise TargetRecognitionOutputError("生成结果必须是 GeoJSON FeatureCollection")
    features = payload.get("features")
    if not isinstance(features, list) or not features:
        raise TargetRecognitionOutputError("生成 GeoJSON 必须包含至少一个要素")

    return ValidatedGeoJsonOutput(
        source_url=_generated_source_url(path),
        file_path=path,
        bounds=_bounds_from_features(features),
        feature_count=len(features),
    )
