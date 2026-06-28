import asyncio
import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path
import sys

import pytest

from ai_webgis_agent.agents.coder import coder_node
from ai_webgis_agent.agents.executor import build_map_action
from ai_webgis_agent.agents.manager import build_executor_input
from ai_webgis_agent.modules.target_recognition import outputs as target_outputs
from ai_webgis_agent.modules.target_recognition import service as target_service
from ai_webgis_agent.modules.target_recognition.catalog import (
    TRUSTED_IMAGERY_CATALOG,
    get_trusted_imagery,
)
from ai_webgis_agent.agents.reviewer.prompt import review_coder_result


@pytest.fixture(autouse=True)
def _bypass_summary_translation(monkeypatch):
    """Bypass the real DeepSeek translation (_translate_to_chinese) so these unit
    tests assert the runner's raw summary hermetically. Translation is a real
    runtime feature (moondream returns English; we translate to Chinese for the
    user), but it's network-dependent and non-deterministic — out of scope for
    runner-contract tests."""
    monkeypatch.setattr(target_service, "_translate_to_chinese", lambda text: text)


def _generated_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    generated_dir = tmp_path / "data" / "ai-webgis-agent" / "generated"
    generated_dir.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(target_outputs, "GENERATED_DATA_DIR", generated_dir)
    monkeypatch.setattr(target_outputs, "GENERATED_DATA_URL_PREFIX", "/data/ai-webgis-agent/generated")
    return generated_dir


def _write_feature_collection(path: Path, *, coordinates: list[list[list[float]]] | None = None) -> None:
    coords = coordinates or [
        [
            [172.613, -43.5005],
            [172.614, -43.5005],
            [172.614, -43.4998],
            [172.613, -43.4998],
            [172.613, -43.5005],
        ]
    ]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {"source": "mocked-target-runner"},
                        "geometry": {"type": "Polygon", "coordinates": coords},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )


def _agent_input(task_type: str, imagery_id: str) -> dict:
    imagery = get_trusted_imagery(imagery_id)
    bounds = imagery.bounds.model_dump()
    return {
        "task_type": task_type,
        "imagery_id": imagery_id,
        "coverage_bounds": bounds,
        "viewport": bounds,
    }


def _run_coder(task_type: str, imagery_id: str, tmp_path: Path) -> dict:
    return _run_coder_with_input(_agent_input(task_type, imagery_id), tmp_path, f"{imagery_id}-{task_type}")


def _run_coder_with_input(agent_input: dict, tmp_path: Path, run_id: str = "target-recognition-test") -> dict:
    update = asyncio.run(
        coder_node(
            {
                "run_id": run_id,
                "working_dir": str(tmp_path),
                "manager_output": {
                    "task_description": "执行目标识别",
                    "agent_input": agent_input,
                },
            }
        )
    )
    return update["agent_output"]


def _write_stub_geoai_environment(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "geoai.py").write_text(
        """
from pathlib import Path

def timm_segmentation_from_hub(input_path, output_path, repo_id, window_size, overlap, batch_size):
    Path(output_path).write_text("mask", encoding="utf-8")
""".strip(),
        encoding="utf-8",
    )
    rasterio_dir = root / "rasterio"
    rasterio_dir.mkdir()
    (rasterio_dir / "__init__.py").write_text(
        """
from pathlib import Path
from . import windows

uint8 = "uint8"

class FakeArray:
    def __gt__(self, other):
        return self

class FakeDataset:
    def __init__(self, path, mode="r", **profile):
        self.path = Path(path)
        self.mode = mode
        self.crs = profile.get("crs", "EPSG:4326")
        self.transform = profile.get("transform", "identity")
        self.width = int(profile.get("width", 100))
        self.height = int(profile.get("height", 80))
        self.profile = {
            "driver": "GTiff",
            "count": 3,
            "dtype": "uint8",
            "width": self.width,
            "height": self.height,
            "crs": self.crs,
            "transform": self.transform,
        }

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def read(self, *args, window=None, **kwargs):
        return FakeArray()

    def write(self, data):
        self.path.write_text("roi", encoding="utf-8")

def open(path, mode="r", **profile):
    return FakeDataset(path, mode, **profile)
""".strip(),
        encoding="utf-8",
    )
    (rasterio_dir / "windows.py").write_text(
        """
class Window:
    def __init__(self, col_off, row_off, width, height):
        self.col_off = col_off
        self.row_off = row_off
        self.width = width
        self.height = height

    def round_offsets(self):
        return self

    def round_lengths(self):
        self.width = int(self.width)
        self.height = int(self.height)
        return self

    def intersection(self, other):
        width = min(self.width, other.width)
        height = min(self.height, other.height)
        return Window(0, 0, width, height)

def from_bounds(west, south, east, north, transform=None):
    return Window(0, 0, 25, 20)

def transform(window, src_transform):
    return "roi-transform"
""".strip(),
        encoding="utf-8",
    )
    (rasterio_dir / "warp.py").write_text(
        """
def transform_bounds(src_crs, dst_crs, west, south, east, north, densify_pts=21):
    return west, south, east, north

def transform_geom(src_crs, dst_crs, geometry):
    return geometry
""".strip(),
        encoding="utf-8",
    )
    (rasterio_dir / "features.py").write_text(
        """
def shapes(source, mask=None, transform=None):
    yield (
        {
            "type": "Polygon",
            "coordinates": [[
                [0, 0],
                [10, 0],
                [10, 10],
                [0, 10],
                [0, 0],
            ]],
        },
        1,
    )
""".strip(),
        encoding="utf-8",
    )
    return root


def _small_naip_input(**extra: object) -> dict:
    imagery = get_trusted_imagery("naip_water_test")
    coverage_bounds = imagery.bounds.model_dump()
    viewport = {
        "west": -99.120,
        "south": 47.000,
        "east": -99.118,
        "north": 47.002,
    }
    return {
        "task_type": "target_segment_water",
        "imagery_id": "naip_water_test",
        "coverage_bounds": coverage_bounds,
        "viewport": viewport,
        **extra,
    }


def _water_naip_input(**extra: object) -> dict:
    return _small_naip_input(
        viewport={
            "west": -99.11974118454708,
            "south": 47.015648238269044,
            "east": -99.1134160326931,
            "north": 47.019974051918794,
        },
        **extra,
    )


