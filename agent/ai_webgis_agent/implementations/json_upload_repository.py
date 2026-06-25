"""JSON manifest-based upload repository for persistent metadata storage."""

import json
import re
import uuid
from datetime import datetime
from pathlib import Path

from ai_webgis_agent.repositories import UploadValidationError, UploadedDatasetMetadata, UploadRepository
from ai_webgis_agent.implementations.json_dataset_inventory_repository import JsonDatasetInventoryRepository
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
    """Sanitize filename to safe basename."""
    stem = Path(filename).stem.strip() or "upload"
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", stem).strip("-").lower() or "upload"


class JsonUploadRepository(UploadRepository):
    """JSON manifest-based implementation of UploadRepository.

    Stores metadata in upload_manifest.json for persistence across restarts.
    GeoJSON files are stored in the uploads directory.
    """

    def __init__(self, repo_root: Path) -> None:
        self._repo_root = repo_root
        self._data_dir = repo_root / "agents" / "data"
        self._manifest_path = self._data_dir / "upload_manifest.json"
        self._uploads_dir = repo_root / "public" / "data" / "ai-webgis-agent" / "uploads"
        self._manifest = self._load_manifest()

    def _load_manifest(self) -> dict:
        """Load manifest from disk, create if not exists."""
        self._data_dir.mkdir(parents=True, exist_ok=True)
        self._uploads_dir.mkdir(parents=True, exist_ok=True)

        if self._manifest_path.exists():
            try:
                content = self._manifest_path.read_text(encoding="utf-8")
                return json.loads(content)
            except (json.JSONDecodeError, OSError):
                # Corrupted manifest, start fresh
                return {"datasets": {}, "version": "1.0"}

        return {"datasets": {}, "version": "1.0"}

    def _save_manifest(self) -> None:
        """Save manifest to disk."""
        self._manifest_path.write_text(
            json.dumps(self._manifest, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )

    def _metadata_from_record(self, record: dict) -> UploadedDatasetMetadata:
        """Convert manifest record to UploadedDatasetMetadata."""
        bounds_data = record.get("bounds")
        bounds = MapBounds(
            west=bounds_data["west"],
            south=bounds_data["south"],
            east=bounds_data["east"],
            north=bounds_data["north"],
        ) if bounds_data else None

        style_data = record.get("style", {})
        style = GeoJsonLayerStyle(
            strokeColor=style_data.get("strokeColor", "#0F766E"),
            fillColor=style_data.get("fillColor", "#14B8A6"),
            strokeWidth=style_data.get("strokeWidth", 2),
            fillOpacity=style_data.get("fillOpacity", 0.28),
        )

        return UploadedDatasetMetadata(
            upload_id=record["upload_id"],
            dataset_id=record["dataset_id"],
            layer_id=record["layer_id"],
            name=record["name"],
            description=record["description"],
            geometry_type=record["geometry_type"],
            source_url=record["source_url"],
            file_path=self._uploads_dir / record["filename"],
            style=style,
            bounds=bounds,
            feature_count=record["feature_count"],
            original_filename=record["original_filename"],
        )

    def _record_from_metadata(self, metadata: UploadedDatasetMetadata) -> dict:
        """Convert UploadedDatasetMetadata to manifest record."""
        bounds_dict = None
        if metadata.bounds:
            bounds_dict = {
                "west": metadata.bounds.west,
                "south": metadata.bounds.south,
                "east": metadata.bounds.east,
                "north": metadata.bounds.north,
            }

        return {
            "upload_id": metadata.upload_id,
            "dataset_id": metadata.dataset_id,
            "layer_id": metadata.layer_id,
            "name": metadata.name,
            "description": metadata.description,
            "geometry_type": metadata.geometry_type,
            "source_url": metadata.source_url,
            "filename": metadata.file_path.name,
            "bounds": bounds_dict,
            "style": {
                "strokeColor": metadata.style.strokeColor,
                "fillColor": metadata.style.fillColor,
                "strokeWidth": metadata.style.strokeWidth,
                "fillOpacity": metadata.style.fillOpacity,
            },
            "feature_count": metadata.feature_count,
            "original_filename": metadata.original_filename,
            "uploaded_at": datetime.utcnow().isoformat(),
        }

    def create(
        self, filename: str, payload_bytes: bytes, settings
    ) -> UploadedDatasetMetadata:
        """Create new upload: parse GeoJSON → write file → update manifest."""
        extension = Path(filename).suffix.lower().lstrip(".")
        if extension not in ALLOWED_UPLOAD_EXTENSIONS:
            raise UploadValidationError("Only .geojson and .json files are supported")
        if not payload_bytes:
            raise UploadValidationError("Upload file cannot be empty")
        if len(payload_bytes) > settings.ai_webgis_upload_max_bytes:
            raise UploadValidationError(
                f"Upload file cannot exceed {settings.ai_webgis_upload_max_bytes} bytes"
            )

        try:
            payload_text = payload_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UploadValidationError("Upload file must be UTF-8 encoded GeoJSON") from exc

        try:
            data = json.loads(payload_text)
        except json.JSONDecodeError as exc:
            raise UploadValidationError(f"Upload file is not valid JSON: {exc.msg}") from exc

        if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
            raise UploadValidationError("Upload file must be a GeoJSON FeatureCollection")

        features = data.get("features")
        if not isinstance(features, list):
            raise UploadValidationError("GeoJSON FeatureCollection must contain a features array")
        if not features:
            raise UploadValidationError("GeoJSON FeatureCollection cannot be empty")
        if len(features) > settings.ai_webgis_upload_max_features:
            raise UploadValidationError(
                f"GeoJSON feature count cannot exceed {settings.ai_webgis_upload_max_features}"
            )

        try:
            geometry_type = detect_geometry_category(features)
            bounds = compute_feature_bounds(features)
        except GeometryValidationError as exc:
            raise UploadValidationError(str(exc)) from exc

        display_name = Path(filename).stem.strip() or "Uploaded Data"
        upload_id = uuid.uuid4().hex
        safe_stem = sanitize_upload_basename(filename)
        dataset_id = f"uploaded_{upload_id[:12]}"
        layer_id = f"uploaded-{safe_stem}-{upload_id[:8]}"

        file_name = f"{upload_id[:8]}-{safe_stem}.geojson"
        file_path = self._uploads_dir / file_name
        file_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        source_url = f"{settings.ai_webgis_upload_url_prefix}/{file_name}"

        metadata = UploadedDatasetMetadata(
            upload_id=upload_id,
            dataset_id=dataset_id,
            layer_id=layer_id,
            name=display_name,
            description=f"User uploaded {display_name} GeoJSON dataset.",
            geometry_type=geometry_type,
            source_url=source_url,
            file_path=file_path,
            style=UPLOAD_STYLE_BY_GEOMETRY[geometry_type],
            bounds=bounds,
            feature_count=len(features),
            original_filename=filename,
        )

        # Update manifest
        record = self._record_from_metadata(metadata)
        self._manifest["datasets"][dataset_id] = record
        self._save_manifest()
        JsonDatasetInventoryRepository(self._repo_root).upsert_uploaded_datasets([metadata])

        return metadata

    def get(self, dataset_id: str) -> UploadedDatasetMetadata:
        """Get upload metadata by dataset_id."""
        record = self._manifest["datasets"].get(dataset_id)
        if not record:
            raise UploadValidationError(f"Unknown uploaded dataset: {dataset_id}")

        metadata = self._metadata_from_record(record)
        if not metadata.file_path.exists() or metadata.file_path.stat().st_size == 0:
            raise UploadValidationError(f"Upload dataset file unavailable: {metadata.file_path}")

        return metadata

    def delete(self, dataset_id: str) -> None:
        """Delete upload: remove file → update manifest."""
        record = self._manifest["datasets"].get(dataset_id)
        if not record:
            raise UploadValidationError(f"Unknown uploaded dataset: {dataset_id}")

        filename = record.get("filename")
        if filename:
            file_path = self._uploads_dir / filename
            if file_path.exists():
                file_path.unlink()

        del self._manifest["datasets"][dataset_id]
        self._save_manifest()
        JsonDatasetInventoryRepository(self._repo_root).remove(dataset_id)

    def list(self) -> list[UploadedDatasetMetadata]:
        """List all uploaded datasets."""
        return [
            self._metadata_from_record(record)
            for record in self._manifest["datasets"].values()
        ]

    def search(self, query: str) -> list[UploadedDatasetMetadata]:
        """Search datasets by name."""
        query_lower = query.lower()
        results = []
        for record in self._manifest["datasets"].values():
            if query_lower in record["name"].lower():
                results.append(self._metadata_from_record(record))
        return results
