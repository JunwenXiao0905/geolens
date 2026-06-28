"""Upload repository backed by the unified dataset inventory (metadata.json).

Uploaded datasets are persisted as ``source_type == "uploaded"`` entries in the same
``data/ai-webgis-agent/metadata.json`` catalog used by static and generated datasets.
GeoJSON payloads live in ``data/ai-webgis-agent/uploads/``. There is no separate
``var/upload_manifest.json`` — the inventory is the single source of truth, so uploads,
static demos, and generated layers all share one read path.
"""

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ai_webgis_agent.implementations.json_dataset_inventory_repository import (
    DatasetInventoryError,
    DatasetInventoryEntry,
    JsonDatasetInventoryRepository,
)
from ai_webgis_agent.lib.geometry_utils import (
    UploadedGeometryType,
    compute_feature_bounds,
    detect_geometry_category,
    GeometryValidationError,
)
from ai_webgis_agent.repositories import (
    UploadRepository,
    UploadValidationError,
    UploadedDatasetMetadata,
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
    """Upload repository persisted in the unified dataset inventory (metadata.json).

    GeoJSON files are stored in the uploads directory; their metadata is registered
    in the shared inventory alongside static and generated datasets.
    """

    def __init__(self, repo_root: Path) -> None:
        self._repo_root = repo_root
        self._inventory = JsonDatasetInventoryRepository(repo_root)
        self._uploads_dir = repo_root / "data" / "ai-webgis-agent" / "uploads"

    def create(
        self, filename: str, payload_bytes: bytes, settings
    ) -> UploadedDatasetMetadata:
        """Create new upload: parse GeoJSON → write file → register in inventory."""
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
        self._uploads_dir.mkdir(parents=True, exist_ok=True)
        file_path = self._uploads_dir / file_name
        file_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

        metadata = UploadedDatasetMetadata(
            upload_id=upload_id,
            dataset_id=dataset_id,
            layer_id=layer_id,
            name=display_name,
            description=f"User uploaded {display_name} GeoJSON dataset.",
            geometry_type=geometry_type,
            source_url=f"{settings.ai_webgis_upload_url_prefix}/{file_name}",
            file_path=file_path,
            style=UPLOAD_STYLE_BY_GEOMETRY[geometry_type],
            bounds=bounds,
            feature_count=len(features),
            original_filename=filename,
            uploaded_at=datetime.now(timezone.utc).isoformat(),
        )

        # Single write: register in the unified inventory (metadata.json).
        self._inventory.upsert_uploaded_datasets([metadata])
        return metadata

    def get(self, dataset_id: str) -> UploadedDatasetMetadata:
        """Get an uploaded dataset by ID from the inventory."""
        return self._entry_to_metadata(self._require_uploaded(dataset_id))

    def delete(self, dataset_id: str) -> None:
        """Delete upload: remove file → remove inventory entry."""
        entry = self._require_uploaded(dataset_id, require_available=False)
        if entry.file_path.exists():
            entry.file_path.unlink()
        self._inventory.remove(dataset_id)

    def list(self) -> list[UploadedDatasetMetadata]:
        """List all uploaded datasets from the inventory."""
        return [
            self._entry_to_metadata(entry)
            for entry in self._inventory.list()
            if entry.source_type == "uploaded"
        ]

    def search(self, query: str) -> list[UploadedDatasetMetadata]:
        """Search uploaded datasets by query (name / alias / provenance)."""
        return [
            self._entry_to_metadata(entry)
            for entry in self._inventory.search(query)
            if entry.source_type == "uploaded"
        ]

    def _require_uploaded(self, dataset_id: str, require_available: bool = True) -> DatasetInventoryEntry:
        """Look up a dataset, enforcing that it is an uploaded dataset.

        Raises UploadValidationError (not found / file unavailable / not an upload),
        preserving the UploadRepository contract consumed by the /uploads router.
        """
        try:
            entry = self._inventory.get(dataset_id, require_available=require_available)
        except DatasetInventoryError as exc:
            raise UploadValidationError(str(exc)) from exc
        if entry.source_type != "uploaded":
            raise UploadValidationError(f"Unknown uploaded dataset: {dataset_id}")
        return entry

    def _entry_to_metadata(self, entry: DatasetInventoryEntry) -> UploadedDatasetMetadata:
        """Reconstruct UploadedDatasetMetadata from an inventory entry."""
        provenance = entry.provenance or {}
        return UploadedDatasetMetadata(
            upload_id=str(provenance.get("upload_id", "")),
            dataset_id=entry.id,
            layer_id=entry.layer_id,
            name=entry.name,
            description=entry.description,
            geometry_type=entry.geometry_type,
            source_url=entry.source_url,
            file_path=entry.file_path,
            style=entry.style,
            bounds=entry.bounds or MapBounds(west=0, south=0, east=0, north=0),
            feature_count=entry.feature_count or 0,
            original_filename=str(provenance.get("original_filename", "")),
            uploaded_at=str(provenance.get("uploaded_at", "")),
        )
