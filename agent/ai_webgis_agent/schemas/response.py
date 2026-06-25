from typing import Literal

from pydantic import BaseModel

from .common import GeoJsonLayerStyle, MapBounds


class RunCreateResponse(BaseModel):
    run_id: str


class HealthResponse(BaseModel):
    status: Literal["ok"]
    model_configured: bool
    model: str


class UploadedDatasetMetadataResponse(BaseModel):
    upload_id: str
    dataset_id: str
    layer_id: str
    name: str
    description: str
    geometry_type: Literal["point", "line", "polygon", "mixed"]
    source_url: str
    bounds: MapBounds
    feature_count: int
    original_filename: str
    style: GeoJsonLayerStyle


class UploadDatasetResponse(BaseModel):
    uploaded_dataset: UploadedDatasetMetadataResponse


class DatasetMetadataResponse(BaseModel):
    id: str
    layer_id: str
    name: str
    description: str
    geometry_type: Literal["point", "line", "polygon", "mixed"]
    source_url: str
    bounds: MapBounds | None = None
    style: GeoJsonLayerStyle
    aliases: list[str] = []


class DatasetSearchResponse(BaseModel):
    datasets: list[DatasetMetadataResponse]
    total: int