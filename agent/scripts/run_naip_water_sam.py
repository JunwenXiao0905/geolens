"""Run SAM-based NAIP water segmentation from a trusted raster ROI."""

from __future__ import annotations

import argparse
import importlib
import importlib.util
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
    parser.add_argument("--weights", required=True)
    parser.add_argument("--model-type", default="vit_h")
    parser.add_argument("--device", default="")
    parser.add_argument("--water-ndwi-threshold", type=float, default=0.08)
    parser.add_argument("--min-water-fraction", type=float, default=0.2)
    parser.add_argument("--min-area-pixels", type=int, default=64)
    return parser.parse_args()


def emit_progress(stage: str, status: str, detail: str, **metrics: object) -> None:
    payload = {"stage": stage, "status": status, "detail": detail}
    if metrics:
        payload["metrics"] = metrics
    print("TARGET_RECOGNITION_PROGRESS " + json.dumps(payload, ensure_ascii=False), flush=True)


def configure_geospatial_runtime() -> None:
    rasterio_spec = importlib.util.find_spec("rasterio")
    rasterio_dir = (
        Path(rasterio_spec.origin).parent
        if rasterio_spec is not None and rasterio_spec.origin
        else Path(sys.prefix) / "Lib" / "site-packages" / "rasterio"
    )
    proj_dir = rasterio_dir / "proj_data"
    gdal_dir = rasterio_dir / "gdal_data"
    if proj_dir.exists():
        os.environ["PROJ_LIB"] = str(proj_dir)
        os.environ["PROJ_DATA"] = str(proj_dir)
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


def crop_roi(input_path: Path, output_path: Path, bounds: Iterable[float]) -> tuple[Path, object, object, dict[str, object]]:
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
        roi_path.parent.mkdir(parents=True, exist_ok=True)
        with rasterio.open(roi_path, "w", **profile) as dst:
            dst.write(data)
        return roi_path, src.crs, profile["transform"], {
            "roi_path": roi_path.name,
            "roi_width": roi_width,
            "roi_height": roi_height,
            "roi_pixel_count": roi_width * roi_height,
        }


def _normalize_rgb(data: object) -> object:
    numpy = importlib.import_module("numpy")
    array = numpy.asarray(data)
    if array.ndim != 3 or array.shape[0] < 3:
        raise RuntimeError("SAM water segmentation requires at least three raster bands")
    rgb = array[:3].astype("float32")
    output = []
    for band in rgb:
        valid = band[numpy.isfinite(band)]
        if valid.size == 0:
            output.append(numpy.zeros_like(band, dtype="uint8"))
            continue
        low, high = numpy.percentile(valid, [2, 98])
        if high <= low:
            high = low + 1
        scaled = numpy.clip((band - low) * 255.0 / (high - low), 0, 255).astype("uint8")
        output.append(scaled)
    return numpy.dstack(output)


def _water_mask_from_sam(data: object, *, weights: Path, model_type: str, device: str, ndwi_threshold: float, min_water_fraction: float, min_area_pixels: int) -> object:
    numpy = importlib.import_module("numpy")
    torch = importlib.import_module("torch")
    segment_anything = importlib.import_module("segment_anything")

    array = numpy.asarray(data)
    if array.shape[0] < 4:
        raise RuntimeError("NAIP water segmentation requires RGB+NIR bands")
    image = _normalize_rgb(array)
    green = array[1].astype("float32")
    nir = array[3].astype("float32")
    ndwi = (green - nir) / (green + nir + 1e-6)
    spectral_water = ndwi >= ndwi_threshold

    model = segment_anything.sam_model_registry[model_type](checkpoint=str(weights))
    if device:
        model.to(device=device)
    elif getattr(torch, "cuda", None) and torch.cuda.is_available():
        model.to(device="cuda")
    mask_generator = segment_anything.SamAutomaticMaskGenerator(model)

    masks = mask_generator.generate(image)
    combined = numpy.zeros(spectral_water.shape, dtype=bool)
    kept = 0
    for item in masks:
        segmentation = numpy.asarray(item.get("segmentation"), dtype=bool)
        if segmentation.shape != spectral_water.shape:
            continue
        area = int(segmentation.sum())
        if area < min_area_pixels:
            continue
        water_fraction = float((segmentation & spectral_water).sum()) / max(area, 1)
        if water_fraction >= min_water_fraction:
            combined |= segmentation
            kept += 1
    if kept == 0:
        combined = spectral_water
    return combined


