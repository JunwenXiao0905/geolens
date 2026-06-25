from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field

from .common import AnalysisMetric, GeoJsonLayerSource, GeoJsonLayerStyle, MapBounds


class LoadGeoJsonLayerAction(BaseModel):
    type: Literal["load_geojson_layer"]
    layerId: str
    layerName: str
    source: GeoJsonLayerSource
    style: GeoJsonLayerStyle
    bounds: MapBounds | None = None


class FitBoundsAction(BaseModel):
    type: Literal["fit_bounds"]
    bounds: MapBounds
    padding: int | None = None


class SetLayerVisibilityAction(BaseModel):
    type: Literal["set_layer_visibility"]
    layerId: str
    visible: bool


class ShowAnalysisSummaryAction(BaseModel):
    type: Literal["show_analysis_summary"]
    title: str
    summary: str
    metrics: list[AnalysisMetric] | None = None


# ===== 高德API相关Action =====


class POISearchResultAction(BaseModel):
    """POI搜索结果展示Action"""
    type: Literal["poi_search_result"]
    layerId: str | None = None
    layerName: str | None = None
    query: str                           # 搜索关键词
    location: str                        # 搜索中心点坐标
    pois: list[dict]                     # POI列表（简化格式供前端展示）
    total_count: int                     # 总结果数
    limit: int | None = None
    page: int | None = None


class RouteLayerAction(BaseModel):
    """路线图层渲染Action"""
    type: Literal["route_layer"]
    routeId: str                         # 路线唯一ID (from cache or generated)
    routeName: str                       # 路线名称
    polyline: str = ""                   # 路线坐标串 (optional if routeId in cache)
    origin: dict                         # 起点 {name, location}
    destination: dict                    # 终点 {name, location}
    distance: int                        # 总距离(米)
    duration: int                        # 总时间(秒)
    steps: list[dict] = []               # 导航步骤摘要
    coordSystem: Literal["gcj02", "wgs84"] | None = None  # 坐标系来源
    mode: Literal["driving", "walking", "transit"] = "driving"  # 出行方式


class RequestLocationAction(BaseModel):
    """请求用户位置Action"""
    type: Literal["request_location"]
    reason: str                          # 请求原因
    fallback_prompt: str                 # fallback提示语


class MarkLocationAction(BaseModel):
    """标注单个坐标点Action"""
    type: Literal["mark_location"]
    name: str                            # 标注点名称
    location: str                        # 坐标 "lng,lat" 格式
    description: str | None = None       # 可选描述
    coordSystem: Literal["gcj02", "wgs84"] | None = None  # 坐标系来源，默认gcj02


MapAction = Annotated[
    Union[
        LoadGeoJsonLayerAction,
        FitBoundsAction,
        SetLayerVisibilityAction,
        ShowAnalysisSummaryAction,
        POISearchResultAction,
        RouteLayerAction,
        RequestLocationAction,
        MarkLocationAction,
    ],
    Field(discriminator="type"),
]
