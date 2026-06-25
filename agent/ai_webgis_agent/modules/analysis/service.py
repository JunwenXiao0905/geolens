import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pyproj import Transformer
from shapely.geometry import mapping, shape
from shapely.ops import transform

from ai_webgis_agent.repositories import DatasetMetadata, UploadedDatasetMetadata
from ai_webgis_agent.schemas import MapBounds
from ai_webgis_agent.datasets import validate_dataset_file
from ai_webgis_agent.implementations import JsonDatasetInventoryRepository
from ai_webgis_agent.schemas import GeoJsonLayerStyle

from ai_webgis_agent.lib.paths import backend_root

REPO_ROOT = backend_root()

GENERATED_DATA_DIR = REPO_ROOT / "public" / "data" / "ai-webgis-agent" / "generated"
GENERATED_DATA_URL_PREFIX = "/data/ai-webgis-agent/generated"
WGS84_CRS = "EPSG:4326"
BUFFER_CRS = "EPSG:3857"


class BufferAnalysisError(RuntimeError):
    pass


@dataclass(frozen=True)
class BufferAnalysisResult:
    layer_id: str
    layer_name: str
    source_url: str
    file_path: Path
    bounds: MapBounds
    input_feature_count: int
    output_feature_count: int
    distance_meters: float


def _validate_input_file(dataset: DatasetMetadata | UploadedDatasetMetadata) -> None:
    if isinstance(dataset, DatasetMetadata):
        validate_dataset_file(dataset)
        return
    # 上传数据集的 file_path 是空的，跳过文件验证
    if not dataset.file_path or str(dataset.file_path) == "":
        return
    if not dataset.file_path.exists():
        raise BufferAnalysisError(f"上传数据集文件不存在：{dataset.file_path}")
    if dataset.file_path.stat().st_size == 0:
        raise BufferAnalysisError(f"上传数据集文件为空：{dataset.file_path}")


