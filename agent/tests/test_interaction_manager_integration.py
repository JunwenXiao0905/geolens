from types import SimpleNamespace

from langchain_core.messages import HumanMessage

from ai_webgis_agent.agents.interaction import agent as interaction_module
from ai_webgis_agent.agents.manager import agent as manager_module
from ai_webgis_agent.agents.manager import manager_node
from ai_webgis_agent.modules.langgraph_api.service import _build_dataset_selection_update
from ai_webgis_agent.repositories import DatasetMetadata
from ai_webgis_agent.schemas import GeoJsonLayerStyle, MapBounds


class FakeDatasetTool:
    def invoke(self, _args):
        return [
            {"id": "haidian_boundary", "name": "海淀区边界", "geometry_type": "polygon", "source_type": "static"},
            {"id": "haidian_school_poi", "name": "海淀学校点位", "geometry_type": "point", "source_type": "static"},
        ]


class FakeLLM:
    def __init__(self, content: str, prompts: list[str] | None = None):
        self.content = content
        self.prompts = prompts if prompts is not None else []

    def invoke(self, messages):
        self.prompts.append(messages[0].content)
        return SimpleNamespace(content=self.content)


class FakeInventoryEntry:
    def __init__(self, dataset: DatasetMetadata) -> None:
        self.dataset = dataset

    def to_dataset_metadata(self) -> DatasetMetadata:
        return self.dataset


class FakeInventory:
    def __init__(self, dataset: DatasetMetadata) -> None:
        self.dataset = dataset

    def get(self, dataset_id: str) -> FakeInventoryEntry:
        assert dataset_id == self.dataset.id
        return FakeInventoryEntry(self.dataset)


def _llm_plan(intent: str, subtasks: list[dict], resources: dict | None = None) -> str:
    import json

    return "```json\n" + json.dumps(
        {
            "intent": intent,
            "resources": resources or {"available": [], "missing": []},
            "subtasks": subtasks,
        },
        ensure_ascii=False,
    ) + "\n```"


def _understand_response(*, clarity: str, detailed_spec: dict | None = None, options: list | None = None, reply_text: str = "") -> str:
    import json

    return "```json\n" + json.dumps(
        {"clarity": clarity, "detailed_spec": detailed_spec or {}, "options": options or [], "reply_text": reply_text},
        ensure_ascii=False,
    ) + "\n```"


def _dataset(tmp_path, dataset_id: str, source_type: str) -> DatasetMetadata:
    area = "uploads" if source_type == "uploaded" else source_type if source_type in {"static", "generated"} else "static"
    file_path = tmp_path / f"{dataset_id}.geojson"
    file_path.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    return DatasetMetadata(
        id=dataset_id,
        layer_id=dataset_id.replace("_", "-"),
        name=f"{dataset_id} layer",
        description="integration fixture",
        geometry_type="polygon",
        source_url=f"/data/ai-webgis-agent/{area}/{dataset_id}.geojson",
        file_path=file_path,
        style=GeoJsonLayerStyle(
            strokeColor="#2563EB",
            fillColor="#F59E0B",
            strokeWidth=2,
            fillOpacity=0.32,
        ),
        bounds=MapBounds(west=116.0, south=39.8, east=116.4, north=40.2),
        source_type=source_type,
    )


def _dataset_selection_state(dataset_id: str, source_type: str) -> dict:
    return {
        "timeline": [
            {
                "id": f"card-{dataset_id}",
                "kind": "interaction_card",
                "prompt_id": "dataset-selection",
                "decision_kind": "dataset_selection",
                "question": "要把哪个数据集加载到地图？",
                "options": [
                    {
                        "id": dataset_id,
                        "label": dataset_id,
                        "value": {"dataset_id": dataset_id, "source_type": source_type},
                    }
                ],
                "status": "pending",
            }
        ],
        "map_actions": [],
    }


