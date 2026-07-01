"""Target-recognition runner boundary used by CoderAgent."""

from dataclasses import dataclass
import json
import logging
import math
from pathlib import Path
import os
import subprocess
from typing import Any, Callable

from geolens.lib import paths
from geolens.capabilities.target_recognition.catalog import get_trusted_imagery
from geolens.capabilities.target_recognition import outputs as target_outputs
from geolens.capabilities.target_recognition.outputs import (
    TargetRecognitionOutputError,
    validate_generated_geojson_output,
)
from geolens.model.llm import create_llm
from geolens.utils.message_filter import ToolStatus, build_tool_event

logger = logging.getLogger("geolens.target_recognition")


def _translate_to_chinese(text: str) -> str:
    """用 DeepSeek 把 moondream 的英文 summary 翻译成自然中文;翻译失败回退原文(不阻塞)。"""
    if not text or not text.strip():
        return text
    try:
        llm = create_llm("planner")
        response = llm.invoke(
            "把下面这段英文翻译成自然、流畅、准确的中文,直接输出译文,不要加任何解释或前后缀:\n\n"
            + text
        )
        content = getattr(response, "content", None)
        translated = (content if isinstance(content, str) else str(content or "")).strip()
        return translated or text
    except Exception:
        return text


class TargetRecognitionError(RuntimeError):
    """Raised for invalid target-recognition task inputs."""


@dataclass(frozen=True)
class TargetRecognitionRequest:
    task_type: str
    imagery_id: str
    raster_path: Path
    viewport: dict[str, float]
    coverage_bounds: dict[str, float]
    run_id: str
    model: str | None = None
    requested_output: str | None = None
    intent: str | None = None


@dataclass(frozen=True)
class TargetRecognitionRoi:
    bounds: dict[str, float]
    width: int
    height: int
    pixel_count: int


@dataclass(frozen=True)
class TargetRecognitionRunnerResult:
    success: bool
    error: str | None = None
    output_geojson_path: Path | None = None
    summary: str | None = None
    metrics: list[dict[str, str]] | None = None
    tool_events: list[dict[str, Any]] | None = None
    model_output: dict[str, Any] | None = None


TargetRecognitionRunner = Callable[[TargetRecognitionRequest], TargetRecognitionRunnerResult]
SamWaterModelRunner = Callable[[TargetRecognitionRequest, TargetRecognitionRoi, Path], TargetRecognitionRunnerResult]
MoondreamModelRunner = Callable[[TargetRecognitionRequest, TargetRecognitionRoi, Path, str], TargetRecognitionRunnerResult]
NaipPreviewRenderer = Callable[[TargetRecognitionRequest, TargetRecognitionRoi, Path], TargetRecognitionRunnerResult]

REQUIRED_GEOAI_PACKAGES = ("geoai", "rasterio", "shapely")
REQUIRED_SAM_WATER_PACKAGES = ("rasterio", "numpy", "torch", "segment_anything")
REQUIRED_NAIP_PREVIEW_PACKAGES = ("rasterio", "numpy", "PIL")
REQUIRED_MOONDREAM_PACKAGES = ("PIL", "moondream")
UNTRUSTED_MODEL_INPUT_KEYS = {
    "frontend_screenshot",
    "screenshot",
    "screenshot_url",
    "tile_url",
    "tile_urls",
    "stac_href",
    "asset_href",
    "input_path",
    "raster_path",
    "preview_path",
    "geojson",
    "geojson_path",
    "source_url",
    "model_output_path",
}
GEOMETRY_OUTPUT_TOKENS = (
    "layer",
    "geojson",
    "polygon",
    "polygons",
    "box",
    "boxes",
    "path",
    "paths",
    "图层",
    "矢量",
    "多边形",
    "框",
    "路径",
)


def _event(status: ToolStatus, detail: str, *, stage: str | None = None, metrics: dict[str, Any] | None = None) -> dict[str, Any]:
    event = build_tool_event(
        tool_type="target_recognition",
        status=status,
        detail=detail,
    )
    if stage:
        event["stage"] = stage
    if metrics:
        event["metrics"] = {str(key): str(value) for key, value in metrics.items()}
    return event


def _failure(error: str, events: list[dict[str, Any]] | None = None) -> TargetRecognitionRunnerResult:
    return TargetRecognitionRunnerResult(
        success=False,
        error=error,
        tool_events=(events or []) + [_event(ToolStatus.ERROR, error, stage="failed")],
    )


def _bounds_intersection(a: dict[str, float], b: dict[str, float]) -> dict[str, float] | None:
    bounds = {
        "west": max(float(a["west"]), float(b["west"])),
        "south": max(float(a["south"]), float(b["south"])),
        "east": min(float(a["east"]), float(b["east"])),
        "north": min(float(a["north"]), float(b["north"])),
    }
    if bounds["west"] >= bounds["east"] or bounds["south"] >= bounds["north"]:
        return None
    return bounds


def _area_sqkm(bounds: dict[str, float]) -> float:
    lat_mid = (bounds["south"] + bounds["north"]) / 2
    meters_per_degree_lat = 110_574
    meters_per_degree_lon = 111_320 * max(0.01, math.cos(math.radians(lat_mid)))
    width_m = abs(bounds["east"] - bounds["west"]) * meters_per_degree_lon
    height_m = abs(bounds["north"] - bounds["south"]) * meters_per_degree_lat
    return (width_m * height_m) / 1_000_000


def _prepare_naip_roi(request: TargetRecognitionRequest) -> TargetRecognitionRoi | TargetRecognitionRunnerResult:
    if request.imagery_id != "naip_water_test":
        return _failure("NAIP 水体 ROI 仅支持 trusted imagery naip_water_test。")
    bounds = _bounds_intersection(request.viewport, request.coverage_bounds)
    if bounds is None:
        return _failure(
            "当前视角不在 NAIP 水体 demo 覆盖范围内，请移动到已加载的 NAIP 覆盖面后重试。",
            [_event(ToolStatus.PENDING, "正在解析 NAIP 水体 ROI", stage="roi")],
        )

    imagery = get_trusted_imagery(request.imagery_id)
    coverage_width = request.coverage_bounds["east"] - request.coverage_bounds["west"]
    coverage_height = request.coverage_bounds["north"] - request.coverage_bounds["south"]
    if coverage_width <= 0 or coverage_height <= 0:
        return _failure("NAIP 水体覆盖范围无效，无法准备 ROI。")
    if imagery.pixel_dimensions:
        source_width, source_height = imagery.pixel_dimensions
    else:
        source_width = max(1, int(round((coverage_width * 111_320) / imagery.resolution_m)))
        source_height = max(1, int(round((coverage_height * 110_574) / imagery.resolution_m)))
    roi_width = max(1, int(round(source_width * ((bounds["east"] - bounds["west"]) / coverage_width))))
    roi_height = max(1, int(round(source_height * ((bounds["north"] - bounds["south"]) / coverage_height))))
    return TargetRecognitionRoi(
        bounds=bounds,
        width=roi_width,
        height=roi_height,
        pixel_count=roi_width * roi_height,
    )


