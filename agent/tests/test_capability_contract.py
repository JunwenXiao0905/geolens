import asyncio
import json
from pathlib import Path

from fastapi.testclient import TestClient

from ai_webgis_agent.agents import manager as manager_module
from ai_webgis_agent.agents.coder import coder_node
from ai_webgis_agent.agents.coder import execute_python_script
from ai_webgis_agent.agents.executor import build_map_action
from ai_webgis_agent.agents.manager import build_executor_input, manager_node
from ai_webgis_agent.core import RuntimeSettings
from ai_webgis_agent.dependencies import inject_settings, inject_upload_repo
from ai_webgis_agent.implementations import JsonUploadRepository, StaticDatasetRepository
from ai_webgis_agent.main import app
from ai_webgis_agent.modules.analysis import service as analysis_service
from ai_webgis_agent.modules.amap.models import POIItem, POISearchResult
from ai_webgis_agent.modules.llm.tool_executor import ToolExecutor
from ai_webgis_agent.prompts.planner import PLANNER_SYSTEM_PROMPT


def test_amap_poi_result_maps_to_single_batch_action_without_duplicate_marks():
    executor_input = build_executor_input(
        {
            "AmapAgent": {
                "type": "poi_search",
                "query": "博物馆",
                "location": "成都",
                "pois": [
                    {"id": "poi-1", "name": "成都博物馆", "location": "104.063,30.659"},
                    {"id": "poi-2", "name": "四川博物院", "location": "104.033,30.659"},
                ],
                "total_count": 2,
            }
        },
        {},
    )

    assert [action["type"] for action in executor_input["actions"]] == ["poi_search_result"]
    assert "mark_location" not in executor_input["message"]


def test_amap_geocode_result_maps_to_single_mark_location_action():
    executor_input = build_executor_input(
        {
            "AmapAgent": {
                "type": "geocode",
                "name": "天府广场",
                "location": "104.065735,30.657349",
                "city": "成都市",
                "coordSystem": "gcj02",
            }
        },
        {},
    )

    action = executor_input["actions"][0]
    assert action["type"] == "mark_location"
    assert action["name"] == "天府广场"
    assert action["coordSystem"] == "gcj02"


def test_amap_route_result_maps_to_route_layer_action():
    executor_input = build_executor_input(
        {
            "AmapAgent": {
                "type": "route",
                "origin": "104.063,30.659",
                "destination": "104.073,30.669",
                "polyline": "104.063,30.659;104.073,30.669",
                "distance": 1500,
                "duration": 600,
                "steps": [{"instruction": "向东行驶", "distance": 1500, "duration": 600}],
                "mode": "walking",
            }
        },
        {},
    )

    action = executor_input["actions"][0]
    assert action["type"] == "route_layer"
    assert action["coordSystem"] == "gcj02"
    assert action["mode"] == "walking"


def test_coder_geojson_output_path_is_not_double_prefixed():
    executor_input = build_executor_input(
        {"CoderAgent": {"output_files": ["output/buffer_result.geojson"]}},
        {},
    )

    assert executor_input["data_outputs"] == [
        {"type": "geojson", "url": "/output/buffer_result.geojson"}
    ]
    assert executor_input["actions"][0]["source_url"] == "/output/buffer_result.geojson"
    assert "/output/output/" not in executor_input["actions"][0]["source_url"]


def test_coder_windows_output_path_is_normalized_for_frontend_url():
    executor_input = build_executor_input(
        {"CoderAgent": {"output_files": [r"output\nearest_roads.geojson", r"output\summary.csv"]}},
        {},
    )

    assert executor_input["actions"][0]["source_url"] == "/output/nearest_roads.geojson"
    assert executor_input["report_outputs"][0]["url"] == "/output/summary.csv"


def test_hybrid_amap_and_coder_results_preserve_distinct_frontend_actions():
    executor_input = build_executor_input(
        {
            "AmapAgent": {
                "type": "poi_search",
                "query": "地铁站",
                "pois": [{"id": "metro-1", "name": "春熙路", "location": "104.08,30.66"}],
                "total_count": 1,
            },
            "CoderAgent": {"output_files": ["output/poi_buffer.geojson"]},
        },
        {},
    )

    assert [action["type"] for action in executor_input["actions"]] == [
        "poi_search_result",
        "load_geojson_layer",
    ]


