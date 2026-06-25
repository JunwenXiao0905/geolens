import json
import re
import uuid
from pathlib import Path

from ai_webgis_agent.repositories import UploadValidationError, UploadedDatasetMetadata, UploadRepository
from ai_webgis_agent.lib.geometry_utils import (
    UploadedGeometryType,
    compute_feature_bounds,
    detect_geometry_category,
    GeometryValidationError,
)
from ai_webgis_agent.schemas import GeoJsonLayerStyle, MapBounds


ALLOWED_UPLOAD_EXTENSIONS = ("geojson", "json")

UPLOAD_STYLE_BY_GEOMETRY: dict[UploadedGeometryType, GeoJsonLayerStyle] = {
    "point": GeoJsonLayerStyle(
        strokeColor="#0F766E",
        fillColor="#14B8A6",
        strokeWidth=2,
        fillOpacity=0.92,
    ),
    "line": GeoJsonLayerStyle(
        strokeColor="#0F766E",
        fillColor="#0F766E",
        strokeWidth=3,
        fillOpacity=0.18,
    ),
    "polygon": GeoJsonLayerStyle(
        strokeColor="#0F766E",
        fillColor="#14B8A6",
        strokeWidth=2,
        fillOpacity=0.28,
    ),
    "mixed": GeoJsonLayerStyle(
        strokeColor="#0F766E",
        fillColor="#14B8A6",
        strokeWidth=2,
        fillOpacity=0.32,
    ),
}


def sanitize_upload_basename(filename: str) -> str:
    stem = Path(filename).stem.strip() or "upload"
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", stem).strip("-").lower() or "upload"


class InMemoryUploadRepository(UploadRepository):
    """In-memory implementation of UploadRepository."""

    def __init__(self, repo_root: Path) -> None:
        self._datasets: dict[str, UploadedDatasetMetadata] = {}
        self._repo_root = repo_root

    def create(
        self, filename: str, payload_bytes: bytes, settings
    ) -> UploadedDatasetMetadata:
        extension = Path(filename).suffix.lower().lstrip(".")
        if extension not in ALLOWED_UPLOAD_EXTENSIONS:
            raise UploadValidationError("仅支持 .geojson 和 .json 文件上传")
        if not payload_bytes:
            raise UploadValidationError("上传文件不能为空")
        if len(payload_bytes) > settings.ai_webgis_upload_max_bytes:
            raise UploadValidationError(
                f"上传文件不能超过 {settings.ai_webgis_upload_max_bytes} 字节"
            )

        try:
            payload_text = payload_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UploadValidationError("上传文件必须是 UTF-8 编码的 GeoJSON") from exc

        try:
            data = json.loads(payload_text)
        except json.JSONDecodeError as exc:
            raise UploadValidationError(f"上传文件不是合法 JSON：{exc.msg}") from exc

        if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
            raise UploadValidationError("上传文件必须是 GeoJSON FeatureCollection")

        features = data.get("features")
        if not isinstance(features, list):
            raise UploadValidationError("GeoJSON FeatureCollection 必须包含 features 数组")
        if not features:
            raise UploadValidationError("GeoJSON FeatureCollection 不能为空")
        if len(features) > settings.ai_webgis_upload_max_features:
            raise UploadValidationError(
                f"GeoJSON 要素数量不能超过 {settings.ai_webgis_upload_max_features}"
            )

        try:
            geometry_type = detect_geometry_category(features)
            bounds = compute_feature_bounds(features)
        except GeometryValidationError as exc:
            raise UploadValidationError(str(exc)) from exc

        display_name = Path(filename).stem.strip() or "上传数据"
        upload_id = uuid.uuid4().hex
        safe_stem = sanitize_upload_basename(filename)
        dataset_id = f"uploaded_{upload_id[:12]}"
        layer_id = f"uploaded-{safe_stem}-{upload_id[:8]}"

        upload_dir = (
            self._repo_root
            / "public"
            / "data"
            / "ai-webgis-agent"
            / settings.ai_webgis_upload_dirname
        )
        upload_dir.mkdir(parents=True, exist_ok=True)
        upload_dir.chmod(0o755)

        file_name = f"{upload_id[:8]}-{safe_stem}.geojson"
        file_path = upload_dir / file_name
        file_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        file_path.chmod(0o644)

        metadata = UploadedDatasetMetadata(
            upload_id=upload_id,
            dataset_id=dataset_id,
            layer_id=layer_id,
            name=display_name,
            description=f"用户上传的 {display_name} GeoJSON 数据集。",
            geometry_type=geometry_type,
            source_url=f"{settings.ai_webgis_upload_url_prefix}/{file_name}",
            file_path=file_path,
            style=UPLOAD_STYLE_BY_GEOMETRY[geometry_type],
            bounds=bounds,
            feature_count=len(features),
            original_filename=filename,
        )
        self._datasets[metadata.dataset_id] = metadata
        return metadata

    def get(self, dataset_id: str) -> UploadedDatasetMetadata:
        try:
            metadata = self._datasets[dataset_id]
        except KeyError as exc:
            raise UploadValidationError(f"未知上传数据集：{dataset_id}") from exc
        if not metadata.file_path.exists() or metadata.file_path.stat().st_size == 0:
            raise UploadValidationError(f"上传数据集文件不可用：{metadata.file_path}")
        return metadata

    def list(self) -> list[UploadedDatasetMetadata]:
        return list(self._datasets.values())

    def delete(self, dataset_id: str) -> None:
        if dataset_id not in self._datasets:
            raise UploadValidationError(f"未知上传数据集：{dataset_id}")
        del self._datasets[dataset_id]

    def search(self, query: str) -> list[UploadedDatasetMetadata]:
        query_lower = query.lower()
        return [
            dataset
            for dataset in self._datasets.values()
            if query_lower in dataset.name.lower()
            or query_lower in dataset.dataset_id.lower()
            or query_lower in dataset.original_filename.lower()
        ]
