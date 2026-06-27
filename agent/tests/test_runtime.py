import pytest
from unittest.mock import patch
from pathlib import Path
from fastapi.testclient import TestClient

from ai_webgis_agent.core import RuntimeSettings
from ai_webgis_agent.datasets import DatasetCatalogError, DatasetMetadata, DatasetValidationError, get_dataset
from ai_webgis_agent.analysis import generate_buffer_analysis
from ai_webgis_agent.main import app, uploads
from ai_webgis_agent.modules.analysis.service import GENERATED_DATA_DIR
from ai_webgis_agent.modules.target_recognition.catalog import get_trusted_imagery
from ai_webgis_agent.schemas import ClarificationOption, ClarifyEvent, GeoJsonLayerStyle
from ai_webgis_agent.sse import event_to_sse
from ai_webgis_agent.selection import ToolSelection, get_selected_dataset, parse_buffer_distance, select_tool
from ai_webgis_agent.store import RunStore
from ai_webgis_agent.tools import create_fit_dataset_bounds_action, create_load_dataset_action
from ai_webgis_agent.implementations import InMemoryUploadRepository
from ai_webgis_agent.dependencies import get_dataset_repository, get_session_repository


client = TestClient(app)
dataset_repo = get_dataset_repository()  # Static dataset repo for tests
session_repo = get_session_repository()  # Session repo for tests


def test_health_reports_model_configuration():
    response = client.get("/system/health")

    assert response.status_code == 200
    payload = response.json()
    assert payload["status"] == "ok"
    assert "model_configured" in payload
    assert payload["model"]


def test_generated_data_static_endpoint_serves_geojson():
    output_path = GENERATED_DATA_DIR / "test-generated-static.geojson"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        '{"type":"FeatureCollection","features":[]}',
        encoding="utf-8",
    )

    try:
        response = client.get("/data/ai-webgis-agent/generated/test-generated-static.geojson")
    finally:
        output_path.unlink(missing_ok=True)

    assert response.status_code == 200
    assert response.json()["type"] == "FeatureCollection"


def test_upload_endpoint_accepts_geojson():
    response = client.post(
        "/uploads",
        files={
            "file": (
                "schools.geojson",
                b'{"type":"FeatureCollection","features":[{"type":"Feature","properties":{"name":"a"},"geometry":{"type":"Point","coordinates":[116.3,39.9]}}]}',
                "application/geo+json",
            )
        },
    )

    assert response.status_code == 201
    payload = response.json()["uploaded_dataset"]
    assert payload["dataset_id"].startswith("uploaded_")
    assert payload["source_url"].startswith("/data/ai-webgis-agent/uploads/")
    assert payload["geometry_type"] == "point"
    assert payload["feature_count"] == 1


def test_upload_endpoint_rejects_non_feature_collection():
    response = client.post(
        "/uploads",
        files={"file": ("bad.geojson", b'{"type":"Point","coordinates":[116.3,39.9]}', "application/geo+json")},
    )

    assert response.status_code == 422
    assert "FeatureCollection" in response.json()["detail"]


def test_clarify_event_serializes_to_sse():
    event = ClarifyEvent(
        type="clarify",
        clarificationId="clarify-1",
        question="你想加载哪个数据集？",
        options=[ClarificationOption(id="haidian-boundary", label="海淀区边界")],
    )

    frame = event_to_sse(event)

    assert "event: clarify" in frame
    assert '"type": "clarify"' in frame
    assert '"clarifyId": "clarify-1"' in frame


def test_catalog_returns_haidian_boundary_metadata():
    dataset = get_dataset("haidian_boundary")

    assert dataset.id == "haidian_boundary"
    assert dataset.layer_id == "haidian-boundary"
    assert dataset.source_url == "/data/ai-webgis-agent/haidian-boundary.geojson"
    assert dataset.file_path.exists()
    assert "加载海淀区边界" in dataset.aliases


def test_catalog_rejects_unknown_dataset_id():
    with pytest.raises(DatasetCatalogError, match="未知数据集"):
        get_dataset("unknown_dataset")