def _existing_naip_raster(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    entry = get_trusted_imagery("naip_water_test")
    raster_path = tmp_path / "naip_water_test.tif"
    raster_path.write_bytes(b"stub-naip-raster")
    monkeypatch.setitem(TRUSTED_IMAGERY_CATALOG, "naip_water_test", replace(entry, raster_path=raster_path))
    return raster_path


def _target_request(agent_input: dict, run_id: str = "target-recognition-test") -> target_service.TargetRecognitionRequest:
    return target_service._request_from_agent_input(agent_input, run_id)


def _install_stub_moondream_preview_renderer(monkeypatch: pytest.MonkeyPatch) -> None:
    def stub_preview_renderer(request, roi, preview_path):
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        preview_path.write_bytes(b"trusted-naip-roi-preview")
        preview_metadata = {
            "sourceModel": "moondream",
            "imageryId": request.imagery_id,
            "backendPreview": True,
            "sourceRoi": {
                "bounds": roi.bounds,
                "width": roi.width,
                "height": roi.height,
                "pixelCount": roi.pixel_count,
            },
            "preview": {
                "width": 80,
                "height": 60,
                "source": "trusted_naip_raster_roi",
            },
        }
        preview_path.with_suffix(".metadata.json").write_text(json.dumps(preview_metadata), encoding="utf-8")
        return target_service.TargetRecognitionRunnerResult(
            success=True,
            model_output={"preview_path": str(preview_path), "preview_metadata": preview_metadata},
        )

    monkeypatch.setattr(target_service, "NAIP_PREVIEW_RENDERER", stub_preview_renderer)


def _progress_line(stage: str, status: str, detail: str, **metrics: object) -> str:
    payload = {"stage": stage, "status": status, "detail": detail}
    if metrics:
        payload["metrics"] = metrics
    return "TARGET_RECOGNITION_PROGRESS " + json.dumps(payload, ensure_ascii=False)


def _result_line(payload: dict[str, object]) -> str:
    return "TARGET_RECOGNITION_RESULT " + json.dumps(payload, ensure_ascii=False)


def _skip_unless_enabled(flag_name: str) -> None:
    if os.getenv(flag_name) != "1":
        pytest.skip(f"Set {flag_name}=1 to run this real-model smoke test.")


def _skip_unless_path_env(env_name: str) -> Path:
    value = os.getenv(env_name)
    if not value:
        pytest.skip(f"{env_name} is not configured.")
    path = Path(value)
    if not path.exists():
        pytest.skip(f"{env_name} does not exist: {path}")
    return path


def _skip_unless_env(env_name: str) -> str:
    value = os.getenv(env_name)
    if not value:
        pytest.skip(f"{env_name} is not configured.")
    return value


def _skip_unless_any_env(*env_names: str) -> str:
    for env_name in env_names:
        value = os.getenv(env_name)
        if value:
            return value
    pytest.skip("None of these environment variables are configured: " + ", ".join(env_names))


def _skip_unless_importable(python_exe: Path, packages: tuple[str, ...]) -> None:
    missing = []
    for package in packages:
        try:
            completed = subprocess.run(
                [str(python_exe), "-c", f"import {package}"],
                capture_output=True,
                text=True,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            pytest.skip(f"Cannot preflight {python_exe}: {exc}")
        if completed.returncode != 0:
            missing.append(package)
    if missing:
        pytest.skip(f"{python_exe} is missing packages: {', '.join(missing)}")


@pytest.mark.parametrize(
    ("task_type", "imagery_id", "file_name", "expected_layer_name"),
    [
        ("target_extract_buildings", "whu_building_test", "whu-buildings.geojson", "识别建筑物"),
        ("target_segment_water", "naip_water_test", "naip-water.geojson", "识别水体"),
    ],
)
def test_coder_target_layer_tasks_return_generated_geojson_actions(
    tmp_path,
    monkeypatch,
    task_type,
    imagery_id,
    file_name,
    expected_layer_name,
):
    output_path = _generated_dir(tmp_path, monkeypatch) / file_name
    if task_type == "target_segment_water":
        _write_feature_collection(
            output_path,
            coordinates=[
                [
                    [-99.12, 47.0],
                    [-99.11, 47.0],
                    [-99.11, 47.01],
                    [-99.12, 47.01],
                    [-99.12, 47.0],
                ]
            ],
        )
    else:
        _write_feature_collection(output_path)

    def mocked_runner(request):
        assert request.task_type == task_type
        assert request.imagery_id == imagery_id
        assert request.raster_path.name == f"{imagery_id}.tif"
        return target_service.TargetRecognitionRunnerResult(
            success=True,
            output_geojson_path=output_path,
        )

    monkeypatch.setitem(target_service.TARGET_RECOGNITION_RUNNERS, task_type, mocked_runner)

    output = _run_coder(task_type, imagery_id, tmp_path)

    assert output["success"] is True, output
    assert output["task_type"] == task_type
    assert output["imagery_id"] == imagery_id
    assert output["output_files"] == [f"/data/ai-webgis-agent/generated/{file_name}"]
    assert output["output_feature_count"] == 1
    assert review_coder_result(output) == "CONTINUE"

    layer = output["output_layers"][0]
    assert layer["layer_name"] == expected_layer_name
    assert layer["source_metadata"]["resultKind"] == "generated_analysis"
    assert layer["source_metadata"]["imageryId"] == imagery_id
    assert layer["bounds"]["west"] < layer["bounds"]["east"]

    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert [action["type"] for action in executor_input["actions"]] == ["load_geojson_layer"]
    assert executor_input["data_outputs"] == [{"type": "geojson", "url": output["output_files"][0]}]

    action_payload = build_map_action(executor_input["actions"][0]).model_dump()
    assert action_payload["type"] == "load_geojson_layer"
    assert action_payload["layerName"] == expected_layer_name
    assert action_payload["source"]["url"] == output["output_files"][0]
    assert action_payload["source"]["metadata"]["imageryId"] == imagery_id


@pytest.mark.parametrize(
    ("task_type", "imagery_id"),
    [
        ("target_extract_buildings", "whu_building_test"),
        ("target_segment_water", "naip_water_test"),
    ],
)
def test_coder_target_layer_tasks_fail_without_raster_or_model(tmp_path, monkeypatch, task_type, imagery_id):
    entry = get_trusted_imagery(imagery_id)
    monkeypatch.setitem(
        TRUSTED_IMAGERY_CATALOG,
        imagery_id,
        replace(entry, raster_path=tmp_path / f"missing-{imagery_id}.tif"),
    )
    monkeypatch.setitem(target_service.TARGET_RECOGNITION_RUNNERS, task_type, target_service._unavailable_runner)

    output = _run_coder(task_type, imagery_id, tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert output["output_files"] == []
    assert output["output_layers"] == []
    assert "影像文件不可用" in output["error"]
    assert review_coder_result(output) == "CONTINUE"

    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert executor_input["actions"] == []
    assert executor_input["data_outputs"] == []
    assert "影像文件不可用" in executor_input["message"]


def test_default_whu_building_runner_requires_real_geoai_environment(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    entry = get_trusted_imagery("whu_building_test")
    raster_path = tmp_path / "whu_building_test.tif"
    raster_path.write_bytes(b"real-raster-placeholder")
    monkeypatch.setitem(TRUSTED_IMAGERY_CATALOG, "whu_building_test", replace(entry, raster_path=raster_path))
    monkeypatch.setenv("AI_WEBGIS_GEOAI_PYTHON", str(tmp_path / "missing-python.exe"))
    monkeypatch.setenv("GEOAI_BUILDING_MAX_VIEWPORT_PIXELS", "20000000")

    output = _run_coder("target_extract_buildings", "whu_building_test", tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert output["output_files"] == []
    assert output["output_layers"] == []
    assert "GeoAI Python 环境" in output["error"]

    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert executor_input["actions"] == []
    assert executor_input["data_outputs"] == []


def test_whu_building_runner_rejects_full_coverage_before_starting_geoai(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    entry = get_trusted_imagery("whu_building_test")
    raster_path = tmp_path / "whu_building_test.tif"
    raster_path.write_bytes(b"real-raster-placeholder")
    monkeypatch.setitem(TRUSTED_IMAGERY_CATALOG, "whu_building_test", replace(entry, raster_path=raster_path))
    monkeypatch.setenv("AI_WEBGIS_GEOAI_PYTHON", str(tmp_path / "missing-python.exe"))
    monkeypatch.setenv("GEOAI_BUILDING_MAX_VIEWPORT_PIXELS", "5000000")

    output = _run_coder("target_extract_buildings", "whu_building_test", tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "范围过大" in output["error"]
    assert "请继续放大" in output["error"]
    assert "GeoAI Python 环境" not in output["error"]
    assert output["tool_events"][-1]["status"] == "error"


def test_default_whu_building_runner_reports_missing_geoai_packages(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    entry = get_trusted_imagery("whu_building_test")
    raster_path = tmp_path / "whu_building_test.tif"
    raster_path.write_bytes(b"real-raster-placeholder")
    monkeypatch.setitem(TRUSTED_IMAGERY_CATALOG, "whu_building_test", replace(entry, raster_path=raster_path))
    monkeypatch.setenv("AI_WEBGIS_GEOAI_PYTHON", sys.executable)
    monkeypatch.setenv("GEOAI_BUILDING_MAX_VIEWPORT_PIXELS", "20000000")

    output = _run_coder("target_extract_buildings", "whu_building_test", tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "缺少 geoai" in output["error"]
    assert output["output_layers"] == []
    assert any(event.get("stage") == "preflight" for event in output["tool_events"])


def test_whu_building_runner_stub_geoai_e2e_contract(tmp_path, monkeypatch):
    generated_dir = _generated_dir(tmp_path, monkeypatch)
    stub_dir = _write_stub_geoai_environment(tmp_path / "stub_geoai")
    entry = get_trusted_imagery("whu_building_test")
    raster_path = tmp_path / "whu_building_test.tif"
    raster_path.write_bytes(b"stub-raster")
    monkeypatch.setitem(TRUSTED_IMAGERY_CATALOG, "whu_building_test", replace(entry, raster_path=raster_path))
    monkeypatch.setenv("AI_WEBGIS_GEOAI_PYTHON", sys.executable)
    monkeypatch.setenv("GEOAI_BUILDING_MAX_VIEWPORT_PIXELS", "20000000")
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(stub_dir), os.environ.get("PYTHONPATH", "")]))

    output = _run_coder("target_extract_buildings", "whu_building_test", tmp_path)

    assert output["success"] is True, output
    assert output["output_feature_count"] == 1
    assert output["output_files"] == [
        "/data/ai-webgis-agent/generated/target-recognition/whu-building-test-target-extract-buildings-whu_building_test-buildings.geojson"
    ]
    output_path = generated_dir / "target-recognition" / "whu-building-test-target-extract-buildings-whu_building_test-buildings.geojson"
    metadata = json.loads(output_path.with_suffix(".metadata.json").read_text(encoding="utf-8"))
    assert metadata["roi_width"] == 25
    assert metadata["roi_height"] == 20
    assert metadata["roi_pixel_count"] == 500
    assert output_path.with_suffix(".roi.tif").exists()
    assert output_path.with_suffix(".mask.tif").exists()

    stages = [event.get("stage") for event in output["tool_events"]]
    assert "preflight" in stages
    assert "roi" in stages
    assert "inference" in stages
    assert "vectorize" in stages
    assert "validation" in stages
    assert output["tool_events"][-1]["stage"] == "complete"

    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert [action["type"] for action in executor_input["actions"]] == ["load_geojson_layer"]
    assert executor_input["data_outputs"] == [{"type": "geojson", "url": output["output_files"][0]}]
    assert "生成 1 个数据文件" in executor_input["message"]


def test_sam_water_runner_stub_e2e_contract(tmp_path, monkeypatch):
    generated_dir = _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)

    def stub_sam_runner(request, roi, output_path):
        assert request.task_type == "target_segment_water"
        assert request.imagery_id == "naip_water_test"
        assert request.model == "sam"
        assert output_path.is_relative_to(generated_dir)
        assert roi.pixel_count > 0
        _write_feature_collection(
            output_path,
            coordinates=[
                [
                    [roi.bounds["west"], roi.bounds["south"]],
                    [roi.bounds["east"], roi.bounds["south"]],
                    [roi.bounds["east"], roi.bounds["north"]],
                    [roi.bounds["west"], roi.bounds["north"]],
                    [roi.bounds["west"], roi.bounds["south"]],
                ]
            ],
        )
        return target_service.TargetRecognitionRunnerResult(
            success=True,
            output_geojson_path=output_path,
            metrics=[{"label": "stub", "value": "sam"}],
        )

    monkeypatch.setattr(target_service, "SAM_WATER_MODEL_RUNNER", stub_sam_runner)

    output = _run_coder_with_input(
        _small_naip_input(model="sam", requested_output="layer", intent="标注当前视角水体"),
        tmp_path,
        run_id="sam-water",
    )

    assert output["success"] is True, output
    assert output["output_feature_count"] == 1
    assert output["output_files"] == [
        "/data/ai-webgis-agent/generated/target-recognition/sam-water-naip_water_test-water.geojson"
    ]
    layer = output["output_layers"][0]
    assert layer["source_metadata"]["sourceModel"] == "sam"
    assert layer["source_metadata"]["targetClass"] == "water"
    assert layer["source_metadata"]["imageryId"] == "naip_water_test"
    assert layer["source_metadata"]["sourceViewport"] == _small_naip_input()["viewport"]
    assert layer["source_metadata"]["sourceRoi"]["pixelCount"] > 0

    output_path = generated_dir / "target-recognition" / "sam-water-naip_water_test-water.geojson"
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    properties = payload["features"][0]["properties"]
    assert properties["sourceModel"] == "sam"
    assert properties["targetClass"] == "water"
    assert properties["sourceRoi"]["pixelCount"] == layer["source_metadata"]["sourceRoi"]["pixelCount"]

    stages = [event.get("stage") for event in output["tool_events"]]
    assert "preflight" in stages
    assert "roi" in stages
    assert "inference" in stages
    assert "vectorize" in stages
    assert "validation" in stages
    assert output["tool_events"][-1]["stage"] == "complete"

    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert [action["type"] for action in executor_input["actions"]] == ["load_geojson_layer"]
    action_payload = build_map_action(executor_input["actions"][0]).model_dump()
    assert action_payload["source"]["metadata"]["sourceModel"] == "sam"
    assert action_payload["source"]["metadata"]["targetClass"] == "water"


def test_sam_water_runner_postprocesses_model_mask_to_backend_geojson(tmp_path, monkeypatch):
    generated_dir = _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)

    def stub_sam_mask_runner(_request, _roi, output_path):
        assert output_path.is_relative_to(generated_dir)
        assert not output_path.exists()
        return target_service.TargetRecognitionRunnerResult(
            success=True,
            model_output={
                "mask": [
                    [0, 1, 1],
                    [0, 1, 1],
                    [0, 0, 0],
                ]
            },
            metrics=[{"label": "mask", "value": "stub"}],
        )

    monkeypatch.setattr(target_service, "SAM_WATER_MODEL_RUNNER", stub_sam_mask_runner)

    output = _run_coder_with_input(
        _small_naip_input(model="sam", requested_output="layer", intent="分割当前视角水体"),
        tmp_path,
        run_id="sam-mask",
    )

    assert output["success"] is True, output
    assert output["output_feature_count"] == 1
    output_path = generated_dir / "target-recognition" / "sam-mask-naip_water_test-water.geojson"
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["features"][0]["properties"]["source"] == "sam-mask-postprocess"
    assert payload["features"][0]["properties"]["sourceModel"] == "sam"
    assert output["output_layers"][0]["source_metadata"]["sourceModel"] == "sam"


def test_sam_water_runner_rejects_model_output_path_outside_generated_dir(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    outside_path = tmp_path / "model-output.geojson"
    _write_feature_collection(outside_path)

    def stub_external_path_runner(_request, _roi, _output_path):
        return target_service.TargetRecognitionRunnerResult(success=True, output_geojson_path=outside_path)

    monkeypatch.setattr(target_service, "SAM_WATER_MODEL_RUNNER", stub_external_path_runner)

    output = _run_coder_with_input(_small_naip_input(model="sam", requested_output="layer"), tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "安全生成目录" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []
    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert executor_input["actions"] == []


def test_default_sam_water_runner_requires_configured_environment(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    monkeypatch.setenv("AI_WEBGIS_SAM_PYTHON", str(tmp_path / "missing-sam-python.exe"))
    monkeypatch.delenv("AI_WEBGIS_SAM_WEIGHTS", raising=False)

    output = _run_coder_with_input(_small_naip_input(), tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert output["output_files"] == []
    assert output["output_layers"] == []
    assert "AI_WEBGIS_SAM_PYTHON" in output["error"]
    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert executor_input["actions"] == []
    assert executor_input["data_outputs"] == []


@pytest.mark.parametrize(
    "agent_input",
    [
        _small_naip_input(model="sam", requested_output="layer", intent="分割当前视角水体"),
        _small_naip_input(
            task_type="target_describe_view",
            model="moondream",
            requested_output="summary",
            intent="检查当前水体识别视角",
        ),
    ],
)
def test_naip_missing_raster_returns_controlled_failure_before_model_preflight(tmp_path, monkeypatch, agent_input):
    _generated_dir(tmp_path, monkeypatch)
    entry = get_trusted_imagery("naip_water_test")
    monkeypatch.setitem(
        TRUSTED_IMAGERY_CATALOG,
        "naip_water_test",
        replace(entry, raster_path=tmp_path / "missing-naip-water.tif"),
    )

    def fail_if_called(*_args):
        raise AssertionError("Model runners must not run without trusted NAIP raster input")

    monkeypatch.setattr(target_service, "SAM_WATER_MODEL_RUNNER", fail_if_called)
    monkeypatch.setattr(target_service, "NAIP_PREVIEW_RENDERER", fail_if_called)
    monkeypatch.setattr(target_service, "MOONDREAM_MODEL_RUNNER", fail_if_called)

    output = _run_coder_with_input(agent_input, tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "影像文件不可用" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []


def test_present_naip_raster_allows_sam_and_moondream_preflight_to_continue(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    monkeypatch.setenv("AI_WEBGIS_SAM_PYTHON", str(tmp_path / "missing-sam-python.exe"))
    monkeypatch.delenv("AI_WEBGIS_SAM_WEIGHTS", raising=False)

    sam_output = _run_coder_with_input(_small_naip_input(model="sam", requested_output="layer"), tmp_path)

    assert sam_output["success"] is False
    assert "AI_WEBGIS_SAM_PYTHON" in sam_output["error"]
    assert "影像文件不可用" not in sam_output["error"]

    _install_stub_moondream_preview_renderer(monkeypatch)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_PYTHON", sys.executable)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_API_KEY", "test-api-key")
    monkeypatch.delenv("AI_WEBGIS_MOONDREAM_MODEL", raising=False)

    moondream_output = _run_coder_with_input(
        _small_naip_input(
            task_type="target_describe_view",
            model="moondream",
            requested_output="summary",
            intent="检查当前水体识别视角",
        ),
        tmp_path,
    )

    assert moondream_output["success"] is False
    assert "AI_WEBGIS_MOONDREAM_MODEL" in moondream_output["error"]
    assert "影像文件不可用" not in moondream_output["error"]


def test_default_sam_water_runner_invokes_backend_script_contract(tmp_path, monkeypatch):
    generated_dir = _generated_dir(tmp_path, monkeypatch)
    raster_path = _existing_naip_raster(tmp_path, monkeypatch)
    weights_path = tmp_path / "sam-vit-b.pth"
    weights_path.write_bytes(b"stub-sam-weights")
    monkeypatch.setenv("AI_WEBGIS_SAM_PYTHON", sys.executable)
    monkeypatch.setenv("AI_WEBGIS_SAM_WEIGHTS", str(weights_path))
    monkeypatch.setenv("AI_WEBGIS_SAM_MODEL_TYPE", "vit_b")
    monkeypatch.setenv("AI_WEBGIS_SAM_TIMEOUT_SECONDS", "30")

    captured_commands: list[list[str]] = []

    def fake_subprocess_run(command, **_kwargs):
        captured_commands.append([str(part) for part in command])
        if command[1] == "-c":
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        script_path = Path(command[1])
        assert script_path.name == "run_naip_water_sam.py"
        assert Path(command[command.index("--input") + 1]) == raster_path
        output_path = Path(command[command.index("--output") + 1])
        assert output_path.is_relative_to(generated_dir)
        assert "--bounds=-99.12,47.0,-99.118,47.002" in command
        assert Path(command[command.index("--weights") + 1]) == weights_path
        assert command[command.index("--model-type") + 1] == "vit_b"
        _write_feature_collection(
            output_path,
            coordinates=[
                [
                    [-99.12, 47.0],
                    [-99.118, 47.0],
                    [-99.118, 47.002],
                    [-99.12, 47.002],
                    [-99.12, 47.0],
                ]
            ],
        )
        output_path.with_suffix(".metadata.json").write_text(
            json.dumps(
                {
                    "roi_width": 40,
                    "roi_height": 30,
                    "roi_pixel_count": 1200,
                    "feature_count": 1,
                }
            ),
            encoding="utf-8",
        )
        stdout = "\n".join(
            [
                _progress_line("roi", "success", "NAIP water ROI ready", roi_pixel_count=1200),
                _progress_line("inference", "success", "SAM water mask generated"),
                _result_line(
                    {
                        "feature_count": 1,
                        "metrics": [
                            {"label": "script", "value": "sam"},
                            {"label": "feature_count", "value": "1"},
                        ],
                    }
                ),
            ]
        )
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(target_service.subprocess, "run", fake_subprocess_run)

    output = _run_coder_with_input(
        _small_naip_input(model="sam", requested_output="layer", intent="分割当前视角水体"),
        tmp_path,
        run_id="sam-default-contract",
    )

    assert output["success"] is True, output
    assert output["output_feature_count"] == 1
    assert output["output_layers"][0]["source_metadata"]["sourceModel"] == "sam"
    assert output["output_layers"][0]["source_metadata"]["targetClass"] == "water"
    assert output["output_layers"][0]["source_metadata"]["imageryId"] == "naip_water_test"
    assert output["output_files"] == [
        "/data/ai-webgis-agent/generated/target-recognition/sam-default-contract-naip_water_test-water.geojson"
    ]
    script_commands = [
        command for command in captured_commands if len(command) > 1 and command[1].endswith("run_naip_water_sam.py")
    ]
    assert len(script_commands) == 1
    assert [command[2] for command in captured_commands if len(command) > 2 and command[1] == "-c"] == [
        "import rasterio",
        "import numpy",
        "import torch",
        "import segment_anything",
    ]
    assert "roi" in [event.get("stage") for event in output["tool_events"]]
    assert "inference" in [event.get("stage") for event in output["tool_events"]]


def test_default_sam_water_runner_reports_missing_weights_config(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    monkeypatch.setenv("AI_WEBGIS_SAM_PYTHON", sys.executable)
    monkeypatch.delenv("AI_WEBGIS_SAM_WEIGHTS", raising=False)

    output = _run_coder_with_input(_small_naip_input(model="sam", requested_output="layer"), tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "AI_WEBGIS_SAM_WEIGHTS" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []


def test_default_sam_water_runner_reports_missing_packages(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    weights_path = tmp_path / "sam-vit-b.pth"
    weights_path.write_bytes(b"stub-sam-weights")
    monkeypatch.setenv("AI_WEBGIS_SAM_PYTHON", sys.executable)
    monkeypatch.setenv("AI_WEBGIS_SAM_WEIGHTS", str(weights_path))
    monkeypatch.setattr(target_service, "_missing_python_packages", lambda *_args, **_kwargs: ["segment_anything"])

    output = _run_coder_with_input(_small_naip_input(model="sam", requested_output="layer"), tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "缺少 segment_anything" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []


def test_default_sam_water_runner_handles_script_failure(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    weights_path = tmp_path / "sam-vit-b.pth"
    weights_path.write_bytes(b"stub-sam-weights")
    monkeypatch.setenv("AI_WEBGIS_SAM_PYTHON", sys.executable)
    monkeypatch.setenv("AI_WEBGIS_SAM_WEIGHTS", str(weights_path))

    def fake_subprocess_run(command, **_kwargs):
        if command[1] == "-c":
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        stdout = _progress_line("failed", "error", "SAM script failed")
        return subprocess.CompletedProcess(command, 2, stdout=stdout, stderr="SAM script failed")

    monkeypatch.setattr(target_service.subprocess, "run", fake_subprocess_run)

    output = _run_coder_with_input(_small_naip_input(model="sam", requested_output="layer"), tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "真实 SAM 水体识别失败" in output["error"]
    assert "SAM script failed" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []


def test_sam_water_runner_rejects_oversized_roi_before_model_runner(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    monkeypatch.setenv("GEOAI_MAX_ROI_PIXELS", "10")
    monkeypatch.setenv("GEOAI_MAX_WATER_ROI_SQKM", "0.0001")

    def fail_if_called(*_args):
        raise AssertionError("SAM model runner must not run for oversized ROI")

    monkeypatch.setattr(target_service, "SAM_WATER_MODEL_RUNNER", fail_if_called)

    output = _run_coder_with_input(_small_naip_input(), tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "ROI 过大" in output["error"]
    assert output["output_layers"] == []
    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert executor_input["actions"] == []


def test_sam_water_runner_fails_when_viewport_outside_naip_coverage(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)

    def fail_if_called(*_args):
        raise AssertionError("SAM model runner must not run outside trusted NAIP coverage")

    monkeypatch.setattr(target_service, "SAM_WATER_MODEL_RUNNER", fail_if_called)
    agent_input = _small_naip_input()
    agent_input["viewport"] = {"west": 0.0, "south": 0.0, "east": 1.0, "north": 1.0}

    output = _run_coder_with_input(agent_input, tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "覆盖范围" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []
    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert executor_input["actions"] == []


def test_sam_water_invalid_output_returns_controlled_failure_without_layer(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)

    def stub_empty_sam_runner(_request, _roi, output_path):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
        return target_service.TargetRecognitionRunnerResult(success=True, output_geojson_path=output_path)

    monkeypatch.setattr(target_service, "SAM_WATER_MODEL_RUNNER", stub_empty_sam_runner)

    output = _run_coder_with_input(_small_naip_input(model="sam", requested_output="layer"), tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "至少一个要素" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []
    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert executor_input["actions"] == []


def test_sam_water_invalid_geojson_returns_controlled_failure_without_layer(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)

    def stub_invalid_sam_runner(_request, _roi, output_path):
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text("{not-json", encoding="utf-8")
        return target_service.TargetRecognitionRunnerResult(success=True, output_geojson_path=output_path)

    monkeypatch.setattr(target_service, "SAM_WATER_MODEL_RUNNER", stub_invalid_sam_runner)

    output = _run_coder_with_input(_small_naip_input(model="sam", requested_output="layer"), tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "GeoJSON" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []
    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert executor_input["actions"] == []


def test_default_naip_preview_renderer_invokes_backend_script_contract(tmp_path, monkeypatch):
    generated_dir = _generated_dir(tmp_path, monkeypatch)
    raster_path = _existing_naip_raster(tmp_path, monkeypatch)
    monkeypatch.setenv("AI_WEBGIS_NAIP_PREVIEW_PYTHON", sys.executable)

    request = _target_request(
        _small_naip_input(
            task_type="target_describe_view",
            model="moondream",
            requested_output="summary",
            intent="描述当前水体识别视角",
        ),
        run_id="preview-default-contract",
    )
    roi = target_service._prepare_naip_roi(request)
    assert isinstance(roi, target_service.TargetRecognitionRoi)
    captured_commands: list[list[str]] = []

    def fake_subprocess_run(command, **_kwargs):
        captured_commands.append([str(part) for part in command])
        if command[1] == "-c":
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        script_path = Path(command[1])
        assert script_path.name == "render_naip_roi_preview.py"
        assert Path(command[command.index("--input") + 1]) == raster_path
        preview_path = Path(command[command.index("--output") + 1])
        assert preview_path.is_relative_to(generated_dir)
        assert preview_path.name == "preview-default-contract-naip_water_test-moondream-preview.png"
        assert "--bounds=-99.12,47.0,-99.118,47.002" in command
        assert command[command.index("--source-model") + 1] == "moondream"
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        preview_path.write_bytes(b"script-rendered-trusted-naip-roi")
        metadata = {
            "backendPreview": True,
            "sourceModel": "moondream",
            "imageryId": "naip_water_test",
            "roi_width": 40,
            "roi_height": 30,
            "roi_pixel_count": 1200,
            "source_bounds": [-99.12, 47.0, -99.118, 47.002],
            "preview": {
                "width": 64,
                "height": 48,
                "source": "trusted_naip_raster_roi",
            },
            "metrics": [{"label": "renderer", "value": "preview-script"}],
        }
        preview_path.with_suffix(".metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
        stdout = "\n".join(
            [
                _progress_line("preview", "success", "NAIP ROI preview rendered"),
                _result_line(metadata),
            ]
        )
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(target_service.subprocess, "run", fake_subprocess_run)

    result = target_service._write_moondream_preview(request, roi)

    assert result.success is True, result
    preview_path = generated_dir / "target-recognition" / "preview-default-contract-naip_water_test-moondream-preview.png"
    assert preview_path.read_bytes() == b"script-rendered-trusted-naip-roi"
    metadata = json.loads(preview_path.with_suffix(".metadata.json").read_text(encoding="utf-8"))
    assert metadata["backendPreview"] is True
    assert metadata["sourceModel"] == "moondream"
    assert metadata["imageryId"] == "naip_water_test"
    assert metadata["sourceRoi"]["pixelCount"] == roi.pixel_count
    assert metadata["preview"]["source"] == "trusted_naip_raster_roi"
    script_commands = [
        command for command in captured_commands if len(command) > 1 and command[1].endswith("render_naip_roi_preview.py")
    ]
    assert len(script_commands) == 1
    assert [command[2] for command in captured_commands if len(command) > 2 and command[1] == "-c"] == [
        "import rasterio",
        "import numpy",
        "import PIL",
    ]


def test_moondream_naip_summary_uses_backend_preview_without_generated_layer(tmp_path, monkeypatch):
    generated_dir = _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)

    def stub_preview_renderer(request, roi, preview_path):
        assert request.imagery_id == "naip_water_test"
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        preview_path.write_bytes(b"trusted-naip-roi-preview")
        preview_metadata = {
            "sourceModel": "moondream",
            "imageryId": "naip_water_test",
            "backendPreview": True,
            "sourceRoi": {
                "bounds": roi.bounds,
                "width": roi.width,
                "height": roi.height,
                "pixelCount": roi.pixel_count,
            },
            "preview": {
                "width": 64,
                "height": 48,
                "source": "trusted_naip_raster_roi",
            },
        }
        preview_path.with_suffix(".metadata.json").write_text(json.dumps(preview_metadata), encoding="utf-8")
        return target_service.TargetRecognitionRunnerResult(
            success=True,
            metrics=[{"label": "preview", "value": "stub-raster-derived"}],
            model_output={"preview_path": str(preview_path), "preview_metadata": preview_metadata},
        )

    def stub_moondream_runner(request, roi, preview_path, prompt_id):
        assert request.task_type == "target_describe_view"
        assert request.model == "moondream"
        assert preview_path.is_relative_to(generated_dir)
        assert preview_path.suffix == ".png"
        assert preview_path.exists()
        assert prompt_id in {"qa_water_presence", "describe_current_naip_water_view"}
        return target_service.TargetRecognitionRunnerResult(
            success=True,
            summary="当前 NAIP 视角内可见水体，适合进行水体识别 QA。",
            metrics=[{"label": "verdict", "value": "water visible"}],
            model_output={"boxes": [[0, 0, 1, 1]], "path": "ignored.geojson"},
        )

    monkeypatch.setattr(target_service, "NAIP_PREVIEW_RENDERER", stub_preview_renderer)
    monkeypatch.setattr(target_service, "MOONDREAM_MODEL_RUNNER", stub_moondream_runner)
    agent_input = _small_naip_input(
        task_type="target_describe_view",
        model="moondream",
        requested_output="summary",
        intent="检查当前水体识别视角",
    )

    output = _run_coder_with_input(agent_input, tmp_path, run_id="moondream-qa")

    assert output["success"] is True, output
    assert output["assistant_text"] == "当前 NAIP 视角内可见水体，适合进行水体识别 QA。"
    assert output["output_files"] == []
    assert output["output_layers"] == []
    assert output["summary_action"]["type"] == "show_analysis_summary"
    metric_values = {metric["label"]: metric["value"] for metric in output["summary_action"]["metrics"]}
    assert metric_values["模型"] == "moondream"
    assert "x" in metric_values["预览尺寸"]

    preview_path = generated_dir / "target-recognition" / "moondream-qa-naip_water_test-moondream-preview.png"
    preview_metadata = json.loads(preview_path.with_suffix(".metadata.json").read_text(encoding="utf-8"))
    assert preview_metadata["sourceModel"] == "moondream"
    assert preview_metadata["imageryId"] == "naip_water_test"
    assert preview_metadata["backendPreview"] is True
    assert preview_metadata["preview"]["source"] == "trusted_naip_raster_roi"
    assert preview_metadata["preview"]["width"] > 1
    assert preview_metadata["preview"]["height"] > 1

    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert [action["type"] for action in executor_input["actions"]] == ["show_analysis_summary"]
    assert not any(action["type"] == "load_geojson_layer" for action in executor_input["actions"])


def test_default_moondream_runner_invokes_backend_script_contract(tmp_path, monkeypatch):
    generated_dir = _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_PYTHON", sys.executable)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_MODEL", "moondream-local-test")
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_API_KEY", "test-api-key")
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_LOCAL", "0")
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_TIMEOUT_SECONDS", "30")

    captured_commands: list[list[str]] = []

    def stub_preview_renderer(request, roi, preview_path):
        assert request.imagery_id == "naip_water_test"
        preview_path.parent.mkdir(parents=True, exist_ok=True)
        preview_path.write_bytes(b"trusted-naip-roi-preview")
        preview_metadata = {
            "sourceModel": "moondream",
            "imageryId": "naip_water_test",
            "backendPreview": True,
            "sourceRoi": {
                "bounds": roi.bounds,
                "width": roi.width,
                "height": roi.height,
                "pixelCount": roi.pixel_count,
            },
            "preview": {
                "width": 80,
                "height": 60,
                "source": "trusted_naip_raster_roi",
            },
        }
        preview_path.with_suffix(".metadata.json").write_text(json.dumps(preview_metadata), encoding="utf-8")
        return target_service.TargetRecognitionRunnerResult(
            success=True,
            model_output={"preview_path": str(preview_path), "preview_metadata": preview_metadata},
        )

    def fake_subprocess_run(command, **kwargs):
        captured_commands.append([str(part) for part in command])
        if command[1] == "-c":
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")

        script_path = Path(command[1])
        assert script_path.name == "run_moondream_naip_qa.py"
        preview_path = Path(command[command.index("--preview") + 1])
        assert preview_path.is_relative_to(generated_dir)
        assert preview_path.read_bytes() == b"trusted-naip-roi-preview"
        assert command[command.index("--prompt-id") + 1] == "qa_water_presence"
        assert command[command.index("--model") + 1] == "moondream-local-test"
        assert "--local" not in command
        assert kwargs["env"]["MOONDREAM_API_KEY"] == "test-api-key"
        stdout = "\n".join(
            [
                _progress_line("inference", "pending", "Running Moondream NAIP QA"),
                _progress_line("complete", "success", "Moondream NAIP QA complete", prompt="qa_water_presence"),
                _result_line(
                    {
                        "summary": "Real Moondream summary from the raster-derived preview.",
                        "metrics": [
                            {"label": "model", "value": "moondream-local-test"},
                            {"label": "prompt", "value": "qa_water_presence"},
                        ],
                        "boxes": [[0, 0, 10, 10]],
                        "path": "ignored.geojson",
                    }
                ),
            ]
        )
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(target_service, "NAIP_PREVIEW_RENDERER", stub_preview_renderer)
    monkeypatch.setattr(target_service.subprocess, "run", fake_subprocess_run)
    agent_input = _small_naip_input(
        task_type="target_describe_view",
        model="moondream",
        requested_output="summary",
        intent="检查当前水体识别视角",
    )

    output = _run_coder_with_input(agent_input, tmp_path, run_id="moondream-default-contract")

    assert output["success"] is True, output
    assert output["assistant_text"] == "Real Moondream summary from the raster-derived preview."
    assert output["output_files"] == []
    assert output["output_layers"] == []
    assert output["summary_action"]["type"] == "show_analysis_summary"
    metric_values = {metric["label"]: metric["value"] for metric in output["summary_action"]["metrics"]}
    assert metric_values["模型"] == "moondream"
    assert metric_values["model"] == "moondream-local-test"
    script_commands = [
        command for command in captured_commands if len(command) > 1 and command[1].endswith("run_moondream_naip_qa.py")
    ]
    assert len(script_commands) == 1
    assert [command[2] for command in captured_commands if len(command) > 2 and command[1] == "-c"] == [
        "import PIL",
        "import moondream",
    ]
    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert [action["type"] for action in executor_input["actions"]] == ["show_analysis_summary"]
    assert not any(action["type"] == "load_geojson_layer" for action in executor_input["actions"])


def test_default_moondream_runner_reports_missing_preview_input(tmp_path):
    request = _target_request(
        _small_naip_input(
            task_type="target_describe_view",
            model="moondream",
            requested_output="summary",
            intent="检查当前水体识别视角",
        )
    )
    roi = target_service._prepare_naip_roi(request)
    assert isinstance(roi, target_service.TargetRecognitionRoi)

    result = target_service._default_moondream_model_runner(
        request,
        roi,
        tmp_path / "missing-preview.png",
        "qa_water_presence",
    )

    assert result.success is False
    assert "预览图不可用" in (result.error or "")


def test_default_moondream_runner_reports_missing_model_config(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    _install_stub_moondream_preview_renderer(monkeypatch)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_PYTHON", sys.executable)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_API_KEY", "test-api-key")
    monkeypatch.delenv("AI_WEBGIS_MOONDREAM_MODEL", raising=False)

    output = _run_coder_with_input(
        _small_naip_input(
            task_type="target_describe_view",
            model="moondream",
            requested_output="summary",
            intent="检查当前水体识别视角",
        ),
        tmp_path,
    )

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "AI_WEBGIS_MOONDREAM_MODEL" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []
    assert "summary_action" not in output


def test_default_moondream_runner_reports_missing_runtime(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    _install_stub_moondream_preview_renderer(monkeypatch)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_PYTHON", str(tmp_path / "missing-moondream-python.exe"))
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_MODEL", "moondream-local-test")
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_API_KEY", "test-api-key")

    output = _run_coder_with_input(
        _small_naip_input(
            task_type="target_describe_view",
            model="moondream",
            requested_output="summary",
            intent="检查当前水体识别视角",
        ),
        tmp_path,
    )

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "Moondream Python 环境" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []
    assert "summary_action" not in output


def test_default_moondream_runner_reports_missing_packages(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    _install_stub_moondream_preview_renderer(monkeypatch)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_PYTHON", sys.executable)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_MODEL", "moondream-local-test")
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_API_KEY", "test-api-key")
    monkeypatch.setattr(target_service, "_missing_python_packages", lambda *_args, **_kwargs: ["moondream"])

    output = _run_coder_with_input(
        _small_naip_input(
            task_type="target_describe_view",
            model="moondream",
            requested_output="summary",
            intent="检查当前水体识别视角",
        ),
        tmp_path,
    )

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "缺少 moondream" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []
    assert "summary_action" not in output


def test_default_moondream_runner_handles_script_failure(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    _install_stub_moondream_preview_renderer(monkeypatch)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_PYTHON", sys.executable)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_MODEL", "moondream-local-test")
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_API_KEY", "test-api-key")

    def fake_subprocess_run(command, **_kwargs):
        if command[1] == "-c":
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        stdout = _progress_line("failed", "error", "Moondream script failed")
        return subprocess.CompletedProcess(command, 2, stdout=stdout, stderr="Moondream script failed")

    monkeypatch.setattr(target_service.subprocess, "run", fake_subprocess_run)

    output = _run_coder_with_input(
        _small_naip_input(
            task_type="target_describe_view",
            model="moondream",
            requested_output="summary",
            intent="检查当前水体识别视角",
        ),
        tmp_path,
    )

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "真实 Moondream QA 失败" in output["error"]
    assert "Moondream script failed" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []
    assert "summary_action" not in output


def test_default_moondream_runner_handles_malformed_script_output(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    _install_stub_moondream_preview_renderer(monkeypatch)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_PYTHON", sys.executable)
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_MODEL", "moondream-local-test")
    monkeypatch.setenv("AI_WEBGIS_MOONDREAM_API_KEY", "test-api-key")

    def fake_subprocess_run(command, **_kwargs):
        if command[1] == "-c":
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        stdout = _result_line({"metrics": [{"label": "model", "value": "moondream-local-test"}]})
        return subprocess.CompletedProcess(command, 0, stdout=stdout, stderr="")

    monkeypatch.setattr(target_service.subprocess, "run", fake_subprocess_run)

    output = _run_coder_with_input(
        _small_naip_input(
            task_type="target_describe_view",
            model="moondream",
            requested_output="summary",
            intent="检查当前水体识别视角",
        ),
        tmp_path,
    )

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "缺少 summary" in output["error"]
    assert output["output_files"] == []
    assert output["output_layers"] == []
    assert "summary_action" not in output


def test_moondream_summary_fails_without_trusted_raster_or_fake_summary(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    entry = get_trusted_imagery("naip_water_test")
    monkeypatch.setitem(
        TRUSTED_IMAGERY_CATALOG,
        "naip_water_test",
        replace(entry, raster_path=tmp_path / "missing-naip-water.tif"),
    )

    def fail_if_called(*_args):
        raise AssertionError("Moondream model runner must not run without trusted raster input")

    monkeypatch.setattr(target_service, "MOONDREAM_MODEL_RUNNER", fail_if_called)
    output = _run_coder_with_input(
        _small_naip_input(
            task_type="target_describe_view",
            model="moondream",
            requested_output="summary",
            intent="检查当前水体识别视角",
        ),
        tmp_path,
    )

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "影像文件不可用" in output["error"]
    assert output["output_layers"] == []
    assert "summary_action" not in output
    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert executor_input["actions"] == []


def test_moondream_geometry_request_refuses_without_model_runner(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)

    def fail_if_called(*_args):
        raise AssertionError("Moondream model runner must not run for geometry requests")

    monkeypatch.setattr(target_service, "MOONDREAM_MODEL_RUNNER", fail_if_called)
    agent_input = _small_naip_input(
        task_type="target_describe_view",
        model="moondream",
        requested_output="layer",
        intent="用 Moondream 生成水体 GeoJSON 图层",
    )

    output = _run_coder_with_input(agent_input, tmp_path)

    assert output["success"] is True
    assert "不能生成 GeoJSON" in output["assistant_text"]
    assert output["output_files"] == []
    assert output["output_layers"] == []
    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert [action["type"] for action in executor_input["actions"]] == ["show_analysis_summary"]
    assert not any(action["type"] == "load_geojson_layer" for action in executor_input["actions"])


@pytest.mark.parametrize(
    ("input_key", "input_value"),
    [
        ("frontend_screenshot", "data:image/png;base64,stub"),
        ("screenshot", "data:image/png;base64,stub"),
        ("screenshot_url", "https://example.test/tile.png"),
        ("tile_url", "https://tiles.example.test/1/2/3.png"),
        ("tile_urls", ["https://tiles.example.test/1/2/3.png"]),
        ("stac_href", "https://example.test/stac/item.json"),
        ("asset_href", "https://example.test/assets/naip.tif"),
        ("input_path", "C:/tmp/user-input.tif"),
        ("raster_path", "C:/tmp/user-raster.tif"),
        ("preview_path", "C:/tmp/frontend-preview.png"),
        ("geojson", {"type": "FeatureCollection", "features": []}),
        ("geojson_path", "C:/tmp/model.geojson"),
        ("source_url", "https://example.test/model-output.geojson"),
        ("model_output_path", "C:/tmp/model-output.geojson"),
    ],
)
def test_target_recognition_rejects_untrusted_model_inputs(tmp_path, monkeypatch, input_key, input_value):
    _generated_dir(tmp_path, monkeypatch)
    _existing_naip_raster(tmp_path, monkeypatch)
    agent_input = _small_naip_input(**{input_key: input_value})

    output = _run_coder_with_input(agent_input, tmp_path)

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert "不可信输入" in output["error"]
    assert input_key in output["error"]
    assert output["output_layers"] == []
    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert executor_input["actions"] == []


def test_coder_target_description_returns_summary_without_generated_layer(tmp_path, monkeypatch):
    summary = "当前视角覆盖 WHU demo 影像，可用于建筑物识别。"

    def mocked_runner(request):
        assert request.task_type == "target_describe_view"
        assert request.imagery_id == "whu_building_test"
        return target_service.TargetRecognitionRunnerResult(
            success=True,
            summary=summary,
            metrics=[{"label": "影像", "value": request.imagery_id}],
        )

    monkeypatch.setitem(target_service.TARGET_RECOGNITION_RUNNERS, "target_describe_view", mocked_runner)

    output = _run_coder("target_describe_view", "whu_building_test", tmp_path)

    assert output["success"] is True
    assert output["assistant_text"] == summary
    assert output["output_files"] == []
    assert output["output_layers"] == []
    assert output["summary_action"]["type"] == "show_analysis_summary"
    assert review_coder_result(output) == "CONTINUE"

    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert [action["type"] for action in executor_input["actions"]] == ["show_analysis_summary"]
    assert not any(action["type"] == "load_geojson_layer" for action in executor_input["actions"])
    assert summary in executor_input["message"]

    action_payload = build_map_action(executor_input["actions"][0]).model_dump()
    assert action_payload["type"] == "show_analysis_summary"
    assert action_payload["summary"] == summary
    assert action_payload["metrics"][0]["label"] == "影像"


def test_coder_target_description_fails_without_required_input(tmp_path):
    update = asyncio.run(
        coder_node(
            {
                "run_id": "describe-missing-input",
                "working_dir": str(tmp_path),
                "manager_output": {
                    "task_description": "描述当前视角",
                    "agent_input": {
                        "task_type": "target_describe_view",
                        "imagery_id": "whu_building_test",
                    },
                },
            }
        )
    )
    output = update["agent_output"]

    assert output["success"] is False
    assert output["controlled_failure"] is True
    assert output["output_layers"] == []
    assert "缺少当前视角" in output["error"]

    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert executor_input["actions"] == []
    assert "缺少当前视角" in executor_input["message"]


def test_generated_geojson_validation_rejects_untrusted_output_path(tmp_path, monkeypatch):
    _generated_dir(tmp_path, monkeypatch)
    outside_path = tmp_path / "outside.geojson"
    _write_feature_collection(outside_path)

    with pytest.raises(target_outputs.TargetRecognitionOutputError, match="生成结果必须位于"):
        target_outputs.validate_generated_geojson_output(outside_path)


def test_generated_geojson_validation_rejects_empty_feature_collection(tmp_path, monkeypatch):
    generated_dir = _generated_dir(tmp_path, monkeypatch)
    output_path = generated_dir / "empty.geojson"
    output_path.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")

    with pytest.raises(target_outputs.TargetRecognitionOutputError, match="至少一个要素"):
        target_outputs.validate_generated_geojson_output(output_path)


def test_real_sam_water_smoke_opt_in(tmp_path, monkeypatch):
    _skip_unless_enabled("AI_WEBGIS_RUN_REAL_SAM_SMOKE")
    python_exe = _skip_unless_path_env("AI_WEBGIS_SAM_PYTHON")
    _skip_unless_path_env("AI_WEBGIS_SAM_WEIGHTS")
    _skip_unless_importable(python_exe, target_service.REQUIRED_SAM_WATER_PACKAGES)
    _generated_dir(tmp_path, monkeypatch)
    raster_path = get_trusted_imagery("naip_water_test").raster_path
    if not raster_path.exists():
        pytest.skip(f"Trusted NAIP raster is not available: {raster_path}")

    output = _run_coder_with_input(
        _water_naip_input(model="sam", requested_output="layer", intent="分割当前视角水体"),
        tmp_path,
        run_id="real-sam-smoke",
    )

    assert output["success"] is True, output
    assert output["output_feature_count"] > 0
    assert output["output_files"]
    layer = output["output_layers"][0]
    assert layer["source_metadata"]["imageryId"] == "naip_water_test"
    assert layer["source_metadata"]["sourceModel"] == "sam"
    assert layer["source_metadata"]["targetClass"] == "water"


def test_real_naip_preview_smoke_opt_in(tmp_path):
    _skip_unless_enabled("AI_WEBGIS_RUN_REAL_NAIP_PREVIEW_SMOKE")
    raster_path = get_trusted_imagery("naip_water_test").raster_path
    if not raster_path.exists():
        pytest.skip(f"Trusted NAIP raster is not available: {raster_path}")
    preview_path = tmp_path / "real-naip-preview.png"

    try:
        completed = subprocess.run(
            [
                "uv",
                "run",
                "--with",
                "rasterio",
                "--with",
                "pillow",
                "python",
                "scripts/render_naip_roi_preview.py",
                "--input",
                str(raster_path),
                "--output",
                str(preview_path),
                "--bounds=-99.120,47.000,-99.118,47.002",
                "--max-dimension",
                "128",
                "--source-model",
                "moondream",
            ],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except FileNotFoundError:
        pytest.skip("uv is not available to create the opt-in raster preview smoke environment.")

    assert completed.returncode == 0, completed.stderr or completed.stdout
    assert preview_path.exists()
    assert preview_path.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    metadata = json.loads(preview_path.with_suffix(".metadata.json").read_text(encoding="utf-8"))
    assert metadata["backendPreview"] is True
    assert metadata["sourceModel"] == "moondream"
    assert metadata["imageryId"] == "naip_water_test"
    assert metadata["source_bounds"] == [-99.12, 47.0, -99.118, 47.002]
    assert metadata["roi_width"] > 0
    assert metadata["roi_height"] > 0
    assert metadata["roi_pixel_count"] == metadata["roi_width"] * metadata["roi_height"]
    assert metadata["preview"]["source"] == "trusted_naip_raster_roi"
    assert metadata["preview"]["width"] > 0
    assert metadata["preview"]["height"] > 0

    pixel_probe = subprocess.run(
        [
            "uv",
            "run",
            "--with",
            "pillow",
            "python",
            "-c",
            (
                "import json, sys; "
                "from PIL import Image; "
                "image = Image.open(sys.argv[1]); "
                "print(json.dumps({'mode': image.mode, 'size': image.size, 'extrema': image.convert('RGB').getextrema()}))"
            ),
            str(preview_path),
        ],
        cwd=Path(__file__).resolve().parents[1],
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )
    assert pixel_probe.returncode == 0, pixel_probe.stderr or pixel_probe.stdout
    pixels = json.loads(pixel_probe.stdout.strip().splitlines()[-1])
    assert pixels["mode"] == "RGB"
    assert pixels["size"] == [metadata["preview"]["width"], metadata["preview"]["height"]]
    assert any(channel_min != channel_max for channel_min, channel_max in pixels["extrema"])


def test_real_naip_sam_roi_crop_smoke_opt_in(tmp_path):
    _skip_unless_enabled("AI_WEBGIS_RUN_REAL_NAIP_ROI_SMOKE")
    raster_path = get_trusted_imagery("naip_water_test").raster_path
    if not raster_path.exists():
        pytest.skip(f"Trusted NAIP raster is not available: {raster_path}")
    output_path = tmp_path / "real-naip-water.geojson"

    inline = """
import json
from pathlib import Path
from scripts.run_naip_water_sam import configure_geospatial_runtime, crop_roi

configure_geospatial_runtime()
roi_path, _crs, _transform, metadata = crop_roi(
    Path(r'__RASTER_PATH__'),
    Path(r'__OUTPUT_PATH__'),
    (-99.120, 47.000, -99.118, 47.002),
)
metadata["roi_exists"] = roi_path.exists()
metadata["roi_size"] = roi_path.stat().st_size
print(json.dumps(metadata))
""".replace("__RASTER_PATH__", str(raster_path)).replace("__OUTPUT_PATH__", str(output_path))

    try:
        completed = subprocess.run(
            [
                "uv",
                "run",
                "--with",
                "rasterio",
                "python",
                "-c",
                inline,
            ],
            cwd=Path(__file__).resolve().parents[1],
            capture_output=True,
            text=True,
            timeout=300,
            check=False,
        )
    except FileNotFoundError:
        pytest.skip("uv is not available to create the opt-in raster ROI smoke environment.")

    assert completed.returncode == 0, completed.stderr or completed.stdout
    metadata = json.loads(completed.stdout.strip().splitlines()[-1])
    assert metadata["roi_exists"] is True
    assert metadata["roi_size"] > 0
    assert metadata["roi_width"] > 0
    assert metadata["roi_height"] > 0
    assert metadata["roi_pixel_count"] == metadata["roi_width"] * metadata["roi_height"]
    assert metadata["roi_path"] == "real-naip-water.roi.tif"


def test_real_moondream_naip_qa_smoke_opt_in(tmp_path, monkeypatch):
    _skip_unless_enabled("AI_WEBGIS_RUN_REAL_MOONDREAM_SMOKE")
    moondream_python = _skip_unless_path_env("AI_WEBGIS_MOONDREAM_PYTHON")
    _skip_unless_env("AI_WEBGIS_MOONDREAM_MODEL")
    _skip_unless_any_env("AI_WEBGIS_MOONDREAM_API_KEY", "MOONDREAM_API_KEY")
    preview_python = Path(os.getenv("AI_WEBGIS_NAIP_PREVIEW_PYTHON") or str(moondream_python))
    if not preview_python.exists():
        pytest.skip(f"Preview Python does not exist: {preview_python}")
    _skip_unless_importable(preview_python, target_service.REQUIRED_NAIP_PREVIEW_PACKAGES)
    _skip_unless_importable(moondream_python, target_service.REQUIRED_MOONDREAM_PACKAGES)
    _generated_dir(tmp_path, monkeypatch)
    raster_path = get_trusted_imagery("naip_water_test").raster_path
    if not raster_path.exists():
        pytest.skip(f"Trusted NAIP raster is not available: {raster_path}")

    output = _run_coder_with_input(
        _small_naip_input(
            task_type="target_describe_view",
            model="moondream",
            requested_output="summary",
            intent="检查当前水体识别视角",
        ),
        tmp_path,
        run_id="real-moondream-smoke",
    )

    assert output["success"] is True, output
    assert output["assistant_text"].strip()
    assert output["output_files"] == []
    assert output["output_layers"] == []
    assert output["summary_action"]["type"] == "show_analysis_summary"
    metric_values = {metric["label"]: metric["value"] for metric in output["summary_action"]["metrics"]}
    assert metric_values["影像"] == "naip_water_test"
    assert metric_values["模型"] == "moondream"