def _enforce_sam_water_budget(roi: TargetRecognitionRoi) -> TargetRecognitionRunnerResult | None:
    max_pixels = int(os.getenv("GEOAI_MAX_ROI_PIXELS", "4194304"))
    max_sqkm = float(os.getenv("GEOAI_MAX_WATER_ROI_SQKM", "4"))
    roi_sqkm = _area_sqkm(roi.bounds)
    if roi.pixel_count <= max_pixels and roi_sqkm <= max_sqkm:
        return None
    error = (
        "当前视角覆盖的 NAIP 水体 ROI 过大，预计约 "
        f"{roi.pixel_count:,} 像素、{roi_sqkm:.2f} km²，超过同步 SAM 预算。"
        "请继续放大到较小水域后重试。"
    )
    return _failure(error, [_event(ToolStatus.PENDING, "正在检查 SAM 水体 ROI 大小", stage="preflight")])


def _generated_target_path(request: TargetRecognitionRequest, suffix: str) -> Path:
    output_dir = paths.generated_data_dir() / "target-recognition"
    output_dir.mkdir(parents=True, exist_ok=True)
    return output_dir / f"{_safe_id(request.run_id)}-{request.imagery_id}-{suffix}"


def _is_generated_output_path(path: Path) -> bool:
    try:
        path.resolve().relative_to(paths.generated_data_dir().resolve())
    except ValueError:
        return False
    return True


def _metadata_from_roi(request: TargetRecognitionRequest, roi: TargetRecognitionRoi, *, source_model: str) -> dict[str, Any]:
    return {
        "sourceModel": source_model,
        "targetClass": "water",
        "imageryId": request.imagery_id,
        "sourceViewport": dict(request.viewport),
        "sourceRoi": {
            "bounds": dict(roi.bounds),
            "width": roi.width,
            "height": roi.height,
            "pixelCount": roi.pixel_count,
            "areaSqKm": round(_area_sqkm(roi.bounds), 6),
        },
    }


def _write_sam_metadata(output_path: Path, request: TargetRecognitionRequest, roi: TargetRecognitionRoi) -> None:
    metadata = {
        **_metadata_from_roi(request, roi, source_model="sam"),
        "roi_width": roi.width,
        "roi_height": roi.height,
        "roi_pixel_count": roi.pixel_count,
        "source_bounds": [roi.bounds[key] for key in ("west", "south", "east", "north")],
    }
    output_path.with_suffix(".metadata.json").write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")


def _apply_sam_feature_provenance(output_path: Path, request: TargetRecognitionRequest, roi: TargetRecognitionRoi) -> None:
    payload = json.loads(output_path.read_text(encoding="utf-8-sig"))
    if not isinstance(payload, dict) or not isinstance(payload.get("features"), list):
        return
    provenance = _metadata_from_roi(request, roi, source_model="sam")
    for feature in payload["features"]:
        if not isinstance(feature, dict):
            continue
        properties = feature.get("properties")
        if not isinstance(properties, dict):
            properties = {}
        properties.update(provenance)
        feature["properties"] = properties
    output_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _feature_collection_from_sam_mask(mask: Any, roi: TargetRecognitionRoi) -> dict[str, Any]:
    if not isinstance(mask, list) or not mask:
        return {"type": "FeatureCollection", "features": []}
    rows = [row for row in mask if isinstance(row, list)]
    if not rows:
        return {"type": "FeatureCollection", "features": []}

    positive_cells: list[tuple[int, int]] = []
    for row_index, row in enumerate(rows):
        for col_index, value in enumerate(row):
            if bool(value):
                positive_cells.append((row_index, col_index))
    if not positive_cells:
        return {"type": "FeatureCollection", "features": []}

    row_count = len(rows)
    col_count = max(len(row) for row in rows)
    min_row = min(row for row, _col in positive_cells)
    max_row = max(row for row, _col in positive_cells)
    min_col = min(col for _row, col in positive_cells)
    max_col = max(col for _row, col in positive_cells)

    west = roi.bounds["west"] + ((roi.bounds["east"] - roi.bounds["west"]) * (min_col / col_count))
    east = roi.bounds["west"] + ((roi.bounds["east"] - roi.bounds["west"]) * ((max_col + 1) / col_count))
    north = roi.bounds["north"] - ((roi.bounds["north"] - roi.bounds["south"]) * (min_row / row_count))
    south = roi.bounds["north"] - ((roi.bounds["north"] - roi.bounds["south"]) * ((max_row + 1) / row_count))
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "properties": {"source": "sam-mask-postprocess"},
                "geometry": {
                    "type": "Polygon",
                    "coordinates": [[
                        [west, south],
                        [east, south],
                        [east, north],
                        [west, north],
                        [west, south],
                    ]],
                },
            }
        ],
    }


def _feature_collection_from_sam_model_output(model_output: dict[str, Any] | None, roi: TargetRecognitionRoi) -> dict[str, Any] | None:
    if not isinstance(model_output, dict):
        return None
    feature_collection = model_output.get("feature_collection")
    if isinstance(feature_collection, dict):
        return feature_collection
    features = model_output.get("features")
    if isinstance(features, list):
        return {"type": "FeatureCollection", "features": features}
    if "mask" in model_output:
        return _feature_collection_from_sam_mask(model_output.get("mask"), roi)
    return None


