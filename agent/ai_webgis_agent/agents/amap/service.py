"""高德地图API调用封装"""

import logging
from typing import Any

import httpx

from ai_webgis_agent.core import RuntimeSettings
from .models import POIItem, POISearchResult, GeocodeResult, RouteResult, RouteStep, AmapAPIError

logger = logging.getLogger(__name__)

AMAP_BASE_URL = "https://restapi.amap.com/v3"


def _parse_distance(value: Any) -> int | None:
    """Parse distance value from Amap API response.

    Amap returns:
    - Integer string when location provided: "1500"
    - Empty array [] when only city provided
    - None when not available
    """
    if value is None:
        return None
    if isinstance(value, list):
        return None  # Empty array case
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    if isinstance(value, (int, float)):
        return int(value)
    return None


def _parse_float(value: Any) -> float | None:
    """Parse float value from Amap API response (rating, cost).

    Amap returns:
    - Float string: "4.8", "105.00"
    - Empty array [] when not available
    - None when not available
    """
    if value is None:
        return None
    if isinstance(value, list):
        return None  # Empty array case
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _parse_string(value: Any) -> str | None:
    """Parse string value from Amap API response (tel, address, etc).

    Amap returns:
    - Normal string
    - Empty array [] when not available
    - None when not available
    """
    if value is None:
        return None
    if isinstance(value, list):
        return None  # Empty array case
    if isinstance(value, str):
        return value
    return None