def test_load_dataset_action_uses_catalog_metadata():
    action = create_load_dataset_action("haidian_boundary")

    assert action.type == "load_geojson_layer"
    assert action.layerId == "haidian-boundary"
    assert action.layerName == "北京市海淀区边界"
    assert action.source.kind == "url"
    assert action.source.url == "/data/ai-webgis-agent/haidian-boundary.geojson"
    assert action.bounds is not None


def test_school_poi_dataset_uses_real_catalog_file():
    dataset = get_dataset("haidian_school_poi")
    action = create_load_dataset_action(dataset.id)

    assert dataset.geometry_type == "point"
    assert dataset.file_path.exists()
    assert dataset.file_path.stat().st_size > 0
    assert action.layerId == "haidian-school-poi"
    assert action.source.url == "/data/ai-webgis-agent/haidian-schools-amap.geojson"
    assert action.bounds is not None


@pytest.mark.parametrize(
    ("dataset_id", "imagery_id", "expected_task"),
    [
        ("whu_building_coverage", "whu_building_test", "target_extract_buildings"),
        ("naip_water_coverage", "naip_water_test", "target_segment_water"),
    ],
)
def test_coverage_dataset_actions_preserve_imagery_metadata(dataset_id, imagery_id, expected_task):
    dataset = get_dataset(dataset_id)
    action = create_load_dataset_action(dataset.id)
    fit_action = create_fit_dataset_bounds_action(dataset.id)

    assert dataset.geometry_type == "polygon"
    assert dataset.file_path.exists()
    assert dataset.provenance["result_kind"] == "imagery_coverage"
    assert "raster_path" not in dataset.provenance
    assert action.source.url.startswith("/data/ai-webgis-agent/")
    assert action.source.metadata == {
        "datasetId": dataset_id,
        "resultKind": "imagery_coverage",
        "imageryId": imagery_id,
        "supportedTasks": [expected_task, "target_describe_view"],
    }
    assert fit_action.type == "fit_bounds"
    assert fit_action.bounds == dataset.bounds


@pytest.mark.parametrize(
    ("imagery_id", "expected_file", "expected_bands", "expected_task"),
    [
        ("whu_building_test", "whu_building_test.tif", ("red", "green", "blue"), "target_extract_buildings"),
        ("naip_water_test", "naip_water_test.tif", ("red", "green", "blue", "nir"), "target_segment_water"),
    ],
)
def test_trusted_imagery_catalog_uses_backend_owned_paths(imagery_id, expected_file, expected_bands, expected_task):
    entry = get_trusted_imagery(imagery_id)
    backend_root = Path(__file__).resolve().parents[1]

    assert entry.imagery_id == imagery_id
    assert entry.raster_path == backend_root / "data" / "imagery" / expected_file
    assert entry.bands == expected_bands
    assert expected_task in entry.supported_tasks
    assert entry.bounds.west < entry.bounds.east
    assert entry.bounds.south < entry.bounds.north


def test_selector_matches_boundary_alias():
    selection = select_tool("请加载海淀区边界")

    assert selection.kind == "load_dataset"
    assert selection.dataset_id == "haidian_boundary"
    assert selection.confidence == "deterministic"


def test_selector_matches_school_poi_alias():
    selection = select_tool("显示海淀学校点位")

    assert selection.kind == "load_dataset"
    assert selection.dataset_id == "haidian_school_poi"
    assert selection.confidence == "deterministic"


def test_selector_matches_school_poi_default_buffer_distance():
    selection = select_tool("给海淀学校做缓冲区")

    assert selection.kind == "buffer_dataset"
    assert selection.dataset_id == "haidian_school_poi"
    assert selection.distance_meters == 1000


def test_selector_matches_uploaded_dataset_reference(tmp_path):
    registry = InMemoryUploadRepository(tmp_path)
    settings = RuntimeSettings()
    uploaded = registry.create(
        filename="schools.geojson",
        payload_bytes=b'{"type":"FeatureCollection","features":[{"type":"Feature","properties":{"name":"a"},"geometry":{"type":"Point","coordinates":[116.3,39.9]}}]}',
        settings=settings,
    )

    selection = select_tool("给上传数据做缓冲区", [uploaded.dataset_id], registry)

    assert selection.kind == "buffer_dataset"
    assert selection.dataset_id == uploaded.dataset_id
    assert selection.distance_meters == 1000


