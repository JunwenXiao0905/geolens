from typing import Any, Literal

from shapely.geometry import shape

from ai_webgis_agent.schemas import MapBounds

UploadedGeometryType = Literal["point", "line", "polygon", "mixed"]


class GeometryValidationError(ValueError):
    pass


def detect_geometry_category(features: list[dict[str, Any]]) -> UploadedGeometryType:
    """Detect geometry type category from GeoJSON features."""
    categories: set[UploadedGeometryType] = set()
    for feature in features:
        geometry = feature.get("geometry")
        if not geometry:
            continue
        geometry_type = str(geometry.get("type") or "")
        if geometry_type in {"Point", "MultiPoint"}:
            categories.add("point")
        elif geometry_type in {"LineString", "MultiLineString"}:
            categories.add("line")
        elif geometry_type in {"Polygon", "MultiPolygon"}:
            categories.add("polygon")
        else:
            raise GeometryValidationError(f"暂不支持的几何类型：{geometry_type or 'unknown'}")

    if not categories:
        raise GeometryValidationError("输入 GeoJSON 没有可分析的几何")
    if len(categories) > 1:
        return "mixed"
    return next(iter(categories))


def compute_feature_bounds(features: list[dict[str, Any]]) -> MapBounds:
    """Compute bounds from GeoJSON features."""
    west = south = float("inf")
    east = north = float("-inf")
    for feature in features:
        geometry = feature.get("geometry")
        if not geometry:
            continue
        minx, miny, maxx, maxy = shape(geometry).bounds
        west = min(west, minx)
        south = min(south, miny)
        east = max(east, maxx)
        north = max(north, maxy)

    if west == float("inf"):
        raise GeometryValidationError("输入 GeoJSON 没有可计算范围的几何")
    if west == east:
        west -= 0.0005
        east += 0.0005
    if south == north:
        south -= 0.0005
        north += 0.0005
    if west >= east or south >= north:
        raise GeometryValidationError("输入 GeoJSON 的范围无效")
    if west < -180 or east > 180 or south < -90 or north > 90:
        raise GeometryValidationError("输入 GeoJSON 坐标超出 WGS84 经纬度范围")
    return MapBounds(west=west, south=south, east=east, north=north)