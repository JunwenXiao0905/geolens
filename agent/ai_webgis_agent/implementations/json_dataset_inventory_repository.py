"""Public-safe dataset inventory backed by metadata.json."""

import json
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ai_webgis_agent.repositories import DatasetMetadata, DatasetSourceType, GeometryType, UploadedDatasetMetadata
from ai_webgis_agent.schemas import GeoJsonLayerStyle, MapBounds
from ai_webgis_agent.lib.paths import DATA_URL_PREFIX


PUBLIC_DATA_URL_PREFIX = DATA_URL_PREFIX


class DatasetInventoryError(ValueError):
    """Dataset inventory validation error."""


@dataclass(frozen=True)
class DatasetInventoryEntry:
    id: str
    layer_id: str
    name: str
    description: str
    geometry_type: GeometryType
    source_type: DatasetSourceType
    source_url: str
    file_path: Path
    style: GeoJsonLayerStyle
    bounds: MapBounds | None = None
    aliases: tuple[str, ...] = ()
    feature_count: int | None = None
    provenance: dict[str, Any] | None = None

    def to_public_dict(self) -> dict[str, Any]:
        record: dict[str, Any] = {
            "id": self.id,
            "layer_id": self.layer_id,
            "name": self.name,
            "description": self.description,
            "geometry_type": self.geometry_type,
            "source_type": self.source_type,
            "source_url": self.source_url,
            "style": _style_to_dict(self.style),
            "aliases": list(self.aliases),
        }
        if self.bounds:
            record["bounds"] = _bounds_to_dict(self.bounds)
        if self.feature_count is not None:
            record["feature_count"] = self.feature_count
        if self.provenance:
            record["provenance"] = self.provenance
        return record

    def to_dataset_metadata(self) -> DatasetMetadata:
        return DatasetMetadata(
            id=self.id,
            layer_id=self.layer_id,
            name=self.name,
            description=self.description,
            geometry_type=self.geometry_type,
            source_url=self.source_url,
            file_path=self.file_path,
            style=self.style,
            bounds=self.bounds,
            aliases=self.aliases,
            source_type=self.source_type,
            feature_count=self.feature_count,
            provenance=self.provenance,
        )


def default_repo_root() -> Path:
    from ai_webgis_agent.lib.paths import backend_root
    return backend_root()


def _bounds_to_dict(bounds: MapBounds) -> dict[str, float]:
    return {
        "west": bounds.west,
        "south": bounds.south,
        "east": bounds.east,
        "north": bounds.north,
    }


def _bounds_from_dict(value: dict[str, Any] | None) -> MapBounds | None:
    if not value:
        return None
    return MapBounds(
        west=float(value["west"]),
        south=float(value["south"]),
        east=float(value["east"]),
        north=float(value["north"]),
    )


def _style_to_dict(style: GeoJsonLayerStyle) -> dict[str, float | str]:
    return {
        "strokeColor": style.strokeColor,
        "fillColor": style.fillColor,
        "strokeWidth": style.strokeWidth,
        "fillOpacity": style.fillOpacity,
    }


def _style_from_dict(value: dict[str, Any] | None, geometry_type: str = "mixed") -> GeoJsonLayerStyle:
    if value:
        return GeoJsonLayerStyle(
            strokeColor=value.get("strokeColor", "#2563EB"),
            fillColor=value.get("fillColor", "#F59E0B"),
            strokeWidth=value.get("strokeWidth", 2),
            fillOpacity=value.get("fillOpacity", 0.32),
        )
    if geometry_type == "polygon":
        return GeoJsonLayerStyle(strokeColor="#DC2626", fillColor="#F97316", strokeWidth=2, fillOpacity=0.32)
    if geometry_type == "line":
        return GeoJsonLayerStyle(strokeColor="#0F766E", fillColor="#0F766E", strokeWidth=3, fillOpacity=0.18)
    return GeoJsonLayerStyle(strokeColor="#2563EB", fillColor="#F59E0B", strokeWidth=2, fillOpacity=0.9)


