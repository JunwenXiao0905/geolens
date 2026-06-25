"""Abstract repository for static dataset management."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from ai_webgis_agent.schemas import GeoJsonLayerStyle, MapBounds


GeometryType = Literal["polygon", "point", "line", "mixed"]
DatasetSourceType = Literal["static", "uploaded", "generated"]


@dataclass(frozen=True)
class DatasetMetadata:
    """Metadata for a static dataset."""

    id: str
    layer_id: str
    name: str
    description: str
    geometry_type: GeometryType
    source_url: str
    file_path: Path
    style: GeoJsonLayerStyle
    bounds: MapBounds | None = None
    aliases: tuple[str, ...] = ()
    source_type: DatasetSourceType = "static"
    feature_count: int | None = None
    provenance: dict[str, Any] | None = None

    def __hash__(self) -> int:
        return hash(self.id)


class DatasetRepository(ABC):
    """Abstract repository for static dataset management."""

    @abstractmethod
    def get(self, dataset_id: str) -> DatasetMetadata:
        """Get a dataset by ID."""
        ...

    @abstractmethod
    def list(self) -> list[DatasetMetadata]:
        """List all available datasets."""
        ...

    @abstractmethod
    def validate_file(self, dataset: DatasetMetadata) -> None:
        """Validate that dataset file exists and is not empty."""
        ...

    @abstractmethod
    def get_features_as_geojson(self, dataset_id: str) -> dict[str, Any]:
        """Get dataset features as GeoJSON FeatureCollection dict."""
        ...

    @abstractmethod
    def search(self, query: str) -> list[DatasetMetadata]:
        """Search datasets by name or aliases."""
        ...
