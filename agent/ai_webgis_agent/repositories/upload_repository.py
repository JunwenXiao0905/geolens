"""Abstract repository for uploaded dataset management."""

from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from ai_webgis_agent.lib.geometry_utils import UploadedGeometryType
from ai_webgis_agent.schemas import GeoJsonLayerStyle, MapBounds


class UploadValidationError(ValueError):
    """Validation error for upload repository operations."""


@dataclass(frozen=True)
class UploadedDatasetMetadata:
    """Metadata for an uploaded dataset."""

    upload_id: str
    dataset_id: str
    layer_id: str
    name: str
    description: str
    geometry_type: UploadedGeometryType
    source_url: str
    file_path: Path
    style: GeoJsonLayerStyle
    bounds: MapBounds
    feature_count: int
    original_filename: str
    uploaded_at: str = ""


class UploadRepository(ABC):
    """Abstract repository for uploaded dataset management."""

    @abstractmethod
    def create(
        self, filename: str, payload_bytes: bytes, settings
    ) -> UploadedDatasetMetadata:
        """Create and store an uploaded dataset."""
        ...

    @abstractmethod
    def get(self, dataset_id: str) -> UploadedDatasetMetadata:
        """Get an uploaded dataset by ID."""
        ...

    @abstractmethod
    def delete(self, dataset_id: str) -> None:
        """Delete an uploaded dataset by ID."""
        ...

    @abstractmethod
    def list(self) -> list[UploadedDatasetMetadata]:
        """List all uploaded datasets."""
        ...

    @abstractmethod
    def search(self, query: str) -> list[UploadedDatasetMetadata]:
        """Search uploaded datasets by name."""
        ...
