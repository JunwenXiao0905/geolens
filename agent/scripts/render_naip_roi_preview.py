"""Render a trusted NAIP ROI preview for target-recognition models."""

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
    parser.add_argument("--max-dimension", type=int, default=512)
    parser.add_argument("--source-model", default="moondream")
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


def _normalize_rgb(data: object) -> object:
    numpy = importlib.import_module("numpy")
    array = numpy.asarray(data)
    if array.ndim != 3 or array.shape[0] < 3:
        raise RuntimeError("NAIP preview requires at least three raster bands")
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


def _resize(image: object, max_dimension: int) -> object:
    pil_image = importlib.import_module("PIL.Image")
    width, height = image.size
    max_dimension = max(1, max_dimension)
    scale = min(1.0, max_dimension / max(width, height, 1))
    if scale >= 1.0:
        return image
    resized = (max(1, int(round(width * scale))), max(1, int(round(height * scale))))
    resampling = getattr(pil_image, "Resampling", pil_image).BILINEAR
    return image.resize(resized, resampling)


def render_preview(input_path: Path, output_path: Path, bounds: Iterable[float], max_dimension: int) -> dict[str, object]:
    rasterio = importlib.import_module("rasterio")
    windows = importlib.import_module("rasterio.windows")
    warp = importlib.import_module("rasterio.warp")
    pil_image = importlib.import_module("PIL.Image")

    west, south, east, north = bounds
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

    rgb = _normalize_rgb(data)
    image = pil_image.fromarray(rgb, mode="RGB")
    image = _resize(image, max_dimension)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    image.save(output_path)
    return {
        "roi_path": output_path.name,
        "roi_width": roi_width,
        "roi_height": roi_height,
        "roi_pixel_count": roi_width * roi_height,
        "preview_width": image.size[0],
        "preview_height": image.size[1],
    }


def main() -> int:
    configure_geospatial_runtime()
    args = parse_args()
    input_path = Path(args.input)
    output_path = Path(args.output)
    if not input_path.exists():
        raise FileNotFoundError(f"Input GeoTIFF not found: {input_path}")
    bounds = parse_bounds(args.bounds)
    metadata_path = output_path.with_suffix(".metadata.json")

    emit_progress("preview", "pending", "Rendering NAIP ROI preview")
    metadata = render_preview(input_path, output_path, bounds, args.max_dimension)
    metadata.update(
        {
            "backendPreview": True,
            "sourceModel": args.source_model,
            "imageryId": "naip_water_test",
            "source_bounds": list(bounds),
            "preview": {
                "width": metadata["preview_width"],
                "height": metadata["preview_height"],
                "source": "trusted_naip_raster_roi",
            },
        }
    )
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    emit_progress("preview", "success", "NAIP ROI preview rendered", **metadata)
    print("TARGET_RECOGNITION_RESULT " + json.dumps(metadata, ensure_ascii=False), flush=True)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        emit_progress("failed", "error", str(exc))
        print(f"ERROR: {exc}", file=sys.stderr)
        raise SystemExit(1)
