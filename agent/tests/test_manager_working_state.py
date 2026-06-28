from types import SimpleNamespace

import pytest
from langchain_core.messages import HumanMessage

from ai_webgis_agent.agents.manager import agent as manager_module
from ai_webgis_agent.agents.manager import MAX_REVISIONS, manager_node
from ai_webgis_agent.agents.graph.build import build_simple_graph


class FakeDatasetTool:
    def invoke(self, _args):
        return [
            {
                "id": "haidian_boundary",
                "name": "海淀区边界",
                "geometry_type": "polygon",
                "source_type": "static",
            }
        ]


class FakeLLM:
    def __init__(self, prompts):
        self.prompts = prompts

    def invoke(self, messages):
        self.prompts.append(messages[0].content)
        return SimpleNamespace(
            content="""
```json
{
  "intent": "加载海淀区边界",
  "resources": {"available": ["haidian_boundary"], "missing": []},
  "subtasks": [
    {
      "agent": "CoderAgent",
      "description": "加载海淀区边界",
      "input": {"task_type": "data_export", "dataset_id": "haidian_boundary"}
    }
  ]
}
```
"""
        )


class FakeMissingDataLLM:
    def invoke(self, _messages):
        return SimpleNamespace(
            content="""
```json
{
  "intent": "分析上传数据",
  "resources": {"available": [], "missing": ["用户上传的管网数据"]},
  "subtasks": []
}
```
"""
        )


class FakeRevisedLLM:
    def __init__(self, prompts):
        self.prompts = prompts

    def invoke(self, messages):
        self.prompts.append(messages[0].content)
        return SimpleNamespace(
            content="""
```json
{
  "intent": "加载学校点位",
  "resources": {"available": ["haidian_school_poi"], "missing": []},
  "subtasks": [
    {
      "agent": "CoderAgent",
      "description": "加载学校点位",
      "input": {"task_type": "data_export", "dataset_id": "haidian_school_poi"}
    }
  ]
}
```
"""
        )


def _plan() -> dict:
    return {
        "intent": "加载并分析数据",
        "resources": {"available": ["haidian_boundary"], "missing": []},
        "subtasks": [
            {
                "agent": "AmapAgent",
                "description": "搜索博物馆",
                "input": {"task_type": "poi_search", "query": "博物馆"},
            },
            {
                "agent": "CoderAgent",
                "description": "生成缓冲区",
                "input": {"task_type": "buffer_analysis", "dataset_id": "poi_search_result"},
            },
        ],
    }


def _target_plan(task_type: str) -> dict:
    return {
        "intent": "目标识别",
        "resources": {"available": ["trusted imagery coverage"], "missing": []},
        "subtasks": [
            {
                "agent": "CoderAgent",
                "description": "执行目标识别",
                "input": {"task_type": task_type},
            }
        ],
        "total_subtasks": 1,
    }


def _whu_frontend_state(viewport: dict | None = None) -> dict:
    return {
        "layers": [
            {
                "id": "whu-building-coverage",
                "name": "WHU 建筑物识别影像覆盖",
                "visible": True,
                "source": "/data/ai-webgis-agent/whu-building-coverage.geojson",
                "resultKind": "imagery_coverage",
                "datasetId": "whu_building_coverage",
                "imageryId": "whu_building_test",
                "supportedTasks": ["target_extract_buildings", "target_describe_view"],
            }
        ],
        "camera": {},
        "viewport": viewport
        or {
            "west": 172.6125,
            "south": -43.5007,
            "east": 172.6169,
            "north": -43.4992,
        },
    }


def _naip_frontend_state(viewport: dict | None = None) -> dict:
    return {
        "layers": [
            {
                "id": "naip-water-coverage",
                "name": "NAIP 水体识别影像覆盖",
                "visible": True,
                "source": "/data/ai-webgis-agent/naip-water-coverage.geojson",
                "resultKind": "imagery_coverage",
                "datasetId": "naip_water_coverage",
                "imageryId": "naip_water_test",
                "supportedTasks": ["target_segment_water", "target_describe_view"],
            }
        ],
        "camera": {},
        "viewport": viewport
        or {
            "west": -99.120,
            "south": 47.000,
            "east": -99.118,
            "north": 47.002,
        },
    }