def test_hybrid_materialized_poi_buffer_loads_poi_and_generated_layers():
    executor_input = build_executor_input(
        {
            "AmapAgent": {
                "type": "poi_search",
                "query": "博物馆",
                "pois": [{"id": "museum-1", "name": "成都博物馆", "location": "104.063,30.659"}],
                "total_count": 1,
                "materialized": {
                    "dataset_id": "amap_poi_abc",
                    "layer_id": "amap-poi-abc",
                    "layer_name": "博物馆 POI",
                    "source_url": "/data/ai-webgis-agent/generated/amap-poi-abc.geojson",
                    "bounds": {"west": 104.0, "south": 30.6, "east": 104.1, "north": 30.7},
                },
            },
            "CoderAgent": {
                "input_dataset_id": "amap_poi_abc",
                "output_files": ["/data/ai-webgis-agent/generated/run-amap_poi_abc-buffer.geojson"],
                "output_layers": [
                    {
                        "url": "/data/ai-webgis-agent/generated/run-amap_poi_abc-buffer.geojson",
                        "layer_id": "amap-poi-abc-buffer-run",
                        "layer_name": "博物馆 POI 1000米缓冲区",
                        "source_metadata": {
                            "resultKind": "generated_analysis",
                            "datasetId": "amap_poi_abc",
                            "generated": True,
                        },
                        "style": {
                            "strokeColor": "#DC2626",
                            "fillColor": "#F97316",
                            "strokeWidth": 2,
                            "fillOpacity": 0.32,
                        },
                        "bounds": {"west": 104.0, "south": 30.6, "east": 104.1, "north": 30.7},
                    }
                ],
            },
        },
        {},
    )

    assert [action["type"] for action in executor_input["actions"]] == [
        "load_geojson_layer",
        "load_geojson_layer",
    ]
    poi_action = executor_input["actions"][0]
    assert poi_action["source_url"] == "/data/ai-webgis-agent/generated/amap-poi-abc.geojson"
    assert poi_action["layer_id"] == "amap-poi-abc"
    assert poi_action["source_metadata"]["datasetId"] == "amap_poi_abc"

    buffer_action = executor_input["actions"][1]
    assert buffer_action["layer_id"] == "amap-poi-abc-buffer-run"
    assert buffer_action["source_metadata"]["datasetId"] == "amap_poi_abc"


def test_manager_materializes_amap_poi_and_injects_coder_input(monkeypatch):
    def fake_materialize(result):
        return {
            "dataset_id": "amap_poi_abc",
            "layer_id": "amap-poi-abc",
            "layer_name": "博物馆 POI",
            "source_url": "/data/ai-webgis-agent/generated/amap-poi-abc.geojson",
            "file_path": "D:/tmp/amap-poi-abc.geojson",
            "feature_count": 1,
        }

    monkeypatch.setattr(manager_module, "materialize_poi_search_result", fake_materialize)
    state = {
        "plan": {
            "subtasks": [
                {"agent": "AmapAgent", "description": "搜索博物馆", "input": {"task_type": "poi_search"}},
                {
                    "agent": "CoderAgent",
                    "description": "生成缓冲区",
                    "input": {"task_type": "buffer_analysis", "dataset_id": "poi_search_result", "distance_meters": 1000},
                },
            ]
        },
        "completed_tasks": [],
        "all_results": {},
        "review_result": "CONTINUE",
        "revision_count": 0,
        "last_agent": "AmapAgent",
        "agent_output": {
            "type": "poi_search",
            "query": "博物馆",
            "pois": [{"id": "museum-1", "name": "成都博物馆", "location": "104.063,30.659"}],
            "total_count": 1,
        },
    }

    update = manager_node(state)

    agent_input = update["manager_output"]["agent_input"]
    assert update["all_results"]["AmapAgent"]["materialized"]["dataset_id"] == "amap_poi_abc"
    assert update["manager_output"]["next_agent"] == "CoderAgent"
    assert agent_input["dataset_id"] == "amap_poi_abc"
    assert agent_input["input_source_url"] == "/data/ai-webgis-agent/generated/amap-poi-abc.geojson"