class AmapService:
    """高德地图API服务"""

    def __init__(self, settings: RuntimeSettings):
        self.settings = settings
        self.api_key = settings.gaode_api_key

    def _check_configured(self) -> None:
        if not self.api_key:
            raise AmapAPIError("CONFIG_ERROR", "高德API Key未配置，请设置GAODE环境变量")

    async def _call_api(self, endpoint: str, params: dict) -> dict:
        """调用高德API"""
        self._check_configured()
        params["key"] = self.api_key
        params["output"] = "json"

        url = f"{AMAP_BASE_URL}/{endpoint}"

        try:
            async with httpx.AsyncClient(timeout=self.settings.ai_webgis_tool_timeout_seconds) as client:
                response = await client.get(url, params=params)
                response.raise_for_status()
                data = response.json()

            if data.get("status") != "1":
                raise AmapAPIError(
                    data.get("infocode", "UNKNOWN"),
                    data.get("info", "未知错误")
                )

            return data

        except httpx.TimeoutException as e:
            raise AmapAPIError("TIMEOUT", f"高德API超时: {e}")
        except httpx.HTTPStatusError as e:
            raise AmapAPIError("HTTP_ERROR", f"高德API请求失败: {e.response.status_code}")

    async def poi_search(
        self,
        keywords: str,
        location: str | None = None,
        city: str | None = None,
        city_limit: bool = False,
        radius: int = 5000,
        offset: int = 10,
        page: int = 1,
    ) -> POISearchResult:
        """POI关键字搜索"""
        params = {
            "keywords": keywords,
            "offset": str(offset),
            "page": str(page),
            "extensions": "all",  # 返回扩展信息（评分、人均等）
        }

        if location:
            params["location"] = location
            params["radius"] = str(radius)
        if city:
            params["city"] = city
            params["citylimit"] = str(city_limit).lower()

        data = await self._call_api("place/text", params)

        pois = []
        for poi_data in data.get("pois", []):
            biz_ext = poi_data.get("biz_ext", {})
            photos = poi_data.get("photos", [])

            poi = POIItem(
                id=poi_data.get("id", ""),
                name=poi_data.get("name", ""),
                address=_parse_string(poi_data.get("address")) or "",
                location=poi_data.get("location", ""),
                type=_parse_string(poi_data.get("type")) or "",
                tel=_parse_string(poi_data.get("tel")),
                rating=_parse_float(biz_ext.get("rating")),
                cost=_parse_float(biz_ext.get("cost")),
                distance=_parse_distance(poi_data.get("distance")),
                photo_url=photos[0].get("url") if photos else None,
                cityname=_parse_string(poi_data.get("cityname")),
                adname=_parse_string(poi_data.get("adname")),
            )
            pois.append(poi)

        return POISearchResult(
            count=int(data.get("count", 0)),
            pois=pois,
        )

    async def geocode(self, address: str, city: str | None = None) -> GeocodeResult:
        """地理编码：地址转坐标"""
        params = {"address": address}
        if city:
            params["city"] = city

        data = await self._call_api("geocode/geo", params)

        geocodes = data.get("geocodes", [])
        if not geocodes:
            raise AmapAPIError("NO_RESULT", f"未找到地址: {address}")

        geo = geocodes[0]
        return GeocodeResult(
            location=geo.get("location", ""),
            city=geo.get("city", ""),
            adcode=geo.get("adcode"),
            level=geo.get("level"),
        )

    async def route_planning(
        self,
        origin: str,
        destination: str,
        mode: str = "driving",  # driving, walking, transit
        city: str | None = None,  # 公交导航需要城市
    ) -> RouteResult:
        """路径规划"""
        endpoint = f"direction/{mode}"

        params = {
            "origin": origin,
            "destination": destination,
            "extensions": "all",  # 返回完整信息
        }

        # 公交导航需要城市参数
        if mode == "transit" and city:
            params["city"] = city

        data = await self._call_api(endpoint, params)

        # 解析路径数据 - 不同模式结构不同
        route = data.get("route", {})

        if mode == "transit":
            return self._parse_transit_route(route, origin, destination)

        # driving/walking 模式
        paths = route.get("paths", [])
        if not paths:
            raise AmapAPIError("NO_ROUTE", "无法规划路线")

        path = paths[0]  # 取第一条路线

        steps = []
        full_polyline = ""
        for step_data in path.get("steps", []):
            step = RouteStep(
                instruction=step_data.get("instruction", ""),
                road=_parse_string(step_data.get("road")),
                distance=_parse_distance(step_data.get("distance")) or 0,
                duration=_parse_distance(step_data.get("duration")) or 0,
                polyline=_parse_string(step_data.get("polyline")),
            )
            steps.append(step)

            # 拼接完整路线坐标
            if step_data.get("polyline"):
                if full_polyline:
                    full_polyline += ";"
                full_polyline += step_data.get("polyline", "")

        return RouteResult(
            origin=origin,
            destination=destination,
            distance=int(path.get("distance", 0)),
            duration=int(path.get("duration", 0)),
            steps=steps,
            polyline=full_polyline,
        )

    def _parse_transit_route(self, route: dict, origin: str, destination: str) -> RouteResult:
        """解析公交导航结果"""
        transits = route.get("transits", [])
        if not transits:
            raise AmapAPIError("NO_ROUTE", "无法规划公交路线")

        transit = transits[0]  # 取第一条推荐路线

        steps = []
        full_polyline = ""
        total_distance = int(transit.get("distance", 0))
        total_duration = int(transit.get("duration", 0))

        for segment in transit.get("segments", []):
            # 步行段
            walking = segment.get("walking")
            if walking:
                walk_instruction = walking.get("instruction", "步行")
                walk_polyline = _parse_string(walking.get("polyline"))
                steps.append(RouteStep(
                    instruction=walk_instruction,
                    road=None,
                    distance=_parse_distance(walking.get("distance")) or 0,
                    duration=_parse_distance(walking.get("duration")) or 0,
                    polyline=walk_polyline,
                ))
                if walk_polyline:
                    if full_polyline:
                        full_polyline += ";"
                    full_polyline += walk_polyline

            # 公交段
            bus = segment.get("bus")
            if bus:
                buslines = bus.get("buslines", [])
                if buslines:
                    busline = buslines[0]
                    bus_name = busline.get("name", "公交")
                    bus_polyline = _parse_string(busline.get("polyline"))
                    steps.append(RouteStep(
                        instruction=f"乘坐 {bus_name}",
                        road=bus_name,
                        distance=_parse_distance(busline.get("distance")) or 0,
                        duration=_parse_distance(busline.get("duration")) or 0,
                        polyline=bus_polyline,
                    ))
                    if bus_polyline:
                        if full_polyline:
                            full_polyline += ";"
                        full_polyline += bus_polyline

            # 地铁段
            railway = segment.get("railway")
            if railway:
                rail_name = railway.get("name", "地铁")
                rail_polyline = _parse_string(railway.get("polyline"))
                steps.append(RouteStep(
                    instruction=f"乘坐 {rail_name}",
                    road=rail_name,
                    distance=_parse_distance(railway.get("distance")) or 0,
                    duration=_parse_distance(railway.get("duration")) or 0,
                    polyline=rail_polyline,
                ))
                if rail_polyline:
                    if full_polyline:
                        full_polyline += ";"
                    full_polyline += rail_polyline

        return RouteResult(
            origin=origin,
            destination=destination,
            distance=total_distance,
            duration=total_duration,
            steps=steps,
            polyline=full_polyline,
        )