def test_manager_initial_dispatch_records_working_plan_state():
    update = manager_node(
        {
            "plan": _plan(),
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
        }
    )

    assert update["manager_output"]["next_agent"] == "AmapAgent"
    assert update["working_plan"]["intent"] == "加载并分析数据"
    assert update["task_queue"] == _plan()["subtasks"]
    assert update["active_task"]["agent"] == "AmapAgent"
    assert update["manager_completed_tasks"] == []
    assert update["manager_all_results"] == {}
    assert update["reviewer_feedback"] == []
    assert update["needs_user_state"] is None


def test_runtime_graph_omits_deprecated_planner_nodes():
    graph_nodes = set(build_simple_graph().get_graph().nodes)

    assert "InteractionAgent" in graph_nodes
    assert "Manager" in graph_nodes
    assert {"PlanGenerate", "PlanClarify", "PlanData", "PlanConfirm"}.isdisjoint(graph_nodes)


def test_manager_generates_initial_plan_from_executable_task(monkeypatch):
    prompts = []
    monkeypatch.setattr(manager_module, "get_all_datasets", FakeDatasetTool())
    monkeypatch.setattr(manager_module, "create_llm", lambda _name: FakeLLM(prompts))

    update = manager_node(
        {
            "messages": [HumanMessage(content="加载海淀区边界")],
            "executable_task": {
                "text": "加载海淀区边界",
                "followups": [],
                "intent": "executable_task",
            },
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
        }
    )

    assert update["plan"]["intent"] == "加载海淀区边界"
    assert update["plan_confirmed"] is True
    assert update["manager_output"]["next_agent"] == "CoderAgent"
    assert update["task_queue"][0]["input"]["dataset_id"] == "haidian_boundary"
    assert "## 当前用户请求" in prompts[0]
    assert "加载海淀区边界" in prompts[0]


@pytest.mark.parametrize(
    ("message", "expected_task_type", "expected_model", "expected_output"),
    [
        ("标注出这个区域的建筑物", "target_extract_buildings", None, "layer"),
        ("标注出这个区域的水体", "target_segment_water", "sam", "layer"),
        ("描述一下当前视角", "target_describe_view", "moondream", "summary"),
        ("用 Moondream 检查当前 NAIP 水体视角", "target_describe_view", "moondream", "summary"),
        ("用 Moondream 生成水体 GeoJSON 图层", "target_describe_view", "moondream", "layer"),
        (
            "使用 SAM 分割当前视角内的 NAIP 水体，生成水体 GeoJSON 图层并加载到地图。不要使用 Moondream，不要描述画面，只运行 SAM 水体识别。",
            "target_segment_water",
            "sam",
            "layer",
        ),
    ],
)
def test_manager_routes_target_requests_to_coder_tasks_without_llm(
    monkeypatch,
    message,
    expected_task_type,
    expected_model,
    expected_output,
):
    def fail_create_llm(_name):
        raise AssertionError("target-recognition routing should be deterministic")

    monkeypatch.setattr(manager_module, "create_llm", fail_create_llm)

    update = manager_node(
        {
            "messages": [HumanMessage(content=message)],
            "executable_task": {
                "text": message,
                "followups": [],
                "intent": "executable_task",
            },
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
        }
    )

    agent_input = update["plan"]["subtasks"][0]["input"]
    assert agent_input["task_type"] == expected_task_type
    assert agent_input["requested_output"] == expected_output
    if expected_model is None:
        assert "model" not in agent_input
    else:
        assert agent_input["model"] == expected_model
    assert update["manager_output"] is None
    assert update["needs_user_state"]["stage"] == "frontend_state_request"
    assert update["active_task"]["agent"] == "CoderAgent"
    assert manager_module.manager_router(update) == "InteractionAgent"


def test_manager_resumes_target_task_after_frontend_state():
    update = manager_node(
        {
            "plan": _target_plan("target_extract_buildings"),
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
            "frontend_state": _whu_frontend_state(),
        }
    )

    assert update["manager_output"]["next_agent"] == "CoderAgent"
    agent_input = update["manager_output"]["agent_input"]
    assert agent_input["task_type"] == "target_extract_buildings"
    assert agent_input["imagery_id"] == "whu_building_test"
    assert agent_input["coverage_layer"]["datasetId"] == "whu_building_coverage"
    assert agent_input["coverage_bounds"]["west"] < agent_input["coverage_bounds"]["east"]
    assert agent_input["viewport"] == _whu_frontend_state()["viewport"]