def test_simple_poi_search_flow_produces_executor_poi_action(monkeypatch):
    monkeypatch.setattr(manager_module, "get_all_datasets", FakeDatasetTool())
    monkeypatch.setattr(
        manager_module,
        "create_llm",
        lambda _name: FakeLLM(
            _llm_plan(
                "找成都博物馆",
                [{"agent": "AmapAgent", "description": "搜索成都博物馆", "input": {"task_type": "poi_search", "query": "博物馆", "city": "成都"}}],
            )
        ),
    )
    monkeypatch.setattr(
        interaction_module,
        "create_llm",
        lambda _name: FakeLLM(
            _understand_response(
                clarity="clear",
                detailed_spec={"summary": "找成都博物馆并标在地图上", "task_type": "poi_search", "targets": ["博物馆"], "area": "成都"},
            )
        ),
    )

    initial_state = {"messages": [HumanMessage(content="找成都博物馆并标在地图上")]}
    interaction_update = interaction_module.interaction_node(initial_state)
    manager_state = {**initial_state, **interaction_update, "completed_tasks": [], "all_results": {}, "review_result": "CONTINUE", "revision_count": 0}

    dispatch = manager_node(manager_state)
    assert dispatch["manager_output"]["next_agent"] == "AmapAgent"

    finished = manager_node(
        {
            **manager_state,
            **dispatch,
            "last_agent": "AmapAgent",
            "agent_output": {
                "type": "poi_search",
                "query": "博物馆",
                "location": "成都",
                "pois": [{"id": "museum-1", "name": "成都博物馆", "location": "104.063,30.659"}],
                "total_count": 1,
            },
            "review_result": "CONTINUE",
        }
    )

    assert finished["manager_output"]["next_agent"] == "Executor"
    assert finished["executor_input"]["actions"][0]["type"] == "poi_search_result"
    assert finished["executor_input"]["actions"][0]["pois"][0]["name"] == "成都博物馆"


def test_poi_buffer_flow_materializes_poi_and_loads_generated_layer(monkeypatch):
    monkeypatch.setattr(
        manager_module,
        "materialize_poi_search_result",
        lambda _result: {
            "dataset_id": "amap_poi_abc",
            "layer_id": "amap-poi-abc",
            "layer_name": "博物馆 POI",
            "source_url": "/data/ai-webgis-agent/generated/amap-poi-abc.geojson",
            "file_path": "D:/tmp/amap-poi-abc.geojson",
            "feature_count": 1,
        },
    )
    plan = {
        "intent": "找成都博物馆并做缓冲区",
        "subtasks": [
            {"agent": "AmapAgent", "description": "搜索博物馆", "input": {"task_type": "poi_search", "query": "博物馆"}},
            {"agent": "CoderAgent", "description": "生成缓冲区", "input": {"task_type": "buffer_analysis", "dataset_id": "poi_search_result"}},
        ],
    }

    first = manager_node({"plan": plan, "completed_tasks": [], "all_results": {}, "review_result": "CONTINUE", "revision_count": 0})
    second = manager_node(
        {
            **first,
            "plan": plan,
            "last_agent": "AmapAgent",
            "agent_output": {
                "type": "poi_search",
                "query": "博物馆",
                "pois": [{"id": "museum-1", "name": "成都博物馆", "location": "104.063,30.659"}],
                "total_count": 1,
            },
            "review_result": "CONTINUE",
        }
    )

    assert second["manager_output"]["next_agent"] == "CoderAgent"
    assert second["manager_output"]["agent_input"]["dataset_id"] == "amap_poi_abc"

    finished = manager_node(
        {
            **second,
            "plan": plan,
            "last_agent": "CoderAgent",
            "agent_output": {
                "success": True,
                "input_dataset_id": "amap_poi_abc",
                "output_layers": [
                    {
                        "url": "/data/ai-webgis-agent/generated/run-amap_poi_abc-buffer.geojson",
                        "layer_id": "amap-poi-abc-buffer",
                        "layer_name": "博物馆缓冲区",
                        "source_metadata": {"datasetId": "amap_poi_abc", "generated": True},
                    }
                ],
            },
            "review_result": "CONTINUE",
        }
    )

    assert [action["type"] for action in finished["executor_input"]["actions"]] == ["load_geojson_layer", "load_geojson_layer"]
    assert finished["executor_input"]["actions"][0]["source_url"].endswith("amap-poi-abc.geojson")
    assert finished["executor_input"]["actions"][1]["layer_id"] == "amap-poi-abc-buffer"