def _validate_feature_collection(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
        raise BufferAnalysisError("输入 GeoJSON 必须是 FeatureCollection")
    features = data.get("features")
    if not isinstance(features, list) or not features:
        raise BufferAnalysisError("输入 GeoJSON 没有可分析的要素")
    return data


def _load_feature_collection_from_file(file_path: Path) -> dict[str, Any]:
    if not file_path.exists():
        raise BufferAnalysisError(f"输入 GeoJSON 文件不存在：{file_path}")
    if file_path.stat().st_size == 0:
        raise BufferAnalysisError(f"输入 GeoJSON 文件为空：{file_path}")
    try:
        data = json.loads(file_path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise BufferAnalysisError(f"输入 GeoJSON 不是合法 JSON：{exc.msg}") from exc
    return _validate_feature_collection(data)


async def _load_feature_collection_async(
    dataset: DatasetMetadata | UploadedDatasetMetadata,
    dataset_repo: Any | None = None,
) -> dict[str, Any]:
    """Load feature collection from database (async version)."""
    dataset_id = getattr(dataset, "id", getattr(dataset, "dataset_id", ""))

    if dataset_repo is None:
        _validate_input_file(dataset)
        file_path = getattr(dataset, "file_path", None)
        if not file_path:
            raise BufferAnalysisError(f"数据集没有可读取的文件路径：{dataset_id}")
        return _load_feature_collection_from_file(Path(file_path))

    try:
        get_features_result = dataset_repo.get_features_as_geojson(dataset_id)
        import asyncio
        if asyncio.iscoroutine(get_features_result):
            data = await get_features_result
        else:
            data = get_features_result
    except Exception as exc:
        raise BufferAnalysisError(f"从数据库读取数据失败：{exc}") from exc

    return _validate_feature_collection(data)


def generate_buffer_analysis(
    dataset: DatasetMetadata | UploadedDatasetMetadata,
    distance_meters: float,
    run_id: str,
    dataset_repo: Any | None = None,
) -> BufferAnalysisResult:
    """Sync version - kept for backward compatibility."""
    import asyncio
    return asyncio.run(generate_buffer_analysis_async(dataset, distance_meters, run_id, dataset_repo))


async def generate_buffer_analysis_async(
    dataset: DatasetMetadata | UploadedDatasetMetadata,
    distance_meters: float,
    run_id: str,
    dataset_repo: Any | None = None,
) -> BufferAnalysisResult:
    """Async version for use in async workflow."""
    if distance_meters <= 0:
        raise BufferAnalysisError("缓冲距离必须大于 0 米")
    if dataset.geometry_type != "point":
        dataset_id = getattr(dataset, "id", dataset.dataset_id)
        raise BufferAnalysisError(f"数据集暂不支持缓冲区分析：{dataset_id}")

    collection = await _load_feature_collection_async(dataset, dataset_repo)
    to_metric = Transformer.from_crs(WGS84_CRS, BUFFER_CRS, always_xy=True).transform
    to_wgs84 = Transformer.from_crs(BUFFER_CRS, WGS84_CRS, always_xy=True).transform
    output_features: list[dict[str, Any]] = []

    for index, feature in enumerate(collection["features"]):
        geometry = feature.get("geometry")
        if not geometry:
            continue
        try:
            metric_geometry = transform(to_metric, shape(geometry))
            buffered_geometry = metric_geometry.buffer(distance_meters)
            output_geometry = transform(to_wgs84, buffered_geometry)
        except Exception as exc:
            raise BufferAnalysisError(f"第 {index + 1} 个要素缓冲失败：{exc}") from exc

        properties = dict(feature.get("properties") or {})
        properties["buffer_distance_meters"] = distance_meters
        output_features.append(
            {
                "type": "Feature",
                "properties": properties,
                "geometry": mapping(output_geometry),
            }
        )

    if not output_features:
        raise BufferAnalysisError("没有生成任何缓冲区要素")

    GENERATED_DATA_DIR.mkdir(parents=True, exist_ok=True)
    safe_run_id = "".join(char for char in run_id if char.isalnum() or char == "-")[:36] or "run"
    dataset_key = getattr(dataset, "id", getattr(dataset, "dataset_id", "dataset"))
    file_name = f"{safe_run_id}-{dataset_key}-buffer.geojson"
    file_path = GENERATED_DATA_DIR / file_name
    result_collection = {
        "type": "FeatureCollection",
        "features": output_features,
    }
    file_path.write_text(json.dumps(result_collection, ensure_ascii=False), encoding="utf-8")
    bounds = _bounds_from_features(output_features)
    source_url = f"{GENERATED_DATA_URL_PREFIX}/{file_name}"
    input_dataset_id = getattr(dataset, "id", getattr(dataset, "dataset_id", dataset_key))

    if (
        GENERATED_DATA_DIR.name == "generated"
        and GENERATED_DATA_DIR.parent.name == "ai-webgis-agent"
        and GENERATED_DATA_DIR.parent.parent.name == "data"
        and GENERATED_DATA_DIR.parent.parent.parent.name == "public"
    ):
        JsonDatasetInventoryRepository(GENERATED_DATA_DIR.parents[3]).register_generated_dataset(
            dataset_id=f"generated_{safe_run_id}_{dataset_key}_buffer".replace("-", "_"),
            layer_id=f"{dataset.layer_id}-buffer-{safe_run_id[:8]}",
            name=f"{dataset.name} {distance_meters:g}米缓冲区",
            source_url=source_url,
            geometry_type="polygon",
            feature_count=len(output_features),
            bounds=bounds,
            style=GeoJsonLayerStyle(
                strokeColor="#DC2626",
                fillColor="#F97316",
                strokeWidth=2,
                fillOpacity=0.32,
            ),
            aliases=(f"{dataset.name} 缓冲区", "buffer", "generated buffer"),
            provenance={
                "source": "buffer_analysis",
                "source_dataset_id": str(input_dataset_id),
            },
        )

    return BufferAnalysisResult(
        layer_id=f"{dataset.layer_id}-buffer-{safe_run_id[:8]}",
        layer_name=f"{dataset.name} {distance_meters:g}米缓冲区",
        source_url=source_url,
        file_path=file_path,
        bounds=bounds,
        input_feature_count=len(collection["features"]),
        output_feature_count=len(output_features),
        distance_meters=distance_meters,
    )


def _bounds_from_features(features: list[dict[str, Any]]) -> MapBounds:
    """Calculate bounds from a list of features."""
    west = south = float("inf")
    east = north = float("-inf")
    for feature in features:
        geometry = feature.get("geometry")
        if not geometry:
            continue
        minx, miny, maxx, maxy = shape(geometry).bounds
        west = min(west, minx)
        south = min(south, miny)
        east = max(east, maxx)
        north = max(north, maxy)

    if west == float("inf"):
        raise BufferAnalysisError("输出 GeoJSON 没有可计算范围的几何")
    return MapBounds(west=west, south=south, east=east, north=north)
    to_metric = Transformer.from_crs(WGS84_CRS, BUFFER_CRS, always_xy=True).transform
    to_wgs84 = Transformer.from_crs(BUFFER_CRS, WGS84_CRS, always_xy=True).transform
    output_features: list[dict[str, Any]] = []

    for index, feature in enumerate(collection["features"]):
        geometry = feature.get("geometry")
        if not geometry:
            continue
        try:
            metric_geometry = transform(to_metric, shape(geometry))
            buffered_geometry = metric_geometry.buffer(distance_meters)
            output_geometry = transform(to_wgs84, buffered_geometry)
        except Exception as exc:
            raise BufferAnalysisError(f"第 {index + 1} 个要素缓冲失败：{exc}") from exc

        properties = dict(feature.get("properties") or {})
        properties["buffer_distance_meters"] = distance_meters
        output_features.append(
            {
                "type": "Feature",
                "properties": properties,
                "geometry": mapping(output_geometry),
            }
        )

    if not output_features:
        raise BufferAnalysisError("没有生成任何缓冲区要素")

    GENERATED_DATA_DIR.mkdir(parents=True, exist_ok=True)
    safe_run_id = "".join(char for char in run_id if char.isalnum() or char == "-")[:36] or "run"
    dataset_key = getattr(dataset, "id", getattr(dataset, "dataset_id", "dataset"))
    file_name = f"{safe_run_id}-{dataset_key}-buffer.geojson"
    file_path = GENERATED_DATA_DIR / file_name
    result_collection = {
        "type": "FeatureCollection",
        "features": output_features,
    }
    file_path.write_text(json.dumps(result_collection, ensure_ascii=False), encoding="utf-8")

    return BufferAnalysisResult(
        layer_id=f"{dataset.layer_id}-buffer-{safe_run_id[:8]}",
        layer_name=f"{dataset.name} {distance_meters:g}米缓冲区",
        source_url=f"{GENERATED_DATA_URL_PREFIX}/{file_name}",
        file_path=file_path,
        bounds=_bounds_from_features(output_features),
        input_feature_count=len(collection["features"]),
        output_feature_count=len(output_features),
        distance_meters=distance_meters,
    )