def test_manager_resumes_naip_water_task_after_frontend_state():
    update = manager_node(
        {
            "plan": _target_plan("target_segment_water"),
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
            "frontend_state": _naip_frontend_state(),
        }
    )

    assert update["manager_output"]["next_agent"] == "CoderAgent"
    agent_input = update["manager_output"]["agent_input"]
    assert agent_input["task_type"] == "target_segment_water"
    assert agent_input["imagery_id"] == "naip_water_test"
    assert agent_input["coverage_layer"]["datasetId"] == "naip_water_coverage"
    assert agent_input["coverage_bounds"]["west"] < agent_input["coverage_bounds"]["east"]
    assert agent_input["viewport"] == _naip_frontend_state()["viewport"]


def test_manager_clips_target_viewport_to_loaded_coverage():
    wide_viewport = {
        "west": 172.596,
        "south": -43.510,
        "east": 172.633,
        "north": -43.489,
    }

    update = manager_node(
        {
            "plan": _target_plan("target_extract_buildings"),
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
            "frontend_state": _whu_frontend_state(wide_viewport),
        }
    )

    agent_input = update["manager_output"]["agent_input"]
    assert agent_input["viewport"] == agent_input["coverage_bounds"]


def test_manager_target_task_fails_without_supported_coverage():
    update = manager_node(
        {
            "plan": _target_plan("target_segment_water"),
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
            "frontend_state": {"layers": [], "camera": {}, "viewport": {"west": 0, "south": 0, "east": 1, "north": 1}},
        }
    )

    assert update["done"] is True
    assert update["needs_final_response"] is True
    assert update["manager_output"] is None
    assert update["executor_input"]["actions"] == []
    assert "WHU" in update["executor_input"]["message"]
    assert "NAIP" in update["executor_input"]["message"]


def test_manager_target_task_fails_when_viewport_is_outside_coverage():
    update = manager_node(
        {
            "plan": _target_plan("target_extract_buildings"),
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
            "frontend_state": _whu_frontend_state({"west": 116.0, "south": 39.0, "east": 117.0, "north": 40.0}),
        }
    )

    assert update["done"] is True
    assert update["executor_input"]["actions"] == []
    assert "覆盖范围" in update["executor_input"]["message"]


def test_manager_target_task_fails_without_viewport_bounds():
    frontend_state = _whu_frontend_state()
    frontend_state["viewport"] = None

    update = manager_node(
        {
            "plan": _target_plan("target_extract_buildings"),
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
            "frontend_state": frontend_state,
        }
    )

    assert update["done"] is True
    assert update["executor_input"]["actions"] == []
    assert "视角范围" in update["executor_input"]["message"]


def test_manager_emits_needs_user_state_for_missing_data(monkeypatch):
    monkeypatch.setattr(manager_module, "get_all_datasets", FakeDatasetTool())
    monkeypatch.setattr(manager_module, "create_llm", lambda _name: FakeMissingDataLLM())

    update = manager_node(
        {
            "messages": [HumanMessage(content="分析我上传的管网数据")],
            "executable_task": {
                "text": "分析我上传的管网数据",
                "followups": [],
                "intent": "executable_task",
            },
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
        }
    )

    assert update["manager_output"] is None
    assert update["needs_user_state"]["stage"] == "data_request"
    assert update["needs_user_state"]["missing"] == ["用户上传的管网数据"]
    assert update["working_plan"]["intent"] == "分析上传数据"
    assert update["task_queue"] == []


def test_manager_cancellation_stops_future_dispatch_at_task_boundary():
    update = manager_node(
        {
            "plan": _plan(),
            "cancellation_signal": {"requested": True, "text": "取消"},
            "all_results": {"AmapAgent": {"type": "poi_search", "query": "博物馆"}},
            "active_task": {"agent": "CoderAgent"},
            "agent_output": {"success": False},
        }
    )

    assert update["manager_output"] is None
    assert update["done"] is True
    assert update["needs_final_response"] is True
    assert update["executor_input"]["actions"] == []
    assert "已取消" in update["executor_input"]["message"]
    assert update["cancellation_signal"] is None
    assert update["active_task"] is None


