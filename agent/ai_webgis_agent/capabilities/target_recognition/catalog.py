"""Trusted raster catalog for the target-recognition demo."""

import os
from dataclasses import dataclass
from pathlib import Path

from ai_webgis_agent.schemas import MapBounds


class TrustedImageryCatalogError(ValueError):
    """Raised when a requested imagery id is not trusted."""


@dataclass(frozen=True)
class TrustedImageryCatalogEntry:
    imagery_id: str
    raster_path: Path
    bands: tuple[str, ...]
    resolution_m: float
    supported_tasks: tuple[str, ...]
    bounds: MapBounds
    crs: str
    pixel_dimensions: tuple[int, int] | None = None


def _backend_root() -> Path:
    from ai_webgis_agent.lib.paths import backend_root
    return backend_root()


IMAGERY_DATA_DIR = _backend_root() / "data" / "imagery"

TRUSTED_IMAGERY_CATALOG: dict[str, TrustedImageryCatalogEntry] = {
    "whu_building_test": TrustedImageryCatalogEntry(
        imagery_id="whu_building_test",
        raster_path=IMAGERY_DATA_DIR / "whu_building_test.tif",
        bands=("red", "green", "blue"),
        resolution_m=0.075,
        supported_tasks=("target_extract_buildings", "target_describe_view"),
        bounds=MapBounds(
            west=172.612154718029,
            south=-43.50089408037,
            east=172.617115753426,
            north=-43.499018279236,
        ),
        crs="EPSG:2193",
        pixel_dimensions=(5335, 2753),
    ),
    "naip_water_test": TrustedImageryCatalogEntry(
        imagery_id="naip_water_test",
        raster_path=IMAGERY_DATA_DIR / "naip_water_test.tif",
        bands=("red", "green", "blue", "nir"),
        resolution_m=1.0,
        supported_tasks=("target_segment_water", "target_describe_view"),
        bounds=MapBounds(
            west=-99.129324740426,
            south=46.997100556,
            east=-99.058266776161,
            north=47.065368794547,
        ),
        crs="EPSG:26914",
    ),
}


def get_trusted_imagery(imagery_id: str) -> TrustedImageryCatalogEntry:
    try:
        return TRUSTED_IMAGERY_CATALOG[imagery_id]
    except KeyError as exc:
        raise TrustedImageryCatalogError(f"Unknown trusted imagery id: {imagery_id}") from exc


def list_trusted_imagery() -> list[TrustedImageryCatalogEntry]:
    return list(TRUSTED_IMAGERY_CATALOG.values())
