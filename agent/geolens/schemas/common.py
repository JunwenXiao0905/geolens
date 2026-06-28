from typing import Any

from pydantic import BaseModel


class MapBounds(BaseModel):
    west: float
    south: float
    east: float
    north: float


class GeoJsonLayerStyle(BaseModel):
    strokeColor: str
    fillColor: str
    strokeWidth: float
    fillOpacity: float


class GeoJsonLayerSource(BaseModel):
    kind: str = "url"
    url: str
    metadata: dict[str, Any] | None = None


class AnalysisMetric(BaseModel):
    label: str
    value: str
