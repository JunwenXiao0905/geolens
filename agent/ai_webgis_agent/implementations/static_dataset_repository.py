"""Static dataset repository with hardcoded catalog."""

import json
import os
from pathlib import Path
from typing import Any

from ai_webgis_agent.repositories import DatasetMetadata, DatasetRepository
from ai_webgis_agent.schemas import GeoJsonLayerStyle, MapBounds


class DatasetCatalogError(ValueError):
    """Error for unknown dataset."""
    pass


class DatasetValidationError(FileNotFoundError):
    """Error for invalid dataset file."""
    pass


from ai_webgis_agent.lib.paths import backend_root

# Backend root (Docker /app, or local agent/). Static demo GeoJSONs live under
# <backend_root>/public/data/ai-webgis-agent/.
REPO_ROOT = backend_root()


_HAIDIAN_BOUNDARY = DatasetMetadata(
    id="haidian_boundary",
    layer_id="haidian-boundary",
    name="北京市海淀区边界",
    description="北京市海淀区行政边界示例 GeoJSON。",
    geometry_type="polygon",
    source_url="/data/ai-webgis-agent/haidian-boundary.geojson",
    file_path=REPO_ROOT / "public" / "data" / "ai-webgis-agent" / "haidian-boundary.geojson",
    style=GeoJsonLayerStyle(
        strokeColor="#EF4444",
        fillColor="#F97316",
        strokeWidth=5,
        fillOpacity=0.35,
    ),
    bounds=MapBounds(
        west=116.0498046875,
        south=39.88671875,
        east=116.3955078125,
        north=40.1611328125,
    ),
    aliases=("加载海淀区边界", "海淀区边界", "haidian boundary"),
)

_HAIDIAN_SCHOOL_POI = DatasetMetadata(
    id="haidian_school_poi",
    layer_id="haidian-school-poi",
    name="北京市海淀区学校 POI",
    description="北京市海淀区学校点位示例 GeoJSON，来源于本地准备的 AMap POI 数据。",
    geometry_type="point",
    source_url="/data/ai-webgis-agent/haidian-schools-amap.geojson",
    file_path=REPO_ROOT / "public" / "data" / "ai-webgis-agent" / "haidian-schools-amap.geojson",
    style=GeoJsonLayerStyle(
        strokeColor="#2563EB",
        fillColor="#F59E0B",
        strokeWidth=2,
        fillOpacity=0.9,
    ),
    bounds=MapBounds(
        west=116.10745,
        south=39.895786,
        east=116.379128,
        north=40.13581,
    ),
    aliases=(
        "海淀学校",
        "海淀区学校",
        "海淀学校点位",
        "学校 POI",
        "haidian school poi",
        "haidian schools",
    ),
)

_WHU_BUILDING_COVERAGE = DatasetMetadata(
    id="whu_building_coverage",
    layer_id="whu-building-coverage",
    name="WHU 建筑物识别影像覆盖",
    description="WHU building demo raster coverage polygon for the target-recognition MVP.",
    geometry_type="polygon",
    source_url="/data/ai-webgis-agent/whu-building-coverage.geojson",
    file_path=REPO_ROOT / "public" / "data" / "ai-webgis-agent" / "whu-building-coverage.geojson",
    style=GeoJsonLayerStyle(
        strokeColor="#15803D",
        fillColor="#22C55E",
        strokeWidth=2,
        fillOpacity=0.22,
    ),
    bounds=MapBounds(
        west=172.612154718029,
        south=-43.50089408037,
        east=172.617115753426,
        north=-43.499018279236,
    ),
    aliases=(
        "WHU建筑影像",
        "WHU建筑物影像",
        "WHU building coverage",
        "WHU building imagery",
        "建筑物识别影像",
        "加载WHU建筑影像",
    ),
    feature_count=1,
    provenance={
        "source": "giswqs/geospatial WHU building sample",
        "result_kind": "imagery_coverage",
        "imagery_id": "whu_building_test",
        "resolution_m": 0.075,
        "bands": ["red", "green", "blue"],
        "supported_tasks": ["target_extract_buildings", "target_describe_view"],
    },
)