def vectorize_mask(mask: object, output_path: Path, source_crs: object, transform: object, metadata: dict[str, object]) -> int:
    rasterio_features = importlib.import_module("rasterio.features")
    warp = importlib.import_module("rasterio.warp")
    numpy = importlib.import_module("numpy")

    mask_array = numpy.asarray(mask).astype("uint8")
    output_features = []
    for geometry, value in rasterio_features.shapes(mask_array, mask=mask_array > 0, transform=transform):
        if value <= 0:
            continue
        geometry_wgs84 = geometry
        if str(source_crs).upper() not in {"EPSG:4326", "OGC:CRS84"}:
            geometry_wgs84 = warp.transform_geom(source_crs, "EPSG:4326", geometry)
        output_features.append(
            {
                "type": "Feature",
                "properties": {
                    "source": "sam-real-water",
                    "source_model": metadata["model_type"],
                    "source_raster": metadata["source_raster"],
                },
                "geometry": geometry_wgs84,
            }
        )

    if not output_features:
        raise RuntimeError("SAM water output is empty")
    output_path.write_text(
        json.dumps({"type": "FeatureCollection", "features": output_features}, ensure_ascii=False),
        encoding="utf-8",
    )
    return len(output_features)


def main() -> int:
    configure_geospatial_runtime()
    args = parse_args()
    input_path = Path(args.input)
    output_path = Path(args.output)
    weights = Path(args.weights)
    if not input_path.exists():
        raise FileNotFoundError(f"Input GeoTIFF not found: {input_path}")
    if not weights.exists():
        raise FileNotFoundError(f"SAM weights not found: {weights}")
    bounds = parse_bounds(args.bounds)
    metadata_path = output_path.with_suffix(".metadata.json")

    emit_progress("roi", "pending", "Cropping NAIP water ROI")
    roi_path, roi_crs, roi_transform, roi_metadata = crop_roi(input_path, output_path, bounds)
    emit_progress("roi", "success", "NAIP water ROI ready", **roi_metadata)

    rasterio = importlib.import_module("rasterio")
    with rasterio.open(roi_path) as src:
        roi_data = src.read()

    emit_progress("inference", "pending", "Running SAM water segmentation")
    mask = _water_mask_from_sam(
        roi_data,
        weights=weights,
        model_type=args.model_type,
        device=args.device,
        ndwi_threshold=args.water_ndwi_threshold,
        min_water_fraction=args.min_water_fraction,
        min_area_pixels=args.min_area_pixels,
    )
    emit_progress("inference", "success", "SAM water mask generated")

    metadata = {
        **roi_metadata,
        "mask_path": output_path.with_suffix(".mask.tif").name,
        "output_path": output_path.name,
        "source_bounds": list(bounds),
        "source_raster": input_path.name,
        "model_type": args.model_type,
    }
    emit_progress("vectorize", "pending", "Vectorizing SAM water mask")
    feature_count = vectorize_mask(mask, output_path, roi_crs, roi_transform, metadata)
    metadata["feature_count"] = feature_count
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    emit_progress("vectorize", "success", "SAM water GeoJSON generated", feature_count=feature_count)
    emit_progress("complete", "success", "SAM water segmentation complete", feature_count=feature_count)
    print("TARGET_RECOGNITION_RESULT " + json.dumps(metadata, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        emit_progress("failed", "error", str(exc))
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