def _write_backend_geojson(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _preview_dimensions_from_roi(roi: TargetRecognitionRoi) -> tuple[int, int]:
    max_dimension = int(os.getenv("AI_WEBGIS_MOONDREAM_PREVIEW_MAX_DIMENSION", "512"))
    max_dimension = max(1, max_dimension)
    scale = min(1.0, max_dimension / max(roi.width, roi.height, 1))
    return max(1, int(round(roi.width * scale))), max(1, int(round(roi.height * scale)))


def _viewport_pixel_count(request: TargetRecognitionRequest) -> int | None:
    imagery = get_trusted_imagery(request.imagery_id)
    if imagery.pixel_dimensions is None:
        return None
    width, height = imagery.pixel_dimensions
    coverage_width = request.coverage_bounds["east"] - request.coverage_bounds["west"]
    coverage_height = request.coverage_bounds["north"] - request.coverage_bounds["south"]
    if coverage_width <= 0 or coverage_height <= 0:
        return None
    viewport_width = max(0.0, request.viewport["east"] - request.viewport["west"])
    viewport_height = max(0.0, request.viewport["north"] - request.viewport["south"])
    fraction = (viewport_width / coverage_width) * (viewport_height / coverage_height)
    return int(width * height * fraction)


def _enforce_sync_inference_budget(request: TargetRecognitionRequest) -> TargetRecognitionRunnerResult | None:
    if request.task_type != "target_extract_buildings":
        return None
    max_pixels = int(os.getenv("GEOAI_BUILDING_MAX_VIEWPORT_PIXELS", "5000000"))
    pixel_count = _viewport_pixel_count(request)
    if pixel_count is None or pixel_count <= max_pixels:
        return None
    error = (
            "当前视角覆盖的真实影像范围过大，预计约 "
            f"{pixel_count:,} 像素，超过同步识别预算 {max_pixels:,} 像素。"
            "请继续放大到具体街区或建筑群后重试。"
    )
    return _failure(error, [_event(ToolStatus.PENDING, "正在检查 WHU 识别 ROI 大小", stage="preflight")])


def _python_package_available(python_exe: Path, package: str, backend_root: Path) -> bool:
    try:
        completed = subprocess.run(
            [str(python_exe), "-c", f"import {package}"],
            cwd=str(backend_root),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return False
    return completed.returncode == 0


def _missing_python_packages(python_exe: Path, packages: tuple[str, ...], backend_root: Path) -> list[str]:
    return [
        package
        for package in packages
        if not _python_package_available(python_exe, package, backend_root)
    ]


def _preflight_geoai_environment(
    *,
    request: TargetRecognitionRequest,
    python_exe: Path,
    script_path: Path,
    backend_root: Path,
) -> TargetRecognitionRunnerResult | None:
    events = [_event(ToolStatus.PENDING, "正在检查 WHU GeoAI 运行环境", stage="preflight")]
    if not request.raster_path.exists():
        return _failure(
            f"目标识别影像文件不可用：{request.imagery_id}。请将 WHU GeoTIFF 放到 {request.raster_path}",
            events,
        )
    if not script_path.exists():
        return _failure(f"真实建筑识别脚本不可用：{script_path}", events)
    if not python_exe.exists():
        return _failure(
            f"真实建筑识别依赖不可用：未找到 GeoAI Python 环境 {python_exe}。"
            "请配置 AI_WEBGIS_GEOAI_PYTHON 或创建 .venvs/gpu（位于 backend 根目录）。",
            events,
        )
    missing_packages = [
        package
        for package in REQUIRED_GEOAI_PACKAGES
        if not _python_package_available(python_exe, package, backend_root)
    ]
    if missing_packages:
        return _failure(
            "真实建筑识别依赖不可用：GeoAI Python 环境缺少 "
            + ", ".join(missing_packages)
            + "。请在 AI_WEBGIS_GEOAI_PYTHON 指向的环境中安装 GeoAI/Torch/GIS 依赖。",
            events,
        )
    events.append(_event(ToolStatus.SUCCESS, "WHU GeoAI 运行环境检查通过", stage="preflight"))
    return TargetRecognitionRunnerResult(success=True, tool_events=events)


def _events_from_subprocess_output(output: str) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for line in output.splitlines():
        if not line.startswith("TARGET_RECOGNITION_PROGRESS "):
            continue
        payload_text = line.removeprefix("TARGET_RECOGNITION_PROGRESS ").strip()
        try:
            payload = json.loads(payload_text)
        except json.JSONDecodeError:
            continue
        status_text = str(payload.get("status") or "")
        status = {
            "pending": ToolStatus.PENDING,
            "success": ToolStatus.SUCCESS,
            "error": ToolStatus.ERROR,
        }.get(status_text)
        if status is None:
            continue
        events.append(
            _event(
                status,
                str(payload.get("detail") or payload.get("stage") or "目标识别进度更新"),
                stage=str(payload.get("stage") or ""),
                metrics=payload.get("metrics") if isinstance(payload.get("metrics"), dict) else None,
            )
        )
    return events


def _metadata_metrics(output_path: Path) -> list[dict[str, str]]:
    metadata_path = output_path.with_suffix(".metadata.json")
    if not metadata_path.exists():
        return []
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError):
        return []
    metrics = []
    for key, label in (
        ("roi_width", "ROI 宽度"),
        ("roi_height", "ROI 高度"),
        ("roi_pixel_count", "ROI 像素"),
        ("feature_count", "识别要素"),
    ):
        value = metadata.get(key)
        if value is not None:
            metrics.append({"label": label, "value": str(value)})
    return metrics


def _payload_metrics(payload: dict[str, Any]) -> list[dict[str, str]]:
    metrics = payload.get("metrics")
    if not isinstance(metrics, list):
        return []
    normalized = []
    for metric in metrics:
        if not isinstance(metric, dict):
            continue
        label = metric.get("label")
        value = metric.get("value")
        if label is None or value is None:
            continue
        normalized.append({"label": str(label), "value": str(value)})
    return normalized


def _subprocess_result_payload(output: str) -> dict[str, Any]:
    for line in output.splitlines():
        if not line.startswith("TARGET_RECOGNITION_RESULT "):
            continue
        payload_text = line.removeprefix("TARGET_RECOGNITION_RESULT ").strip()
        try:
            payload = json.loads(payload_text)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict):
            return payload
    return {}


def _bounds_arg(bounds: dict[str, float]) -> str:
    return ",".join(str(bounds[key]) for key in ("west", "south", "east", "north"))


def _backend_root() -> Path:
    from geolens.lib.paths import backend_root
    return backend_root()


def _venv_python(venv_name: str) -> Path:
    """Resolve a model venv's python (cross-platform). See paths.venv_python_exe."""
    from geolens.lib.paths import backend_root, venv_python_exe
    return venv_python_exe(backend_root() / ".venvs" / venv_name)


def _safe_id(value: str) -> str:
    cleaned = "".join(char.lower() if char.isalnum() else "-" for char in str(value))
    return "-".join(part for part in cleaned.split("-") if part)[:64] or "run"