@pytest.mark.parametrize(
    ("message", "expected"),
    [
        ("给海淀学校做500米缓冲区", 500),
        ("给海淀学校做500m buffer", 500),
        ("给海淀学校做1公里缓冲区", 1000),
        ("给海淀学校做2km buffer", 2000),
    ],
)
def test_parse_buffer_distance_supports_meters_and_kilometers(message, expected):
    assert parse_buffer_distance(message) == expected


@pytest.mark.parametrize("message", ["给海淀学校做0米缓冲区", "给海淀学校做-1米缓冲区", "给海淀学校做两公里缓冲区", "给海淀学校做20km缓冲区"])
def test_parse_buffer_distance_rejects_invalid_distance(message):
    with pytest.raises(ValueError):
        parse_buffer_distance(message)


def test_selector_rejects_invalid_buffer_distance_without_map_intent():
    selection = select_tool("给海淀学校做20km缓冲区")

    assert selection.kind == "unsupported"
    assert selection.dataset_id == "haidian_school_poi"
    assert "unsupported buffer distance" in selection.reason


def test_selector_rejects_ambiguous_dataset_request():
    selection = select_tool("加载数据")

    assert selection.kind == "unsupported"
    assert selection.dataset_id is None


def test_selected_dataset_validation_rejects_unknown_id():
    selection = ToolSelection(kind="load_dataset", dataset_id="unknown_dataset", reason="test")

    with pytest.raises(DatasetCatalogError, match="未知数据集"):
        get_selected_dataset(selection)


def test_missing_dataset_file_rejects_map_action(tmp_path, monkeypatch):
    from ai_webgis_agent import datasets

    missing_dataset = DatasetMetadata(
        id="missing_dataset",
        layer_id="missing-dataset",
        name="缺失数据集",
        description="用于测试缺失文件。",
        geometry_type="polygon",
        source_url="/data/ai-webgis-agent/missing.geojson",
        file_path=tmp_path / "missing.geojson",
        style=GeoJsonLayerStyle(
            strokeColor="#14B8A6",
            fillColor="#0F766E",
            strokeWidth=3,
            fillOpacity=0.28,
        ),
    )
    monkeypatch.setitem(datasets.DATASET_CATALOG, missing_dataset.id, missing_dataset)

    with pytest.raises(DatasetValidationError, match="数据集文件不存在"):
        create_load_dataset_action(missing_dataset.id)


def test_empty_dataset_file_rejects_map_action(tmp_path, monkeypatch):
    from ai_webgis_agent import datasets

    empty_file = tmp_path / "empty.geojson"
    empty_file.write_text("")
    empty_dataset = DatasetMetadata(
        id="empty_dataset",
        layer_id="empty-dataset",
        name="空数据集",
        description="用于测试空文件。",
        geometry_type="polygon",
        source_url="/data/ai-webgis-agent/empty.geojson",
        file_path=empty_file,
        style=GeoJsonLayerStyle(
            strokeColor="#14B8A6",
            fillColor="#0F766E",
            strokeWidth=3,
            fillOpacity=0.28,
        ),
    )
    monkeypatch.setitem(datasets.DATASET_CATALOG, empty_dataset.id, empty_dataset)

    with pytest.raises(DatasetValidationError, match="数据集文件为空"):
        create_load_dataset_action(empty_dataset.id)


def test_fit_dataset_bounds_requires_catalog_bounds(tmp_path, monkeypatch):
    from ai_webgis_agent import datasets

    valid_file = tmp_path / "points.geojson"
    valid_file.write_text('{"type":"FeatureCollection","features":[]}')
    point_dataset = DatasetMetadata(
        id="point_dataset",
        layer_id="point-dataset",
        name="点数据集",
        description="用于测试缺少 bounds。",
        geometry_type="point",
        source_url="/data/ai-webgis-agent/points.geojson",
        file_path=valid_file,
        style=GeoJsonLayerStyle(
            strokeColor="#14B8A6",
            fillColor="#0F766E",
            strokeWidth=3,
            fillOpacity=0.28,
        ),
    )
    monkeypatch.setitem(datasets.DATASET_CATALOG, point_dataset.id, point_dataset)

    with pytest.raises(ValueError, match="没有可用于缩放的范围"):
        create_fit_dataset_bounds_action(point_dataset.id)