def test_executor_builds_frontend_poi_action_contract():
    action = build_map_action(
        {
            "type": "poi_search_result",
            "query": "博物馆",
            "location": "",
            "pois": [{"id": "1", "name": "成都博物馆", "location": "104.063,30.659"}],
            "total_count": 1,
        }
    )

    payload = action.model_dump()
    assert payload["type"] == "poi_search_result"
    assert payload["pois"][0]["name"] == "成都博物馆"


def test_executor_builds_frontend_geojson_layer_contract():
    action = build_map_action(
        {
            "type": "load_geojson_layer",
            "source_url": "/output/poi_buffer.geojson",
            "layer_id": "poi-buffer-layer",
            "layer_name": "poi_buffer",
            "source_metadata": {
                "resultKind": "generated_analysis",
                "datasetId": "amap_poi_abc",
                "generated": True,
            },
            "style": {
                "strokeColor": "#DC2626",
                "fillColor": "#F97316",
                "strokeWidth": 2,
                "fillOpacity": 0.32,
            },
            "bounds": {"west": 104.0, "south": 30.6, "east": 104.1, "north": 30.7},
        }
    )

    payload = action.model_dump()
    assert payload["type"] == "load_geojson_layer"
    assert payload["layerId"] == "poi-buffer-layer"
    assert payload["source"]["url"] == "/output/poi_buffer.geojson"
    assert payload["source"]["metadata"]["datasetId"] == "amap_poi_abc"
    assert payload["style"]["strokeColor"] == "#DC2626"
    assert payload["bounds"]["west"] == 104.0


def test_tool_executor_poi_search_passes_query_limit_and_page():
    class FakeAmapService:
        def __init__(self):
            self.calls = []

        async def poi_search(self, **kwargs):
            self.calls.append(kwargs)
            return POISearchResult(
                count=12,
                pois=[
                    POIItem(
                        id="museum-1",
                        name="成都博物馆",
                        address="成都",
                        location="104.063,30.659",
                        type="博物馆",
                    )
                ],
            )

    service = FakeAmapService()
    executor = ToolExecutor(dataset_repo=None, settings=RuntimeSettings(GAODE="test-key"))
    executor.amap_service = service

    result = asyncio.run(executor._poi_search({"query": "博物馆", "city": "成都", "limit": 20, "page": 2}))

    assert service.calls[0]["keywords"] == "博物馆"
    assert service.calls[0]["offset"] == 20
    assert service.calls[0]["page"] == 2
    assert result["query"] == "博物馆"
    assert result["limit"] == 20
    assert result["page"] == 2