def _geoai_runner(request: TargetRecognitionRequest) -> TargetRecognitionRunnerResult:
    if request.task_type == "target_describe_view":
        return TargetRecognitionRunnerResult(
            success=True,
            summary=f"当前视角位于真实影像 {request.imagery_id} 覆盖内，可用于目标识别。",
            metrics=[
                {"label": "影像", "value": request.imagery_id},
                {"label": "任务", "value": request.task_type},
            ],
        )

    if request.task_type != "target_extract_buildings" or request.imagery_id != "whu_building_test":
        return _unavailable_runner(request)

    budget_result = _enforce_sync_inference_budget(request)
    if budget_result is not None:
        return budget_result

    backend_root = _backend_root()
    default_python = _venv_python("gpu")
    python_exe = Path(os.getenv("AI_WEBGIS_GEOAI_PYTHON", str(default_python)))
    script_path = backend_root / "scripts" / "run_whu_building_geoai.py"
    preflight_result = _preflight_geoai_environment(
        request=request,
        python_exe=python_exe,
        script_path=script_path,
        backend_root=backend_root,
    )
    events = list(preflight_result.tool_events or []) if preflight_result else []
    if preflight_result and not preflight_result.success:
        return preflight_result

    output_dir = paths.generated_data_dir() / "target-recognition"
    output_dir.mkdir(parents=True, exist_ok=True)
    output_path = output_dir / f"{_safe_id(request.run_id)}-{request.imagery_id}-buildings.geojson"

    bounds_arg = ",".join(
        str(request.viewport[key])
        for key in ("west", "south", "east", "north")
    )
    command = [
        str(python_exe),
        str(script_path),
        "--input",
        str(request.raster_path),
        "--output",
        str(output_path),
        f"--bounds={bounds_arg}",
        "--model-repo",
        os.getenv("GEOAI_BUILDING_MODEL_REPO", "giswqs/whu-building-unetplusplus-efficientnet-b4"),
    ]
    events.append(_event(ToolStatus.PENDING, "正在启动 WHU 建筑物识别子进程", stage="inference"))
    try:
        completed = subprocess.run(
            command,
            cwd=str(backend_root),
            capture_output=True,
            text=True,
            timeout=float(os.getenv("GEOAI_BUILDING_TIMEOUT_SECONDS", "900")),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _failure("真实建筑识别超时。请缩小视角 ROI 或提高 GEOAI_BUILDING_TIMEOUT_SECONDS。", events)
    except OSError as exc:
        return _failure(f"真实建筑识别进程启动失败：{exc}", events)

    events.extend(_events_from_subprocess_output(completed.stdout or ""))
    events.extend(_events_from_subprocess_output(completed.stderr or ""))

    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        return _failure(f"真实建筑识别失败：{detail or f'exit code {completed.returncode}'}", events)

    events.append(_event(ToolStatus.SUCCESS, "WHU 建筑物识别子进程完成，正在校验输出", stage="validation"))
    return TargetRecognitionRunnerResult(
        success=True,
        output_geojson_path=output_path,
        metrics=_metadata_metrics(output_path),
        tool_events=events,
    )


def _default_sam_water_model_runner(
    request: TargetRecognitionRequest,
    roi: TargetRecognitionRoi,
    output_path: Path,
) -> TargetRecognitionRunnerResult:
    events = [_event(ToolStatus.PENDING, "正在检查 SAM 水体识别运行环境", stage="preflight")]
    backend_root = _backend_root()
    sam_python = os.getenv("AI_WEBGIS_SAM_PYTHON")
    sam_weights = os.getenv("AI_WEBGIS_SAM_WEIGHTS")
    sam_model_type = os.getenv("AI_WEBGIS_SAM_MODEL_TYPE", "vit_b")
    python_exe = Path(sam_python) if sam_python else _venv_python("gpu")
    script_path = backend_root / "scripts" / "run_naip_water_sam.py"
    if not request.raster_path.exists():
        return _failure(
            f"目标识别影像文件不可用：{request.imagery_id}。请确认后端 trusted imagery 目录中存在 {request.raster_path.name}",
            events,
        )
    if not script_path.exists():
        return _failure(f"SAM 水体识别脚本不可用：{script_path}", events)
    if not python_exe.exists():
        return _failure(
            f"SAM 水体识别依赖不可用：未找到 SAM Python 环境 {python_exe}。"
            "请配置 AI_WEBGIS_SAM_PYTHON 指向本地 SAM 运行环境。",
            events,
        )
    if not sam_weights or not Path(sam_weights).exists():
        return _failure(
            "SAM 水体识别权重不可用：请配置 AI_WEBGIS_SAM_WEIGHTS 指向本地模型权重。",
            events,
        )
    missing_packages = _missing_python_packages(python_exe, REQUIRED_SAM_WATER_PACKAGES, backend_root)
    if missing_packages:
        return _failure(
            "SAM 水体识别依赖不可用：SAM Python 环境缺少 "
            + ", ".join(missing_packages)
            + "。请在 AI_WEBGIS_SAM_PYTHON 指向的环境中安装 rasterio/numpy/torch/segment-anything。",
            events,
        )
    events.append(_event(ToolStatus.SUCCESS, "SAM 水体识别运行环境检查通过", stage="preflight"))

    command = [
        str(python_exe),
        str(script_path),
        "--input",
        str(request.raster_path),
        "--output",
        str(output_path),
        f"--bounds={_bounds_arg(roi.bounds)}",
        "--weights",
        str(Path(sam_weights)),
        "--model-type",
        sam_model_type,
        "--water-ndwi-threshold",
        os.getenv("AI_WEBGIS_SAM_WATER_NDWI_THRESHOLD", "0.08"),
        "--min-water-fraction",
        os.getenv("AI_WEBGIS_SAM_MIN_WATER_FRACTION", "0.2"),
        "--min-area-pixels",
        os.getenv("AI_WEBGIS_SAM_MIN_AREA_PIXELS", "64"),
    ]
    sam_device = os.getenv("AI_WEBGIS_SAM_DEVICE")
    if sam_device:
        command.extend(["--device", sam_device])
    try:
        completed = subprocess.run(
            command,
            cwd=str(backend_root),
            capture_output=True,
            text=True,
            timeout=float(os.getenv("AI_WEBGIS_SAM_TIMEOUT_SECONDS", "900")),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _failure("真实 SAM 水体识别超时。请缩小视角 ROI 或提高 AI_WEBGIS_SAM_TIMEOUT_SECONDS。", events)
    except OSError as exc:
        return _failure(f"真实 SAM 水体识别进程启动失败：{exc}", events)

    events.extend(_events_from_subprocess_output(completed.stdout or ""))
    events.extend(_events_from_subprocess_output(completed.stderr or ""))
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        return _failure(f"真实 SAM 水体识别失败：{detail or f'exit code {completed.returncode}'}", events)
    if not output_path.exists():
        return _failure(f"真实 SAM 水体识别未生成输出 GeoJSON：{output_path}", events)
    payload = _subprocess_result_payload(completed.stdout or "")
    events.append(_event(ToolStatus.SUCCESS, "真实 SAM 水体识别子进程完成", stage="validation"))
    return TargetRecognitionRunnerResult(
        success=True,
        output_geojson_path=output_path,
        metrics=[
            *_metadata_metrics(output_path),
            {"label": "SAM 模型", "value": sam_model_type},
            *(_payload_metrics(payload)),
        ],
        tool_events=events,
    )


SAM_WATER_MODEL_RUNNER: SamWaterModelRunner = _default_sam_water_model_runner


def _sam_water_runner(request: TargetRecognitionRequest) -> TargetRecognitionRunnerResult:
    if request.imagery_id != "naip_water_test":
        return _unavailable_runner(request)
    events = [_event(ToolStatus.PENDING, "正在检查 SAM 水体识别请求", stage="preflight")]
    if not request.raster_path.exists():
        return _failure(
            f"目标识别影像文件不可用：{request.imagery_id}。请确认后端 trusted imagery 目录中存在 {request.raster_path.name}",
            events,
        )
    events.append(_event(ToolStatus.SUCCESS, "SAM 水体识别请求检查通过", stage="preflight"))
    events.append(_event(ToolStatus.PENDING, "正在准备 NAIP 水体 ROI", stage="roi"))
    roi_result = _prepare_naip_roi(request)
    if isinstance(roi_result, TargetRecognitionRunnerResult):
        return TargetRecognitionRunnerResult(
            success=False,
            error=roi_result.error,
            tool_events=events + (roi_result.tool_events or []),
        )
    roi = roi_result
    events.append(
        _event(
            ToolStatus.SUCCESS,
            "NAIP 水体 ROI 已准备",
            stage="roi",
            metrics={"roiPixels": roi.pixel_count, "roiAreaSqKm": f"{_area_sqkm(roi.bounds):.3f}"},
        )
    )
    budget_result = _enforce_sam_water_budget(roi)
    if budget_result is not None:
        return TargetRecognitionRunnerResult(
            success=False,
            error=budget_result.error,
            tool_events=events + (budget_result.tool_events or []),
        )

    output_path = _generated_target_path(request, "water.geojson")
    events.append(_event(ToolStatus.PENDING, "正在运行 SAM 水体识别", stage="inference"))
    result = SAM_WATER_MODEL_RUNNER(request, roi, output_path)
    model_events = result.tool_events or []
    if not result.success:
        return TargetRecognitionRunnerResult(
            success=False,
            error=result.error or "SAM 水体识别失败。",
            tool_events=events + model_events + [_event(ToolStatus.ERROR, result.error or "SAM 水体识别失败。", stage="failed")],
        )

    feature_collection = _feature_collection_from_sam_model_output(result.model_output, roi)
    if feature_collection is not None:
        try:
            _write_backend_geojson(output_path, feature_collection)
        except OSError as exc:
            return TargetRecognitionRunnerResult(
                success=False,
                error=f"SAM 水体 GeoJSON 后处理失败：{exc}",
                tool_events=events + model_events + [
                    _event(ToolStatus.ERROR, "SAM 水体 GeoJSON 后处理失败", stage="vectorize")
                ],
            )
        output_geojson_path = output_path
    elif result.output_geojson_path is not None:
        output_geojson_path = result.output_geojson_path
    else:
        output_geojson_path = output_path

    if not _is_generated_output_path(output_geojson_path):
        return TargetRecognitionRunnerResult(
            success=False,
            error="SAM 水体识别输出路径不在后端安全生成目录内，已拒绝生成图层。",
            tool_events=events + model_events + [
                _event(ToolStatus.ERROR, "SAM 水体输出路径不安全", stage="validation")
            ],
        )

    events.extend(model_events)
    events.append(_event(ToolStatus.SUCCESS, "SAM 水体识别完成，正在矢量化输出", stage="inference"))
    events.append(_event(ToolStatus.SUCCESS, "SAM 水体 GeoJSON 已生成", stage="vectorize"))
    try:
        _apply_sam_feature_provenance(output_geojson_path, request, roi)
        _write_sam_metadata(output_geojson_path, request, roi)
    except (OSError, json.JSONDecodeError):
        pass
    events.append(_event(ToolStatus.SUCCESS, "SAM 水体输出已写入安全生成目录", stage="validation"))
    metrics = [
        *(result.metrics or []),
        {"label": "模型", "value": "sam"},
        {"label": "ROI 像素", "value": str(roi.pixel_count)},
        {"label": "ROI 面积", "value": f"{_area_sqkm(roi.bounds):.3f} km²"},
    ]
    return TargetRecognitionRunnerResult(
        success=True,
        output_geojson_path=output_geojson_path,
        metrics=metrics,
        tool_events=events,
    )


def _contains_geometry_output_intent(request: TargetRecognitionRequest) -> bool:
    if request.requested_output == "layer":
        return True
    text = f"{request.intent or ''} {request.model or ''}".lower()
    return any(token in text for token in GEOMETRY_OUTPUT_TOKENS)


def _default_naip_preview_renderer(
    request: TargetRecognitionRequest,
    roi: TargetRecognitionRoi,
    preview_path: Path,
) -> TargetRecognitionRunnerResult:
    events = [_event(ToolStatus.PENDING, "正在检查 NAIP ROI 预览渲染环境", stage="preflight")]
    backend_root = _backend_root()
    preview_python = (
        os.getenv("AI_WEBGIS_NAIP_PREVIEW_PYTHON")
        or os.getenv("AI_WEBGIS_MOONDREAM_PYTHON")
        or os.getenv("AI_WEBGIS_SAM_PYTHON")
        or os.getenv("AI_WEBGIS_GEOAI_PYTHON")
    )
    python_exe = Path(preview_python) if preview_python else _venv_python("gpu")
    script_path = backend_root / "scripts" / "render_naip_roi_preview.py"
    if not request.raster_path.exists():
        return _failure(
            f"目标识别影像文件不可用：{request.imagery_id}。请确认后端 trusted imagery 目录中存在 {request.raster_path.name}",
            events,
        )
    if not script_path.exists():
        return _failure(f"NAIP ROI 预览渲染脚本不可用：{script_path}", events)
    if not python_exe.exists():
        return _failure(
            f"NAIP ROI 预览渲染依赖不可用：未找到 Python 环境 {python_exe}。"
            "请配置 AI_WEBGIS_NAIP_PREVIEW_PYTHON，或复用 AI_WEBGIS_MOONDREAM_PYTHON/AI_WEBGIS_SAM_PYTHON。",
            events,
        )
    missing_packages = _missing_python_packages(python_exe, REQUIRED_NAIP_PREVIEW_PACKAGES, backend_root)
    if missing_packages:
        return _failure(
            "NAIP ROI 预览渲染依赖不可用：Python 环境缺少 "
            + ", ".join(missing_packages)
            + "。请安装 rasterio/numpy/Pillow。",
            events,
        )

    preview_width, _preview_height = _preview_dimensions_from_roi(roi)
    command = [
        str(python_exe),
        str(script_path),
        "--input",
        str(request.raster_path),
        "--output",
        str(preview_path),
        f"--bounds={_bounds_arg(roi.bounds)}",
        "--max-dimension",
        str(preview_width),
        "--source-model",
        "moondream",
    ]
    try:
        completed = subprocess.run(
            command,
            cwd=str(backend_root),
            capture_output=True,
            text=True,
            timeout=float(os.getenv("AI_WEBGIS_NAIP_PREVIEW_TIMEOUT_SECONDS", "120")),
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _failure("NAIP ROI 预览渲染超时。请缩小视角 ROI 或提高 AI_WEBGIS_NAIP_PREVIEW_TIMEOUT_SECONDS。", events)
    except OSError as exc:
        return _failure(f"NAIP ROI 预览渲染进程启动失败：{exc}", events)

    events.extend(_events_from_subprocess_output(completed.stdout or ""))
    events.extend(_events_from_subprocess_output(completed.stderr or ""))
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        return _failure(f"NAIP ROI 预览渲染失败：{detail or f'exit code {completed.returncode}'}", events)
    if not preview_path.exists():
        return _failure(f"NAIP ROI 预览渲染未生成预览图：{preview_path}", events)
    payload = _subprocess_result_payload(completed.stdout or "")
    return TargetRecognitionRunnerResult(
        success=True,
        metrics=[
            {"label": "预览", "value": preview_path.name},
            *(_payload_metrics(payload)),
        ],
        tool_events=events,
        model_output={"preview_path": str(preview_path), "preview_metadata": payload},
    )


NAIP_PREVIEW_RENDERER: NaipPreviewRenderer = _default_naip_preview_renderer


def _write_moondream_preview(request: TargetRecognitionRequest, roi: TargetRecognitionRoi) -> TargetRecognitionRunnerResult:
    preview_path = _generated_target_path(request, "moondream-preview.png")
    result = NAIP_PREVIEW_RENDERER(request, roi, preview_path)
    if not result.success:
        return result
    metadata_path = preview_path.with_suffix(".metadata.json")
    metadata: dict[str, Any] = {}
    if metadata_path.exists():
        try:
            loaded_metadata = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            loaded_metadata = {}
        if isinstance(loaded_metadata, dict):
            metadata = loaded_metadata
    metadata.update(
        {
            **_metadata_from_roi(request, roi, source_model="moondream"),
            "backendPreview": True,
        }
    )
    preview = metadata.get("preview")
    if not isinstance(preview, dict):
        preview_width, preview_height = _preview_dimensions_from_roi(roi)
        metadata["preview"] = {
            "width": preview_width,
            "height": preview_height,
            "source": "trusted_naip_raster_roi",
        }
    else:
        preview["source"] = "trusted_naip_raster_roi"
    metadata_path.write_text(json.dumps(metadata, ensure_ascii=False), encoding="utf-8")
    metrics = list(result.metrics or [])
    metrics.extend([
        {"label": "预览来源", "value": "trusted_naip_raster_roi"},
        {"label": "预览路径", "value": preview_path.name},
    ])
    return TargetRecognitionRunnerResult(
        success=True,
        metrics=metrics,
        tool_events=result.tool_events or [],
        model_output={"preview_path": str(preview_path), "preview_metadata": metadata},
    )


def _moondream_prompt(request: TargetRecognitionRequest) -> str:
    intent = (request.intent or "").lower()
    if any(token in intent for token in ("qa", "检查", "确认", "是否", "water")):
        return "qa_water_presence"
    return "describe_current_naip_water_view"


def _default_moondream_model_runner(
    request: TargetRecognitionRequest,
    roi: TargetRecognitionRoi,
    preview_path: Path,
    prompt_id: str,
) -> TargetRecognitionRunnerResult:
    events = [_event(ToolStatus.PENDING, "正在检查 Moondream 运行环境", stage="preflight")]
    backend_root = _backend_root()
    moondream_python = os.getenv("AI_WEBGIS_MOONDREAM_PYTHON")
    moondream_model = os.getenv("AI_WEBGIS_MOONDREAM_MODEL")
    moondream_api_key = os.getenv("AI_WEBGIS_MOONDREAM_API_KEY") or os.getenv("MOONDREAM_API_KEY")
    python_exe = Path(moondream_python) if moondream_python else _venv_python("vlm")
    script_path = backend_root / "scripts" / "run_moondream_naip_qa.py"
    if not preview_path.exists():
        return _failure("Moondream 预览图不可用，无法执行当前视角描述。", events)
    if not script_path.exists():
        return _failure(f"Moondream QA 脚本不可用：{script_path}", events)
    if not python_exe.exists():
        return _failure(
            f"Moondream 描述依赖不可用：未找到 Moondream Python 环境 {python_exe}。"
            "请配置 AI_WEBGIS_MOONDREAM_PYTHON 指向本地运行环境。",
            events,
        )
    if not moondream_model:
        return _failure(
            "Moondream 模型不可用：请配置 AI_WEBGIS_MOONDREAM_MODEL 指向本地模型。",
            events,
        )
    # api_key optional: kestrel pulls base model weights from HuggingFace Hub
    # (no key). Only fine-tune adapters need moondream auth.
    missing_packages = _missing_python_packages(python_exe, REQUIRED_MOONDREAM_PACKAGES, backend_root)
    if missing_packages:
        return _failure(
            "Moondream 描述依赖不可用：Moondream Python 环境缺少 "
            + ", ".join(missing_packages)
            + "。请安装 moondream/Pillow。",
            events,
        )
    events.append(_event(ToolStatus.SUCCESS, "Moondream 运行环境检查通过", stage="preflight"))

    command = [
        str(python_exe),
        str(script_path),
        "--preview",
        str(preview_path),
        "--prompt-id",
        prompt_id,
        "--model",
        moondream_model,
    ]
    if os.getenv("AI_WEBGIS_MOONDREAM_LOCAL", "1") not in {"0", "false", "False"}:
        command.append("--local")
    process_env = os.environ.copy()
    if moondream_api_key:
        process_env["MOONDREAM_API_KEY"] = moondream_api_key
    try:
        completed = subprocess.run(
            command,
            cwd=str(backend_root),
            capture_output=True,
            text=True,
            timeout=float(os.getenv("AI_WEBGIS_MOONDREAM_TIMEOUT_SECONDS", "300")),
            check=False,
            env=process_env,
        )
    except subprocess.TimeoutExpired:
        return _failure("真实 Moondream QA 超时。请缩小预览 ROI 或提高 AI_WEBGIS_MOONDREAM_TIMEOUT_SECONDS。", events)
    except OSError as exc:
        return _failure(f"真实 Moondream QA 进程启动失败：{exc}", events)

    events.extend(_events_from_subprocess_output(completed.stdout or ""))
    events.extend(_events_from_subprocess_output(completed.stderr or ""))
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        return _failure(f"真实 Moondream QA 失败：{detail or f'exit code {completed.returncode}'}", events)
    payload = _subprocess_result_payload(completed.stdout or "")
    summary = payload.get("summary")
    if not isinstance(summary, str) or not summary.strip():
        return _failure("真实 Moondream QA 输出缺少 summary。", events)
    return TargetRecognitionRunnerResult(
        success=True,
        summary=summary.strip(),
        metrics=_payload_metrics(payload),
        tool_events=events,
        model_output=payload,
    )


MOONDREAM_MODEL_RUNNER: MoondreamModelRunner = _default_moondream_model_runner


def _moondream_runner(request: TargetRecognitionRequest) -> TargetRecognitionRunnerResult:
    if request.imagery_id != "naip_water_test":
        return _geoai_runner(request)
    preflight_events = [_event(ToolStatus.PENDING, "正在检查 Moondream NAIP 输入边界", stage="preflight")]
    if not request.raster_path.exists():
        return _failure(
            f"目标识别影像文件不可用：{request.imagery_id}。请确认后端 trusted imagery 目录中存在 {request.raster_path.name}",
            preflight_events,
        )
    if _contains_geometry_output_intent(request):
        summary = "Moondream 只能描述或 QA 当前 NAIP 水体视角，不能生成 GeoJSON、框选、多边形或地图图层。需要水体图层时请使用 SAM 水体分割。"
        return TargetRecognitionRunnerResult(
            success=True,
            summary=summary,
            metrics=[
                {"label": "影像", "value": request.imagery_id},
                {"label": "模型", "value": "moondream"},
                {"label": "结果", "value": "已拒绝生成图层"},
            ],
            tool_events=[
                *preflight_events,
                _event(ToolStatus.SUCCESS, "Moondream 图层生成请求已拒绝", stage="complete"),
            ],
        )

    events = preflight_events + [_event(ToolStatus.PENDING, "正在准备 Moondream NAIP 预览输入", stage="roi")]
    roi_result = _prepare_naip_roi(request)
    if isinstance(roi_result, TargetRecognitionRunnerResult):
        return TargetRecognitionRunnerResult(
            success=False,
            error=roi_result.error,
            tool_events=events + (roi_result.tool_events or []),
        )
    roi = roi_result
    preview_result = _write_moondream_preview(request, roi)
    if not preview_result.success:
        return TargetRecognitionRunnerResult(
            success=False,
            error=preview_result.error or "Moondream 预览图生成失败。",
            tool_events=events + (preview_result.tool_events or []),
        )
    preview_result_output = preview_result.model_output or {}
    preview_path_text = preview_result_output.get("preview_path")
    preview_path = Path(preview_path_text) if isinstance(preview_path_text, str) else _generated_target_path(request, "moondream-preview.png")
    prompt_id = _moondream_prompt(request)
    preview_metadata = preview_result_output.get("preview_metadata") if isinstance(preview_result_output, dict) else {}
    preview = preview_metadata.get("preview") if isinstance(preview_metadata, dict) else {}
    preview_size = (
        f"{preview.get('width')}x{preview.get('height')}"
        if isinstance(preview, dict) and preview.get("width") and preview.get("height")
        else f"{roi.width}x{roi.height}"
    )
    events.extend(preview_result.tool_events or [])
    events.append(
        _event(
            ToolStatus.SUCCESS,
            "Moondream 预览图已由后端生成",
            stage="preview",
            metrics={"preview": preview_path.name, "prompt": prompt_id},
        )
    )
    events.append(_event(ToolStatus.PENDING, "正在运行 Moondream 当前视角 QA", stage="inference"))
    result = MOONDREAM_MODEL_RUNNER(request, roi, preview_path, prompt_id)
    if not result.success:
        return TargetRecognitionRunnerResult(
            success=False,
            error=result.error or "Moondream 当前视角描述失败。",
            tool_events=events + (result.tool_events or []) + [
                _event(ToolStatus.ERROR, result.error or "Moondream 当前视角描述失败。", stage="failed")
            ],
        )
    summary = result.summary or "当前 NAIP 水体视角描述已生成。"
    metrics = [
        {"label": "影像", "value": request.imagery_id},
        {"label": "模型", "value": "moondream"},
        {"label": "预览尺寸", "value": preview_size},
        {"label": "QA", "value": prompt_id},
        *(preview_result.metrics or []),
        *(result.metrics or []),
    ]
    return TargetRecognitionRunnerResult(
        success=True,
        summary=summary,
        metrics=metrics,
        tool_events=events + (result.tool_events or []) + [
            _event(ToolStatus.SUCCESS, "Moondream 当前视角描述完成", stage="complete")
        ],
        model_output=result.model_output,
    )


def _description_runner(request: TargetRecognitionRequest) -> TargetRecognitionRunnerResult:
    if request.imagery_id == "naip_water_test" or request.model == "moondream":
        return _moondream_runner(request)
    return _geoai_runner(request)


def _unavailable_runner(request: TargetRecognitionRequest) -> TargetRecognitionRunnerResult:
    if not request.raster_path.exists():
        return _failure(
            f"目标识别影像文件不可用：{request.imagery_id}。请确认后端 trusted imagery 目录中存在 {request.raster_path.name}",
            [_event(ToolStatus.PENDING, "正在检查目标识别影像文件", stage="preflight")],
        )
    return _failure(
        f"目标识别模型运行器尚不可用：{request.task_type}",
        [_event(ToolStatus.PENDING, "正在检查目标识别模型运行器", stage="preflight")],
    )


TARGET_RECOGNITION_RUNNERS: dict[str, TargetRecognitionRunner] = {
    "target_extract_buildings": _geoai_runner,
    "target_segment_water": _sam_water_runner,
    "target_describe_view": _description_runner,
}


def _request_from_agent_input(agent_input: dict[str, Any], run_id: str | None) -> TargetRecognitionRequest:
    task_type = str(agent_input.get("task_type") or "")
    imagery_id = str(agent_input.get("imagery_id") or "")
    if task_type not in TARGET_RECOGNITION_RUNNERS:
        raise TargetRecognitionError(f"不支持的目标识别任务：{task_type}")
    imagery = get_trusted_imagery(imagery_id)
    if task_type not in imagery.supported_tasks:
        raise TargetRecognitionError(f"影像 {imagery_id} 不支持任务 {task_type}")
    viewport = agent_input.get("viewport")
    coverage_bounds = agent_input.get("coverage_bounds")
    if not isinstance(viewport, dict) or not isinstance(coverage_bounds, dict):
        raise TargetRecognitionError("目标识别缺少当前视角或覆盖范围")
    untrusted_inputs = [
        key for key in UNTRUSTED_MODEL_INPUT_KEYS
        if key in agent_input and agent_input.get(key) not in (None, "", [], {})
    ]
    if untrusted_inputs:
        raise TargetRecognitionError(
            "目标识别只接受后端 trusted imagery 与当前视角作为模型输入，已拒绝不可信输入："
            + ", ".join(sorted(untrusted_inputs))
        )
    return TargetRecognitionRequest(
        task_type=task_type,
        imagery_id=imagery.imagery_id,
        raster_path=imagery.raster_path,
        viewport=dict(viewport),
        coverage_bounds=dict(coverage_bounds),
        run_id=str(run_id or "coder"),
        model=str(agent_input.get("model") or "") or None,
        requested_output=str(agent_input.get("requested_output") or "") or None,
        intent=str(agent_input.get("intent") or "") or None,
    )


def _safe_layer_metadata(request: TargetRecognitionRequest, layer_slug: str, output_path: Path) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "resultKind": "generated_analysis",
        "datasetId": f"{request.imagery_id}_{layer_slug}",
        "imageryId": request.imagery_id,
        "generated": True,
    }
    if request.task_type != "target_segment_water" or request.imagery_id != "naip_water_test":
        return metadata
    metadata.update({
        "sourceModel": "sam",
        "targetClass": "water",
        "sourceViewport": dict(request.viewport),
    })
    metadata_path = output_path.with_suffix(".metadata.json")
    if metadata_path.exists():
        try:
            stored = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
        except (json.JSONDecodeError, OSError):
            stored = {}
        if isinstance(stored.get("sourceRoi"), dict):
            metadata["sourceRoi"] = stored["sourceRoi"]
    return metadata


def run_target_recognition(agent_input: dict[str, Any], run_id: str | None) -> dict[str, Any]:
    request = _request_from_agent_input(agent_input, run_id)
    logger.info(
        "target_recognition request: run=%s task=%s imagery=%s viewport=%s coverage=%s",
        run_id,
        request.task_type,
        request.imagery_id,
        request.viewport,
        request.coverage_bounds,
    )
    runner = TARGET_RECOGNITION_RUNNERS[request.task_type]
    result = runner(request)
    base_output: dict[str, Any] = {
        "task_type": request.task_type,
        "imagery_id": request.imagery_id,
        "input_viewport": request.viewport,
        "success": False,
        "error": None,
        "output_files": [],
        "output_layers": [],
        "tool_events": result.tool_events or [],
    }

    if not result.success:
        return {
            **base_output,
            "success": False,
            "error": result.error or "目标识别运行失败。",
            "controlled_failure": True,
        }

    if request.task_type == "target_describe_view":
        summary = result.summary or "当前视角描述已生成。"
        # moondream 用英文 prompt(描述准确),这里用 DeepSeek 翻译成中文给用户
        summary = _translate_to_chinese(summary)
        return {
            **base_output,
            "success": True,
            "error": None,
            "assistant_text": summary,
            "summary_action": {
                "type": "show_analysis_summary",
                "title": "当前视角描述",
                "summary": summary,
                "metrics": result.metrics or [
                    {"label": "影像", "value": request.imagery_id},
                    {"label": "任务", "value": request.task_type},
                ],
            },
        }

    if result.output_geojson_path is None:
        return {
            **base_output,
            "success": False,
            "error": "目标识别未返回生成 GeoJSON 文件。",
            "controlled_failure": True,
        }

    try:
        output = validate_generated_geojson_output(result.output_geojson_path)
    except TargetRecognitionOutputError as exc:
        validation_error = str(exc)
        return {
            **base_output,
            "success": False,
            "error": validation_error,
            "controlled_failure": True,
            "tool_events": (result.tool_events or []) + [
                _event(ToolStatus.ERROR, validation_error, stage="validation")
            ],
        }

    layer_slug = "buildings" if request.task_type == "target_extract_buildings" else "water"
    layer_name = "识别建筑物" if request.task_type == "target_extract_buildings" else "识别水体"
    completion_metrics = [
        *(result.metrics or []),
        {"label": "输出要素", "value": str(output.feature_count)},
    ]
    return {
        **base_output,
        "success": True,
        "error": None,
        "output_files": [output.source_url],
        "output_layers": [
            {
                "url": output.source_url,
                "layer_id": f"{request.imagery_id}-{layer_slug}",
                "layer_name": layer_name,
                "bounds": output.bounds.model_dump(),
                "source_metadata": _safe_layer_metadata(request, layer_slug, output.file_path),
                "style": {
                    "strokeColor": "#DC2626" if layer_slug == "buildings" else "#0369A1",
                    "fillColor": "#F97316" if layer_slug == "buildings" else "#38BDF8",
                    "strokeWidth": 2,
                    "fillOpacity": 0.32,
                },
            }
        ],
        "output_feature_count": output.feature_count,
        "metrics": completion_metrics,
        "tool_events": (result.tool_events or []) + [
            _event(
                ToolStatus.SUCCESS,
                f"{layer_name}完成，生成 {output.feature_count} 个要素。",
                stage="complete",
                metrics={metric["label"]: metric["value"] for metric in completion_metrics},
            )
        ],
    }
