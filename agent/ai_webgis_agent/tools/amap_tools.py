"""Amap (高德地图) tools for LangChain agents."""

from langchain_core.tools import tool

from ai_webgis_agent.core import RuntimeSettings, get_settings
from ai_webgis_agent.modules.amap.service import AmapService
from ai_webgis_agent.modules.amap.models import (
    POIItem,
    POISearchResult,
    GeocodeResult,
    RouteResult,
    AmapAPIError,
)


@tool
async def geocode(address: str, city: str | None = None) -> dict:
    """将地址转换为经纬度坐标.

    Args:
        address: 地址名称，如"北京市海淀区"、"天府广场"
        city: 可选的城市名称，用于限定搜索范围

    Returns:
        包含 location, name, coordSystem 的字典
        - location: "lng,lat" 格式的坐标
        - coordSystem: "gcj02" (高德坐标系)
    """
    settings = get_settings()
    service = AmapService(settings)

    try:
        result = await service.geocode(address, city)
        return {
            "location": result.location,
            "city": result.city,
            "adcode": result.adcode,
            "level": result.level,
            "name": address,
            "coordSystem": "gcj02",
        }
    except AmapAPIError as e:
        return {
            "error": e.message,
            "code": e.code,
            "address": address,
        }


@tool
async def poi_search(
    keywords: str,
    location: str | None = None,
    radius: int = 3000,
    city: str | None = None,
    offset: int = 10,
    page: int = 1,
) -> dict:
    """搜索附近的兴趣点 (POI).

    Args:
        keywords: 搜索关键词，如"火锅店"、"咖啡厅"
        location: 中心坐标 "lng,lat"，可选
        radius: 搜索半径，单位米，默认3000
        city: 城市名称，可选
        offset: 返回结果数量，默认10
        page: 页码，默认1

    Returns:
        包含 pois, total_count 的字典
        - pois: POI列表，每个包含 name, address, location, rating, cost, distance
        - total_count: 总结果数
    """
    settings = get_settings()
    service = AmapService(settings)

    try:
        result = await service.poi_search(
            keywords=keywords,
            location=location,
            radius=radius,
            city=city,
            offset=offset,
            page=page,
        )

        pois_data = [
            {
                "id": poi.id,
                "name": poi.name,
                "address": poi.address,
                "location": poi.location,
                "type": poi.type,
                "rating": poi.rating,
                "cost": poi.cost,
                "distance": poi.distance,
                "tel": poi.tel,
            }
            for poi in result.pois
        ]

        return {
            "type": "poi_search",
            "query": keywords,
            "location": location,
            "pois": pois_data,
            "total_count": result.count,
            "limit": offset,
            "page": page,
        }
    except AmapAPIError as e:
        return {
            "error": e.message,
            "code": e.code,
            "keywords": keywords,
        }


@tool
async def route_planning(
    origin: str,
    destination: str,
    mode: str = "driving",
    city: str | None = None,
) -> dict:
    """规划从起点到终点的路线.

    Args:
        origin: 起点坐标 "lng,lat" 或起点名称
        destination: 终点坐标 "lng,lat" 或终点名称
        mode: 出行方式 - driving(驾车), walking(步行), transit(公交)
        city: 城市名称，公交导航时需要

    Returns:
        包含 polyline, distance, duration, steps 的字典
        - polyline: 路线坐标串
        - distance: 总距离(米)
        - duration: 总时间(秒)
        - steps: 导航步骤列表
    """
    settings = get_settings()
    service = AmapService(settings)

    try:
        result = await service.route_planning(
            origin=origin,
            destination=destination,
            mode=mode,
            city=city,
        )

        steps_data = [
            {
                "instruction": step.instruction,
                "road": step.road,
                "distance": step.distance,
                "duration": step.duration,
            }
            for step in result.steps
        ]

        return {
            "type": "route",
            "origin": origin,
            "destination": destination,
            "polyline": result.polyline,
            "distance": result.distance,
            "duration": result.duration,
            "steps": steps_data,
            "mode": mode,
        }
    except AmapAPIError as e:
        return {
            "error": e.message,
            "code": e.code,
            "origin": origin,
            "destination": destination,
        }


# Tool list for agent creation
AMAP_TOOLS = [geocode, poi_search, route_planning]