def test_coder_materialized_poi_buffer_writes_generated_geojson(tmp_path, monkeypatch):
    generated_dir = tmp_path / "public" / "data" / "ai-webgis-agent" / "generated"
    monkeypatch.setattr(analysis_service, "GENERATED_DATA_DIR", generated_dir)

    input_geojson = tmp_path / "amap-poi.geojson"
    input_geojson.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [
                    {
                        "type": "Feature",
                        "properties": {"name": "成都博物馆"},
                        "geometry": {"type": "Point", "coordinates": [104.063, 30.659]},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    state = {
        "run_id": "test-run",
        "working_dir": str(tmp_path),
        "manager_output": {
            "task_description": "生成缓冲区",
            "agent_input": {
                "task_type": "buffer_analysis",
                "dataset_id": "amap_poi_abc",
                "input_geojson": str(input_geojson),
                "input_source_url": "/data/ai-webgis-agent/generated/amap-poi.geojson",
                "input_layer_id": "amap-poi-abc",
                "input_layer_name": "博物馆 POI",
                "distance_meters": 500,
            },
        },
    }

    update = asyncio.run(coder_node(state))

    output = update["agent_output"]
    assert output["success"] is True
    assert output["input_dataset_id"] == "amap_poi_abc"
    assert output["output_files"][0].endswith(".geojson")
    assert output["output_layers"][0]["source_metadata"]["datasetId"] == "amap_poi_abc"
    output_path = generated_dir / "test-run-amap_poi_abc-buffer.geojson"
    assert output_path.exists()
    payload = json.loads(output_path.read_text(encoding="utf-8"))
    assert payload["type"] == "FeatureCollection"
    assert payload["features"][0]["geometry"]["type"] == "Polygon"


def test_coder_loads_static_coverage_dataset_as_map_actions(tmp_path):
    state = {
        "run_id": "test-run",
        "working_dir": str(tmp_path),
        "manager_output": {
            "task_description": "加载WHU建筑物识别影像覆盖图层到地图",
            "agent_input": {
                "task_type": "data_export",
                "dataset_id": "whu_building_coverage",
                "action": "load_layer",
            },
        },
    }

    update = asyncio.run(coder_node(state))
    output = update["agent_output"]

    assert output["success"] is True
    assert output["output_files"] == ["/data/ai-webgis-agent/whu-building-coverage.geojson"]
    layer = output["output_layers"][0]
    assert layer["layer_id"] == "whu-building-coverage"
    assert layer["source_metadata"] == {
        "datasetId": "whu_building_coverage",
        "resultKind": "imagery_coverage",
        "imageryId": "whu_building_test",
        "supportedTasks": ["target_extract_buildings", "target_describe_view"],
    }
    assert layer["fit_bounds"] is True

    executor_input = build_executor_input({"CoderAgent": output}, {})
    assert [action["type"] for action in executor_input["actions"]] == ["load_geojson_layer", "fit_bounds"]
    assert executor_input["actions"][0]["source_metadata"]["imageryId"] == "whu_building_test"
    assert executor_input["actions"][1]["padding"] == 24


def test_code_execution_can_create_geojson_output_in_temp_workspace(tmp_path):
    output_dir = tmp_path / "output"
    output_dir.mkdir()
    script = tmp_path / "main.py"
    script.write_text(
        "\n".join(
            [
                "from pathlib import Path",
                "Path('output/result.geojson').write_text('{\"type\":\"FeatureCollection\",\"features\":[]}')",
                "print('done')",
            ]
        ),
        encoding="utf-8",
    )

    result = execute_python_script(tmp_path, "main.py", timeout=10)

    assert result["success"] is True
    assert (output_dir / "result.geojson").exists()


def test_static_dataset_repository_uses_windows_project_root():
    repo_root = Path(__file__).resolve().parents[3]
    dataset = StaticDatasetRepository().get("haidian_boundary")

    assert dataset.file_path == repo_root / "public" / "data" / "ai-webgis-agent" / "haidian-boundary.geojson"
    assert dataset.file_path.exists()


def test_upload_endpoint_returns_422_for_invalid_geojson(tmp_path):
    client = TestClient(app)
    app.dependency_overrides[inject_upload_repo] = lambda: JsonUploadRepository(tmp_path)
    app.dependency_overrides[inject_settings] = lambda: RuntimeSettings()
    try:
        response = client.post(
            "/uploads",
            files={
                "file": (
                    "bad.geojson",
                    b'{"type":"Point","coordinates":[104.06,30.65]}',
                    "application/geo+json",
                )
            },
        )
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 422
    assert "FeatureCollection" in response.json()["detail"]


def test_upload_endpoint_returns_frontend_accessible_url(tmp_path):
    client = TestClient(app)
    app.dependency_overrides[inject_upload_repo] = lambda: JsonUploadRepository(tmp_path)
    app.dependency_overrides[inject_settings] = lambda: RuntimeSettings()
    try:
        response = client.post(
            "/uploads",
            files={
                "file": (
                    "schools.geojson",
                    b'{"type":"FeatureCollection","features":[{"type":"Feature","properties":{"name":"a"},"geometry":{"type":"Point","coordinates":[104.06,30.65]}}]}',
                    "application/geo+json",
                )
            },
        )
    finally:
        app.dependency_overrides.clear()

    payload = response.json()["uploaded_dataset"]
    assert response.status_code == 201
    assert payload["source_url"].startswith("/data/ai-webgis-agent/uploads/")
    assert (tmp_path / "public" / "data" / "ai-webgis-agent" / "uploads").exists()


def test_planner_prompt_keeps_simple_poi_tasks_amap_only():
    assert "只生成**一个** `AmapAgent` 的 `poi_search` 子任务" in PLANNER_SYSTEM_PROMPT
    assert "POI 搜索结果会被转成 `poi_search_result`" in PLANNER_SYSTEM_PROMPT