def test_buffer_analysis_writes_valid_geojson_result_file(tmp_path, monkeypatch):
    from ai_webgis_agent import analysis

    monkeypatch.setattr(analysis, "GENERATED_DATA_DIR", tmp_path)
    dataset = get_dataset("haidian_school_poi")

    result = generate_buffer_analysis(dataset, distance_meters=500, run_id="test-run")

    assert result.file_path.exists()
    assert result.source_url == "/data/ai-webgis-agent/generated/test-run-haidian_school_poi-buffer.geojson"
    assert result.input_feature_count > 0
    assert result.output_feature_count == result.input_feature_count
    payload = result.file_path.read_text(encoding="utf-8")
    assert '"FeatureCollection"' in payload
    assert result.bounds.west < result.bounds.east
    assert result.bounds.south < result.bounds.north


def test_invalid_stale_and_duplicate_clarification_answers_are_rejected():
    store = RunStore()
    record = store.create("加载数据")
    clarification_id = store.set_pending_clarification(
        record.run_id,
        "你想加载哪个受支持的数据集？",
        [ClarificationOption(id="haidian-boundary", label="海淀区边界")],
        {"haidian-boundary": ToolSelection(kind="load_dataset", dataset_id="haidian_boundary", reason="test")},
    )

    with pytest.raises(ValueError, match="澄清选项无效"):
        store.consume_clarification(record.run_id, clarification_id, "unknown")

    selection = store.consume_clarification(record.run_id, clarification_id, "haidian-boundary")
    assert selection.dataset_id == "haidian_boundary"

    with pytest.raises(ValueError, match="没有待回答的澄清问题"):
        store.consume_clarification(record.run_id, clarification_id, "haidian-boundary")

    stale_id = store.set_pending_clarification(
        record.run_id,
        "你想加载哪个受支持的数据集？",
        [ClarificationOption(id="haidian-boundary", label="海淀区边界")],
        {"haidian-boundary": ToolSelection(kind="load_dataset", dataset_id="haidian_boundary", reason="test")},
    )
    with pytest.raises(ValueError, match="澄清问题已过期"):
        store.consume_clarification(record.run_id, "stale", "haidian-boundary")
    assert record.pending_clarification is not None
    assert record.pending_clarification.clarification_id == stale_id


def test_create_thread_endpoint_returns_thread_id():
    """Test that create_thread endpoint creates a thread and returns thread_id."""
    response = client.post("/threads")

    assert response.status_code == 200
    payload = response.json()
    assert "thread_id" in payload
    assert payload["thread_id"]  # Should not be empty
    assert "created_at" in payload
    # Verify the thread_id is a valid UUID format
    import uuid
    uuid.UUID(payload["thread_id"])  # Will raise ValueError if invalid


def test_get_state_endpoint_returns_thread_state():
    """Test that get_state endpoint returns thread state."""
    # First create a thread
    create_response = client.post("/threads")
    thread_id = create_response.json()["thread_id"]

    # Then get its state
    state_response = client.get(f"/threads/{thread_id}/state")

    assert state_response.status_code == 200
    payload = state_response.json()
    assert "values" in payload
    assert "next" in payload
    assert "created_at" in payload
    # New thread should have empty messages
    assert payload["values"].get("messages", []) == []
    assert payload["next"] == []


def test_get_state_endpoint_returns_empty_for_unknown_thread():
    """Test that get_state returns empty state for unknown thread."""
    unknown_thread_id = "00000000-0000-0000-0000-000000000000"
    response = client.get(f"/threads/{unknown_thread_id}/state")

    assert response.status_code == 200
    payload = response.json()
    assert payload["values"] == {}
    assert payload["next"] == []
    assert payload["created_at"] is None