def test_dataset_selection_card_loads_static_uploaded_and_generated_datasets(tmp_path):
    for source_type, dataset_id in [
        ("static", "haidian_boundary"),
        ("uploaded", "uploaded_schools"),
        ("generated", "generated_buffer"),
    ]:
        area = "uploads" if source_type == "uploaded" else source_type
        update = _build_dataset_selection_update(
            {
                "card_id": f"card-{dataset_id}",
                "prompt_id": "dataset-selection",
                "decision_kind": "dataset_selection",
                "option_id": dataset_id,
            },
            _dataset_selection_state(dataset_id, source_type),
            inventory=FakeInventory(_dataset(tmp_path, dataset_id, source_type)),
        )

        assert update["timeline"][0]["status"] == "resolved"
        assert update["map_actions"][0]["type"] == "load_geojson_layer"
        assert update["map_actions"][0]["source"]["url"].startswith(f"/data/ai-webgis-agent/{area}/")
        assert update["map_actions"][1]["type"] == "fit_bounds"


def test_clarification_confirmation_revision_and_cancellation_resume_through_interaction_and_manager(monkeypatch):
    prompts: list[str] = []
    monkeypatch.setattr(manager_module, "get_all_datasets", FakeDatasetTool())
    monkeypatch.setattr(
        manager_module,
        "create_llm",
        lambda _name: FakeLLM(
            _llm_plan(
                "加载海淀区边界",
                [{"agent": "CoderAgent", "description": "加载海淀区边界", "input": {"task_type": "data_export", "dataset_id": "haidian_boundary"}}],
                {"available": ["haidian_boundary"], "missing": []},
            ),
            prompts,
        ),
    )

    clarification_update = interaction_module.interaction_node(
        {
            "messages": [HumanMessage(content="加载数据"), HumanMessage(content="加载海淀区边界")],
            "current_user_message": "加载数据",
            "pending_prompt": {"decision_kind": "clarification"},
        }
    )
    assert clarification_update["current_user_turn"]["intent"] == "clarification_answer"
    planned = manager_node({**clarification_update, "messages": [HumanMessage(content="加载数据")], "completed_tasks": [], "all_results": {}})
    assert planned["manager_output"]["next_agent"] == "CoderAgent"
    assert "加载海淀区边界" in prompts[0]

    confirmation_update = interaction_module.interaction_node(
        {
            "messages": [HumanMessage(content="确认")],
            "current_user_message": "加载海淀区边界",
            "pending_prompt": {"decision_kind": "confirmation"},
            "plan": planned["plan"],
            "plan_confirmed": False,
        }
    )
    confirmed = manager_node({**planned, **confirmation_update})
    assert confirmed["manager_output"]["next_agent"] == "CoderAgent"

    revision_update = interaction_module.interaction_node(
        {
            "messages": [HumanMessage(content="加载海淀区边界")],
            "current_user_message": "加载海淀区边界",
            "plan": planned["plan"],
            "plan_confirmed": True,
            "task_queue": planned["task_queue"],
            "active_task": planned["active_task"],
            "resolved_user_decision": {
                "decision_kind": "revision",
                "option_id": "revise",
                "resume_text": "改成加载学校点位",
            },
        }
    )
    assert revision_update["interaction_route"] == "Manager"
    assert revision_update["revision_signal"]["requested"] is True

    cancellation_update = interaction_module.interaction_node(
        {
            "messages": [HumanMessage(content="加载海淀区边界"), HumanMessage(content="取消")],
            "current_user_message": "加载海淀区边界",
            "plan": planned["plan"],
            "plan_confirmed": True,
            "task_queue": planned["task_queue"],
            "active_task": planned["active_task"],
            "done": False,
        }
    )
    cancelled = manager_node({**planned, **cancellation_update})
    final = interaction_module.interaction_node(cancelled)
    assert cancelled["done"] is True
    assert final["interaction_route"] == "END"
    assert "已取消" in final["final_user_response"]