def test_manager_revision_replanning_isolates_stale_execution_state(monkeypatch):
    prompts = []
    monkeypatch.setattr(manager_module, "get_all_datasets", FakeDatasetTool())
    monkeypatch.setattr(manager_module, "create_llm", lambda _name: FakeRevisedLLM(prompts))

    update = manager_node(
        {
            "messages": [HumanMessage(content="加载海淀区边界")],
            "executable_task": {
                "text": "加载海淀区边界",
                "followups": ["改成加载学校点位"],
                "intent": "revision",
            },
            "revision_signal": {"requested": True, "text": "改成加载学校点位"},
            "completed_tasks": [0],
            "all_results": {"AmapAgent": {"type": "poi_search", "query": "博物馆"}},
            "last_agent": "AmapAgent",
            "agent_output": {"type": "poi_search", "query": "旧结果"},
            "review_result": "CONTINUE",
            "revision_count": 1,
        }
    )

    assert update["plan"]["intent"] == "加载学校点位"
    assert update["manager_output"]["next_agent"] == "CoderAgent"
    assert update["completed_tasks"] == []
    assert update["all_results"] == {}
    assert update["revision_count"] == 0
    assert update["revision_signal"] is None
    assert "改成加载学校点位" in prompts[0]


def test_manager_collects_result_and_advances_working_state(monkeypatch):
    monkeypatch.setattr("ai_webgis_agent.agents.manager.agent.materialize_poi_search_result", lambda _result: None)

    update = manager_node(
        {
            "plan": _plan(),
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
            "last_agent": "AmapAgent",
            "agent_output": {
                "type": "poi_search",
                "query": "博物馆",
                "pois": [],
                "total_count": 0,
            },
        }
    )

    assert update["manager_output"]["next_agent"] == "CoderAgent"
    assert update["completed_tasks"] == [0]
    assert update["manager_completed_tasks"][0]["agent"] == "AmapAgent"
    assert update["manager_completed_tasks"][0]["status"] == "completed"
    assert update["manager_all_results"]["AmapAgent"]["query"] == "博物馆"
    assert update["active_task"]["agent"] == "CoderAgent"


def test_manager_revises_remaining_queue_from_worker_result(monkeypatch):
    monkeypatch.setattr(
        "ai_webgis_agent.agents.manager.agent.materialize_poi_search_result",
        lambda _result: {
            "dataset_id": "amap_poi_abc",
            "layer_id": "amap-poi-abc",
            "layer_name": "博物馆 POI",
            "source_url": "/data/ai-webgis-agent/generated/amap-poi-abc.geojson",
            "file_path": "D:/tmp/amap-poi-abc.geojson",
            "feature_count": 1,
        },
    )

    update = manager_node(
        {
            "plan": _plan(),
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
    )

    revised_input = update["task_queue"][1]["input"]
    assert revised_input["dataset_id"] == "amap_poi_abc"
    assert revised_input["input_geojson"] == "D:/tmp/amap-poi-abc.geojson"
    assert update["manager_output"]["agent_input"] == revised_input


def test_manager_revision_records_reviewer_feedback_without_advancing_task():
    update = manager_node(
        {
            "plan": _plan(),
            "completed_tasks": [],
            "all_results": {},
            "review_result": "REVISION",
            "revision_count": 0,
            "last_agent": "CoderAgent",
            "active_task": {
                "agent": "CoderAgent",
                "description": "生成缓冲区",
                "input": {"task_type": "buffer_analysis", "dataset_id": "amap_poi_abc"},
            },
            "agent_output": {"success": False},
        }
    )

    assert update["manager_output"]["next_agent"] == "CoderAgent"
    assert update["manager_output"]["agent_input"]["dataset_id"] == "amap_poi_abc"
    assert update["completed_tasks"] == []
    assert update["revision_count"] == 1
    assert update["reviewer_feedback"][0]["agent"] == "CoderAgent"
    assert update["reviewer_feedback"][0]["result"] == "REVISION"


def test_manager_revision_budget_skip_records_completed_task():
    update = manager_node(
        {
            "plan": _plan(),
            "completed_tasks": [],
            "all_results": {},
            "review_result": "REVISION",
            "revision_count": MAX_REVISIONS,
            "last_agent": "CoderAgent",
            "agent_output": {"success": False},
        }
    )

    assert update["completed_tasks"] == [0]
    assert update["manager_completed_tasks"][0]["status"] == "skipped_after_revision_budget"
    assert update["reviewer_feedback"][0]["revision_count"] == MAX_REVISIONS + 1
