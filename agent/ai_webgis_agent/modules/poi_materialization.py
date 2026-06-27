"""Helpers for turning Amap POI results into generated GeoJSON layers."""

import hashlib
import json
import math
import re

from ai_webgis_agent.modules.analysis.service import GENERATED_DATA_DIR, GENERATED_DATA_URL_PREFIX
from ai_webgis_agent.implementations import JsonDatasetInventoryRepository
from ai_webgis_agent.schemas import GeoJsonLayerStyle

GCJ_A = 6378245.0
GCJ_EE = 0.00669342162296594323


def _safe_slug(value: str, fallback: str = "poi") -> str:
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "-", value.strip().lower()).strip("-")
    return slug[:48] or fallback


def _is_in_china(lng: float, lat: float) -> bool:
    return 72.004 <= lng <= 137.8347 and 0.8293 <= lat <= 55.8271


def _transform_lat(lng: float, lat: float) -> float:
    ret = -100.0 + 2.0 * lng + 3.0 * lat + 0.2 * lat * lat + 0.1 * lng * lat + 0.2 * math.sqrt(abs(lng))
    ret += (20.0 * math.sin(6.0 * lng * math.pi) + 20.0 * math.sin(2.0 * lng * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(lat * math.pi) + 40.0 * math.sin(lat / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (160.0 * math.sin(lat / 12.0 * math.pi) + 320 * math.sin(lat * math.pi / 30.0)) * 2.0 / 3.0
    return ret


def _transform_lng(lng: float, lat: float) -> float:
    ret = 300.0 + lng + 2.0 * lat + 0.1 * lng * lng + 0.1 * lng * lat + 0.1 * math.sqrt(abs(lng))
    ret += (20.0 * math.sin(6.0 * lng * math.pi) + 20.0 * math.sin(2.0 * lng * math.pi)) * 2.0 / 3.0
    ret += (20.0 * math.sin(lng * math.pi) + 40.0 * math.sin(lng / 3.0 * math.pi)) * 2.0 / 3.0
    ret += (150.0 * math.sin(lng / 12.0 * math.pi) + 300.0 * math.sin(lng / 30.0 * math.pi)) * 2.0 / 3.0
    return ret


def gcj02_to_wgs84(lng: float, lat: float) -> tuple[float, float]:
    if not _is_in_china(lng, lat):
        return lng, lat

    d_lat = _transform_lat(lng - 105.0, lat - 35.0)
    d_lng = _transform_lng(lng - 105.0, lat - 35.0)
    rad_lat = lat / 180.0 * math.pi
    magic = math.sin(rad_lat)
    magic = 1 - GCJ_EE * magic * magic
    sqrt_magic = math.sqrt(magic)

    wgs_lat = lat - (d_lat * 180.0) / (GCJ_A * sqrt_magic * math.pi)
    wgs_lng = lng - (d_lng * 180.0) / (GCJ_A / sqrt_magic * math.cos(rad_lat) * math.pi)
    return wgs_lng, wgs_lat


def _parse_location(location: str | None) -> tuple[float, float] | None:
    if not location or "," not in location:
        return None
    lng_text, lat_text = location.split(",", 1)
    try:
        lng = float(lng_text)
        lat = float(lat_text)
    except ValueError:
        return None
    if not (-180 <= lng <= 180 and -90 <= lat <= 90):
        return None
    return lng, lat


def _bounds_for_points(points: list[tuple[float, float]]) -> dict[str, float] | None:
    if not points:
        return None
    lngs = [lng for lng, _ in points]
    lats = [lat for _, lat in points]
    return {
        "west": min(lngs),
        "south": min(lats),
        "east": max(lngs),
        "north": max(lats),
    }


def materialize_poi_search_result(result: dict) -> dict | None:
    """Write Amap POIs to a generated GeoJSON file and return layer metadata."""
    pois = result.get("pois", [])
    if not isinstance(pois, list) or not pois:
        return None

    features = []
    wgs_points = []
    for poi in pois:
        if not isinstance(poi, dict):
            continue
        parsed = _parse_location(poi.get("location"))
        if not parsed:
            continue
        gcj_lng, gcj_lat = parsed
        wgs_lng, wgs_lat = gcj02_to_wgs84(gcj_lng, gcj_lat)
        wgs_points.append((wgs_lng, wgs_lat))

        properties = {key: value for key, value in poi.items() if key != "location"}
        properties.update({
            "gcj02_location": poi.get("location"),
            "source": "amap",
            "coordSystem": "wgs84",
        })
        features.append({
            "type": "Feature",
            "properties": properties,
            "geometry": {
                "type": "Point",
                "coordinates": [round(wgs_lng, 6), round(wgs_lat, 6)],
            },
        })

    if not features:
        return None

    query = str(result.get("query") or "POI")
    hash_payload = {
        "query": query,
        "location": result.get("location"),
        "pois": [(poi.get("id"), poi.get("location")) for poi in pois if isinstance(poi, dict)],
    }
    digest = hashlib.sha1(
        json.dumps(hash_payload, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:12]
    file_name = f"amap-poi-{_safe_slug(query)}-{digest}.geojson"
    layer_id = f"amap-poi-{digest}"
    layer_name = f"{query} POI"

    payload = {
        "type": "FeatureCollection",
        "name": layer_name,
        "features": features,
    }
    GENERATED_DATA_DIR.mkdir(parents=True, exist_ok=True)
    file_path = GENERATED_DATA_DIR / file_name
    file_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    bounds = _bounds_for_points(wgs_points)
    source_url = f"{GENERATED_DATA_URL_PREFIX}/{file_name}"

    inventory = JsonDatasetInventoryRepository(GENERATED_DATA_DIR.parents[2])
    inventory.register_generated_dataset(
        dataset_id=f"amap_poi_{digest}",
        layer_id=layer_id,
        name=layer_name,
        source_url=source_url,
        geometry_type="point",
        feature_count=len(features),
        bounds=bounds,
        style=GeoJsonLayerStyle(
            strokeColor="#2563EB",
            fillColor="#F59E0B",
            strokeWidth=2,
            fillOpacity=0.9,
        ),
        aliases=(query, f"{query} POI", "amap poi"),
        provenance={
            "source": "amap",
            "query": query,
            "location": str(result.get("location") or ""),
        },
    )

    return {
        "dataset_id": f"amap_poi_{digest}",
        "layer_id": layer_id,
        "layer_name": layer_name,
        "source_url": source_url,
        "file_path": str(file_path),
        "feature_count": len(features),
        "bounds": bounds,
        "coordSystem": "wgs84",
    }
