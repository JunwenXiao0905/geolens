"""AI Action Schema - LLM routing decision types."""

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field


class LoadDatasetAIAction(BaseModel):
    """LLM decision to load a dataset layer."""
    type: Literal["load_dataset"] = "load_dataset"
    dataset_id: str = Field(description="Target dataset ID to load")
    reason: str = Field(default="", description="LLM explanation for this decision")


class BufferAnalysisAIAction(BaseModel):
    """LLM decision to perform buffer analysis."""
    type: Literal["buffer_analysis"] = "buffer_analysis"
    dataset_id: str = Field(description="Target dataset ID for buffer analysis")
    distance_meters: float = Field(description="Buffer distance in meters", ge=1, le=10000)
    reason: str = Field(default="", description="LLM explanation for this decision")


class FitBoundsAIAction(BaseModel):
    """LLM decision to fit map bounds."""
    type: Literal["fit_bounds"] = "fit_bounds"
    target: Literal["dataset", "buffer_result", "custom"] = Field(description="What to fit bounds to")
    dataset_id: str | None = Field(default=None, description="Dataset ID if target is dataset")
    reason: str = Field(default="", description="LLM explanation for this decision")


class ClarifyAIAction(BaseModel):
    """LLM decision to request user clarification."""
    type: Literal["clarify"] = "clarify"
    question: str = Field(description="Question to ask user")
    options: list[str] = Field(default_factory=list, description="Available option IDs")
    reason: str = Field(default="", description="LLM explanation for this decision")


class ChatAIAction(BaseModel):
    """LLM decision to respond with plain text."""
    type: Literal["chat"] = "chat"
    response: str = Field(description="Direct response to user")
    reason: str = Field(default="", description="LLM explanation for this decision")


class UnsupportedAIAction(BaseModel):
    """LLM decision that request cannot be handled."""
    type: Literal["unsupported"] = "unsupported"
    reason: str = Field(default="", description="LLM explanation why unsupported")
    fallback_message: str = Field(default="暂不支持此操作", description="Message to show user")


# ===== 高德API相关AIAction =====


class POISearchResultAIAction(BaseModel):
    """LLM decision to show POI search results."""
    type: Literal["poi_search_result"] = "poi_search_result"
    query: str = Field(description="Search keywords")
    location: str = Field(description="Search center location")
    pois: list[dict] = Field(default_factory=list, description="POI list")
    total_count: int = Field(default=0, description="Total POI count")
    reason: str = Field(default="", description="LLM explanation for this decision")


class RouteLayerAIAction(BaseModel):
    """LLM decision to render route layer."""
    type: Literal["route_layer"] = "route_layer"
    route_id: str | None = Field(default=None, description="Route cache ID for fetching full data")
    origin: dict = Field(description="Origin info {name, location}")
    destination: dict = Field(description="Destination info {name, location}")
    polyline: str = Field(default="", description="Route polyline coordinates (optional if route_id provided)")
    distance: int = Field(default=0, description="Total distance in meters")
    duration: int = Field(default=0, description="Total duration in seconds")
    steps: list[dict] = Field(default_factory=list, description="Navigation steps")
    mode: Literal["driving", "walking", "transit"] = Field(default="driving", description="Travel mode")
    reason: str = Field(default="", description="LLM explanation for this decision")


class RequestLocationAIAction(BaseModel):
    """LLM decision to request user location."""
    type: Literal["request_location"] = "request_location"
    reason: str = Field(default="需要获取您的位置以搜索附近店铺", description="Why location is needed")
    fallback_prompt: str = Field(default="请告诉我您在哪个城市？", description="Fallback prompt if location fails")


class MarkLocationAIAction(BaseModel):
    """LLM decision to mark a single coordinate point."""
    type: Literal["mark_location"] = "mark_location"
    name: str = Field(description="Point name/label")
    location: str = Field(description="Coordinate in 'lng,lat' format")
    description: str | None = Field(default=None, description="Optional description")
    coordSystem: Literal["gcj02", "wgs84"] | None = Field(default="gcj02", description="Coordinate system, default gcj02 for Amap data")
    reason: str = Field(default="", description="LLM explanation for this decision")


AIAction = Annotated[
    Union[
        LoadDatasetAIAction,
        BufferAnalysisAIAction,
        FitBoundsAIAction,
        ClarifyAIAction,
        ChatAIAction,
        UnsupportedAIAction,
        POISearchResultAIAction,
        RouteLayerAIAction,
        RequestLocationAIAction,
        MarkLocationAIAction,
    ],
    Field(discriminator="type"),
]