_NAIP_WATER_COVERAGE = DatasetMetadata(
    id="naip_water_coverage",
    layer_id="naip-water-coverage",
    name="NAIP 水体识别影像覆盖",
    description="NAIP water demo raster coverage polygon for the target-recognition MVP.",
    geometry_type="polygon",
    source_url="/data/ai-webgis-agent/naip-water-coverage.geojson",
    file_path=REPO_ROOT / "public" / "data" / "ai-webgis-agent" / "naip-water-coverage.geojson",
    style=GeoJsonLayerStyle(
        strokeColor="#0369A1",
        fillColor="#38BDF8",
        strokeWidth=2,
        fillOpacity=0.22,
    ),
    bounds=MapBounds(
        west=-99.129324740426,
        south=46.997100556,
        east=-99.058266776161,
        north=47.065368794547,
    ),
    aliases=(
        "NAIP水体影像",
        "NAIP water coverage",
        "NAIP water imagery",
        "水体识别影像",
        "加载NAIP水体影像",
    ),
    feature_count=1,
    provenance={
        "source": "giswqs/geospatial NAIP water sample",
        "result_kind": "imagery_coverage",
        "imagery_id": "naip_water_test",
        "resolution_m": 1.0,
        "bands": ["red", "green", "blue", "nir"],
        "supported_tasks": ["target_segment_water", "target_describe_view"],
    },
)


class StaticDatasetRepository(DatasetRepository):
    """Static implementation of DatasetRepository with hardcoded catalog."""

    def __init__(self) -> None:
        self._catalog = {
            "haidian_boundary": _HAIDIAN_BOUNDARY,
            "haidian_school_poi": _HAIDIAN_SCHOOL_POI,
            "whu_building_coverage": _WHU_BUILDING_COVERAGE,
            "naip_water_coverage": _NAIP_WATER_COVERAGE,
        }

    def get(self, dataset_id: str) -> DatasetMetadata:
        """Get dataset metadata by ID."""
        try:
            return self._catalog[dataset_id]
        except KeyError as exc:
            raise DatasetCatalogError(f"未知数据集：{dataset_id}") from exc

    def list(self) -> list[DatasetMetadata]:
        """List all datasets."""
        return list(self._catalog.values())

    def search(self, query: str) -> list[DatasetMetadata]:
        """Search datasets by name or aliases."""
        query_lower = query.lower()
        results = []
        for dataset in self._catalog.values():
            # Check name
            if query_lower in dataset.name.lower():
                results.append(dataset)
                continue
            # Check aliases
            for alias in dataset.aliases:
                if query_lower in alias.lower():
                    results.append(dataset)
                    break
        return results

    def validate_file(self, dataset: DatasetMetadata) -> None:
        """Validate that dataset file exists and is not empty."""
        if not dataset.file_path.exists():
            raise DatasetValidationError(f"数据集文件不存在：{dataset.file_path}")
        if dataset.file_path.stat().st_size == 0:
            raise DatasetValidationError(f"数据集文件为空：{dataset.file_path}")

    def get_features_as_geojson(self, dataset_id: str) -> dict[str, Any]:
        """Load dataset features as GeoJSON FeatureCollection dict."""
        dataset = self.get(dataset_id)
        self.validate_file(dataset)
        content = dataset.file_path.read_text(encoding="utf-8-sig")
        data = json.loads(content)
        if data.get("type") != "FeatureCollection":
            raise DatasetValidationError(f"数据集不是有效的 GeoJSON FeatureCollection：{dataset_id}")
        return data

    @property
    def catalog(self) -> dict[str, DatasetMetadata]:
        """Expose catalog for backward compatibility with selection.py."""
        return self._catalog