def _matches_query(entry: DatasetInventoryEntry, query: str) -> bool:
    query_lower = query.lower()
    haystack = [
        entry.id,
        entry.layer_id,
        entry.name,
        entry.description,
        entry.source_type,
        *entry.aliases,
    ]
    provenance = entry.provenance or {}
    haystack.extend(str(value) for value in provenance.values() if isinstance(value, str))
    return any(query_lower in str(value).lower() for value in haystack if value)


def _has_private_path(value: Any) -> bool:
    if isinstance(value, dict):
        return any(_has_private_path(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_private_path(item) for item in value)
    if not isinstance(value, str):
        return False
    return bool(re.search(r"[A-Za-z]:[\\/]|\\\\|file://|/tmp/|/app/", value))


def _assert_public_safe_record(record: dict[str, Any]) -> None:
    forbidden_keys = {"file_path", "path", "backend_path", "local_path", "absolute_path"}
    if forbidden_keys.intersection(record):
        raise DatasetInventoryError("public dataset metadata cannot include backend file paths")
    if _has_private_path(record):
        raise DatasetInventoryError("public dataset metadata contains a private filesystem path")


class JsonDatasetInventoryRepository:
    """Read and write public-safe dataset metadata under public/data."""

    def __init__(self, repo_root: Path | None = None) -> None:
        self.repo_root = repo_root or default_repo_root()
        self.public_root = self.repo_root / "data" / "ai-webgis-agent"
        self.metadata_path = self.public_root / "metadata.json"

    def ensure_layout(self) -> None:
        self.public_root.mkdir(parents=True, exist_ok=True)
        for name in ("static", "uploads", "generated"):
            (self.public_root / name).mkdir(parents=True, exist_ok=True)
        if not self.metadata_path.exists():
            self._write_payload({})

    def list(self, only_available: bool = True) -> list[DatasetInventoryEntry]:
        records = self._load_records()
        entries = [self._entry_from_record(record) for record in records.values()]
        if only_available:
            entries = [entry for entry in entries if self.validate_entry(entry)]
        return entries

    def search(self, query: str, only_available: bool = True) -> list[DatasetInventoryEntry]:
        return [entry for entry in self.list(only_available=only_available) if _matches_query(entry, query)]

    def get(self, dataset_id: str, require_available: bool = True) -> DatasetInventoryEntry:
        records = self._load_records()
        record = records.get(dataset_id)
        if not record:
            raise DatasetInventoryError(f"Unknown dataset: {dataset_id}")
        entry = self._entry_from_record(record)
        if require_available and not self.validate_entry(entry):
            raise DatasetInventoryError(f"Dataset file unavailable: {dataset_id}")
        return entry

    def get_dataset_metadata(self, dataset_id: str, require_available: bool = True) -> DatasetMetadata:
        return self.get(dataset_id, require_available=require_available).to_dataset_metadata()

    def validate_entry(self, entry: DatasetInventoryEntry) -> bool:
        return entry.file_path.exists() and entry.file_path.stat().st_size > 0

    def upsert_static_datasets(self, datasets: list[DatasetMetadata]) -> None:
        records = self._load_records()
        for dataset in datasets:
            if not dataset.file_path.exists() or dataset.file_path.stat().st_size == 0:
                continue
            entry = DatasetInventoryEntry(
                id=dataset.id,
                layer_id=dataset.layer_id,
                name=dataset.name,
                description=dataset.description,
                geometry_type=dataset.geometry_type,
                source_type="static",
                source_url=dataset.source_url,
                file_path=dataset.file_path,
                style=dataset.style,
                bounds=dataset.bounds,
                aliases=dataset.aliases,
                feature_count=dataset.feature_count,
                provenance=dataset.provenance,
            )
            records[entry.id] = entry.to_public_dict()
        self._save_records(records)

    def upsert_uploaded_datasets(self, datasets: list[UploadedDatasetMetadata]) -> None:
        records = self._load_records()
        for dataset in datasets:
            if not dataset.file_path.exists() or dataset.file_path.stat().st_size == 0:
                continue
            entry = DatasetInventoryEntry(
                id=dataset.dataset_id,
                layer_id=dataset.layer_id,
                name=dataset.name,
                description=dataset.description,
                geometry_type=dataset.geometry_type,
                source_type="uploaded",
                source_url=dataset.source_url,
                file_path=dataset.file_path,
                style=dataset.style,
                bounds=dataset.bounds,
                feature_count=dataset.feature_count,
                provenance={
                    "original_filename": dataset.original_filename,
                    "upload_id": dataset.upload_id,
                    "uploaded_at": dataset.uploaded_at,
                },
            )
            records[entry.id] = entry.to_public_dict()
        self._save_records(records)

    def register_generated_dataset(
        self,
        *,
        dataset_id: str,
        layer_id: str,
        name: str,
        source_url: str,
        geometry_type: GeometryType,
        feature_count: int | None = None,
        bounds: MapBounds | dict[str, Any] | None = None,
        style: GeoJsonLayerStyle | dict[str, Any] | None = None,
        aliases: tuple[str, ...] | list[str] = (),
        provenance: dict[str, Any] | None = None,
        description: str | None = None,
    ) -> DatasetInventoryEntry:
        entry = DatasetInventoryEntry(
            id=dataset_id,
            layer_id=layer_id,
            name=name,
            description=description or f"Runtime generated GeoJSON dataset: {name}.",
            geometry_type=geometry_type,
            source_type="generated",
            source_url=source_url,
            file_path=self.file_path_for_source_url(source_url),
            style=style if isinstance(style, GeoJsonLayerStyle) else _style_from_dict(style, geometry_type),
            bounds=bounds if isinstance(bounds, MapBounds) else _bounds_from_dict(bounds),
            aliases=tuple(aliases),
            feature_count=feature_count,
            provenance=provenance,
        )
        if not self.validate_entry(entry):
            raise DatasetInventoryError(f"Generated dataset file unavailable: {dataset_id}")

        records = self._load_records()
        records[entry.id] = entry.to_public_dict()
        self._save_records(records)
        return entry

    def remove(self, dataset_id: str) -> None:
        records = self._load_records()
        if dataset_id in records:
            del records[dataset_id]
            self._save_records(records)

    def file_path_for_source_url(self, source_url: str) -> Path:
        prefix = f"{PUBLIC_DATA_URL_PREFIX}/"
        if not source_url.startswith(prefix):
            raise DatasetInventoryError(f"Dataset source URL is not under {PUBLIC_DATA_URL_PREFIX}: {source_url}")
        relative = source_url[len(prefix):]
        if not relative or ".." in Path(relative).parts:
            raise DatasetInventoryError(f"Dataset source URL is not safe: {source_url}")
        return self.public_root / relative

    def _load_records(self) -> dict[str, dict[str, Any]]:
        self.ensure_layout()
        try:
            payload = json.loads(self.metadata_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            payload = {"version": "1.0", "datasets": {}}
        datasets = payload.get("datasets")
        return datasets if isinstance(datasets, dict) else {}

    def _save_records(self, records: dict[str, dict[str, Any]]) -> None:
        self.public_root.mkdir(parents=True, exist_ok=True)
        for name in ("static", "uploads", "generated"):
            (self.public_root / name).mkdir(parents=True, exist_ok=True)
        for record in records.values():
            _assert_public_safe_record(record)
        self._write_payload(records)

    def _write_payload(self, records: dict[str, dict[str, Any]]) -> None:
        payload = {"version": "1.0", "datasets": records}
        tmp_path = self.metadata_path.with_suffix(".json.tmp")
        tmp_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
        tmp_path.replace(self.metadata_path)

    def _entry_from_record(self, record: dict[str, Any]) -> DatasetInventoryEntry:
        _assert_public_safe_record(record)
        source_url = str(record["source_url"])
        geometry_type = record.get("geometry_type", "mixed")
        return DatasetInventoryEntry(
            id=str(record["id"]),
            layer_id=str(record["layer_id"]),
            name=str(record["name"]),
            description=str(record.get("description") or ""),
            geometry_type=geometry_type,
            source_type=record.get("source_type", "static"),
            source_url=source_url,
            file_path=self.file_path_for_source_url(source_url),
            style=_style_from_dict(record.get("style"), geometry_type),
            bounds=_bounds_from_dict(record.get("bounds")),
            aliases=tuple(record.get("aliases") or ()),
            feature_count=record.get("feature_count"),
            provenance=record.get("provenance"),
        )


def get_default_dataset_inventory_repository() -> JsonDatasetInventoryRepository:
    return JsonDatasetInventoryRepository()
