"""Run real GeoAI WHU building extraction.

This script intentionally lives outside the FastAPI process so the runtime can
use a Python version and native geospatial stack that fit GeoAI/Torch.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
from pathlib import Path
import sys
from typing import Iterable


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--bounds", required=True, help="WGS84 bounds: west,south,east,north")
    parser.add_argument("--model-repo", required=True)
    parser.add_argument("--window-size", type=int, default=512)
    parser.add_argument("--overlap", type=int, default=256)
    parser.add_argument("--batch-size", type=int, default=4)
    parser.add_argument("--min-area-square-meters", type=float, default=2.0)
    return parser.parse_args()


def emit_progress(stage: str, status: str, detail: str, **metrics: object) -> None:
    payload = {
        "stage": stage,
        "status": status,
        "detail": detail,
    }
    if metrics:
        payload["metrics"] = metrics
    print("TARGET_RECOGNITION_PROGRESS " + json.dumps(payload, ensure_ascii=False), flush=True)


def configure_geospatial_runtime() -> None:
    site_packages = Path(sys.prefix) / "Lib" / "site-packages"
    proj_dir = site_packages / "rasterio" / "proj_data"
    gdal_dir = site_packages / "rasterio" / "gdal_data"
    if proj_dir.exists():
        os.environ["PROJ_LIB"] = str(proj_dir)
    if gdal_dir.exists():
        os.environ["GDAL_DATA"] = str(gdal_dir)


def parse_bounds(value: str) -> tuple[float, float, float, float]:
    parts = [float(part.strip()) for part in value.split(",")]
    if len(parts) != 4:
        raise ValueError("--bounds must contain west,south,east,north")
    west, south, east, north = parts
    if not west < east or not south < north:
        raise ValueError("--bounds must define a non-empty rectangle")
    return west, south, east, north


def crop_roi(input_path: Path, output_path: Path, bounds: Iterable[float]) -> tuple[Path, object, dict[str, object]]:
    rasterio = importlib.import_module("rasterio")
    windows = importlib.import_module("rasterio.windows")
    warp = importlib.import_module("rasterio.warp")

    west, south, east, north = bounds
    roi_path = output_path.with_suffix(".roi.tif")
    with rasterio.open(input_path) as src:
        if src.crs is None:
            raise RuntimeError(f"Input GeoTIFF has no CRS: {input_path}")
        roi_bounds = warp.transform_bounds("EPSG:4326", src.crs, west, south, east, north, densify_pts=21)
        window = windows.from_bounds(*roi_bounds, transform=src.transform).round_offsets().round_lengths()
        window = window.intersection(windows.Window(0, 0, src.width, src.height))
        if window.width <= 0 or window.height <= 0:
            raise RuntimeError("Requested bounds do not intersect the input GeoTIFF")
        data = src.read(window=window)
        roi_width = int(window.width)
        roi_height = int(window.height)
        profile = src.profile.copy()
        profile.update(
            height=roi_height,
            width=roi_width,
            transform=windows.transform(window, src.transform),
        )
        with rasterio.open(roi_path, "w", **profile) as dst:
            dst.write(data)
        return roi_path, src.crs, {
            "roi_path": roi_path.name,
            "roi_width": roi_width,
            "roi_height": roi_height,
            "roi_pixel_count": roi_width * roi_height,
        }


def vectorize_mask_to_geojson(
    mask_path: Path,
    output_path: Path,
    source_crs: object,
    *,
    model_repo: str,
    source_raster: Path,
    bounds: tuple[float, float, float, float],
    min_area_square_meters: float,
) -> int:
    rasterio = importlib.import_module("rasterio")
    features = importlib.import_module("rasterio.features")
    warp = importlib.import_module("rasterio.warp")
    shapely_geometry = importlib.import_module("shapely.geometry")

    output_features = []
    with rasterio.open(mask_path) as src:
        mask = src.read(1)
        for geometry, value in features.shapes(mask, mask=mask > 0, transform=src.transform):
            if value <= 0:
                continue
            polygon = shapely_geometry.shape(geometry)
            if polygon.is_empty or not polygon.is_valid:
                continue
            if polygon.area < min_area_square_meters:
                continue
            geometry_wgs84 = geometry
            if str(source_crs).upper() not in {"EPSG:4326", "OGC:CRS84"}:
                geometry_wgs84 = warp.transform_geom(source_crs, "EPSG:4326", geometry)
            output_features.append(
                {
                    "type": "Feature",
                    "properties": {
                        "value": int(value),
                        "source_model": model_repo,
                        "source_raster": source_raster.name,
                        "source_bounds": ",".join(str(part) for part in bounds),
                    },
                    "geometry": geometry_wgs84,
                }
            )

    if not output_features:
        raise RuntimeError(f"GeoAI output is empty: {output_path}")
    output_path.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": output_features,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return len(output_features)


def main() -> int:
    configure_geospatial_runtime()
    args = parse_args()
    input_path = Path(args.input)
    output_path = Path(args.output)
    if not input_path.exists():
        raise FileNotFoundError(f"Input GeoTIFF not found: {input_path}")

    geoai = importlib.import_module("geoai")
    bounds = parse_bounds(args.bounds)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    mask_path = output_path.with_suffix(".mask.tif")
    metadata_path = output_path.with_suffix(".metadata.json")

    emit_progress("roi", "pending", "正在裁剪 WHU 影像 ROI")
    roi_path, roi_crs, roi_metadata = crop_roi(input_path, output_path, bounds)
    emit_progress("roi", "success", "WHU ROI 已准备", **roi_metadata)

    emit_progress("inference", "pending", "正在运行 GeoAI WHU 建筑物识别")
    geoai.timm_segmentation_from_hub(
        input_path=str(roi_path),
        output_path=str(mask_path),
        repo_id=args.model_repo,
        window_size=args.window_size,
        overlap=args.overlap,
        batch_size=args.batch_size,
    )
    if not mask_path.exists():
        raise RuntimeError(f"GeoAI did not create output mask: {mask_path}")
    emit_progress("inference", "success", "GeoAI 建筑物 mask 已生成", mask_path=mask_path.name)

    emit_progress("vectorize", "pending", "正在矢量化建筑物 mask")
    feature_count = vectorize_mask_to_geojson(
        mask_path,
        output_path,
        roi_crs,
        model_repo=args.model_repo,
        source_raster=input_path,
        bounds=bounds,
        min_area_square_meters=args.min_area_square_meters,
    )
    metadata = {
        **roi_metadata,
        "mask_path": mask_path.name,
        "output_path": output_path.name,
        "feature_count": feature_count,
        "source_bounds": list(bounds),
    }
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    emit_progress("vectorize", "success", "建筑物 GeoJSON 已生成", feature_count=feature_count)
    emit_progress("complete", "success", "WHU 建筑物识别完成", feature_count=feature_count)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        emit_progress("failed", "error", str(exc))
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
