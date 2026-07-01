from types import SimpleNamespace

from langchain_core.messages import HumanMessage

from geolens.agents.interaction import agent as interaction_module
from geolens.agents.manager import agent as manager_module
from geolens.agents.manager import build_executor_input, manager_node
from geolens.modules.langgraph_api.service import _build_dataset_selection_update
from geolens.repositories import DatasetMetadata
from geolens.schemas import GeoJsonLayerStyle, MapBounds


class FakeDatasetTool:
    def __init__(self, datasets: list[dict] | None = None) -> None:
        self.datasets = datasets or [
            {
                "id": "haidian_boundary",
                "name": "海淀区边界",
                "geometry_type": "polygon",
                "source_type": "static",
                "feature_count": 1,
            },
            {
                "id": "haidian_school_poi",
                "name": "海淀区学校 POI",
                "geometry_type": "point",
                "source_type": "static",
                "feature_count": 3,
            },
        ]

    def invoke(self, _args):
        return self.datasets


class FakeInventoryEntry:
    def __init__(self, dataset: DatasetMetadata) -> None:
        self.dataset = dataset

    def to_dataset_metadata(self) -> DatasetMetadata:
        return self.dataset


class FakeInventory:
    def __init__(self, datasets: list[DatasetMetadata]) -> None:
        self.datasets = {dataset.id: dataset for dataset in datasets}

    def get(self, dataset_id: str) -> FakeInventoryEntry:
        return FakeInventoryEntry(self.datasets[dataset_id])


class FakeLLM:
    def __init__(self, content: str, prompts: list[str] | None = None):
        self.content = content
        self.prompts = prompts if prompts is not None else []

    def invoke(self, messages):
        self.prompts.append(messages[0].content)
        return SimpleNamespace(content=self.content)


def _style() -> GeoJsonLayerStyle:
    return GeoJsonLayerStyle(
        strokeColor="#2563EB",
        fillColor="#F59E0B",
        strokeWidth=2,
        fillOpacity=0.32,
    )


def _bounds() -> MapBounds:
    return MapBounds(west=116.0, south=39.8, east=116.4, north=40.2)


def _dataset(tmp_path, dataset_id: str, source_type: str) -> DatasetMetadata:
    area = "uploads" if source_type == "uploaded" else source_type
    file_path = tmp_path / area / f"{dataset_id}.geojson"
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    return DatasetMetadata(
        id=dataset_id,
        layer_id=dataset_id.replace("_", "-"),
        name=f"{dataset_id} layer",
        description="demo regression fixture",
        geometry_type="polygon",
        source_url=f"/data/ai-webgis-agent/{area}/{dataset_id}.geojson",
        file_path=file_path,
        style=_style(),
        bounds=_bounds(),
        source_type=source_type,
        feature_count=1,
    )


def _selection_state(dataset_id: str, source_type: str) -> dict:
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


def _llm_plan(intent: str, subtasks: list[dict]) -> str:
    import json

    return "```json\n" + json.dumps(
        {
            "intent": intent,
            "resources": {"available": [], "missing": []},
            "subtasks": subtasks,
        },
        ensure_ascii=False,
    ) + "\n```"


def test_dataset_listing_builds_inline_selection_card(monkeypatch):
    monkeypatch.setattr(interaction_module, "get_all_datasets", FakeDatasetTool())
    import json as _json

    monkeypatch.setattr(
        interaction_module,
        "create_llm",
        lambda _name: FakeLLM(
            "```json\n"
            + _json.dumps(
                {"clarity": "data_or_capability_question", "detailed_spec": {}, "options": [], "reply_text": ""},
                ensure_ascii=False,
            )
            + "\n```"
        ),
    )

    update = interaction_module.interaction_node(
        {"messages": [HumanMessage(content="列出可用数据")]}
    )

    card = next(entry for entry in update["timeline"] if entry["kind"] == "interaction_card")
    assert update["interaction_route"] == "END"
    assert card["decision_kind"] == "dataset_selection"
    assert {option["id"] for option in card["options"]} == {
        "haidian_boundary",
        "haidian_school_poi",
    }
    assert all(option["value"]["source_type"] == "static" for option in card["options"])


def test_dataset_selection_card_loads_static_uploaded_and_generated_datasets(tmp_path):
    datasets = [
        _dataset(tmp_path, "haidian_boundary", "static"),
        _dataset(tmp_path, "uploaded_schools", "uploaded"),
        _dataset(tmp_path, "generated_buffer", "generated"),
    ]
    inventory = FakeInventory(datasets)

    for dataset in datasets:
        update = _build_dataset_selection_update(
            {
                "card_id": f"card-{dataset.id}",
                "prompt_id": "dataset-selection",
                "decision_kind": "dataset_selection",
                "option_id": dataset.id,
            },
            _selection_state(dataset.id, dataset.source_type),
            inventory=inventory,
        )

        load_action = update["map_actions"][0]
        assert update["timeline"][0]["status"] == "resolved"
        assert load_action["type"] == "load_geojson_layer"
        assert load_action["source"]["url"] == dataset.source_url
        assert load_action["source"]["metadata"]["datasetId"] == dataset.id
        if dataset.source_type == "generated":
            assert load_action["source"]["metadata"]["resultKind"] == "generated_analysis"
            assert load_action["source"]["metadata"]["generated"] is True
        assert update["map_actions"][1]["type"] == "fit_bounds"


def test_amap_poi_search_keeps_one_batch_action_without_live_service():
    executor_input = build_executor_input(
        {
            "AmapAgent": {
                "type": "poi_search",
                "query": "博物馆",
                "location": "成都",
                "pois": [
                    {"id": "museum-1", "name": "成都博物馆", "location": "104.063,30.659"},
                    {"id": "museum-2", "name": "四川博物院", "location": "104.033,30.659"},
                ],
                "total_count": 2,
            }
        },
        {},
    )

    assert [action["type"] for action in executor_input["actions"]] == ["poi_search_result"]
    assert executor_input["actions"][0]["layerName"] == "博物馆 POI"


def test_generated_poi_reuse_feeds_coder_buffer_followup(monkeypatch):
    monkeypatch.setattr(
        manager_module,
        "materialize_poi_search_result",
        lambda _result: {
            "dataset_id": "amap_poi_fixture",
            "layer_id": "amap-poi-fixture",
            "layer_name": "博物馆 POI",
            "source_url": "/data/ai-webgis-agent/generated/amap-poi-fixture.geojson",
            "file_path": "D:/tmp/amap-poi-fixture.geojson",
            "feature_count": 2,
            "bounds": {"west": 104.0, "south": 30.6, "east": 104.1, "north": 30.7},
        },
    )
    plan = {
        "intent": "找成都博物馆，并给每个博物馆做 1 公里缓冲区",
        "subtasks": [
            {"agent": "AmapAgent", "description": "搜索成都博物馆", "input": {"task_type": "poi_search", "query": "博物馆"}},
            {"agent": "CoderAgent", "description": "生成缓冲区", "input": {"task_type": "buffer_analysis", "dataset_id": "poi_search_result"}},
        ],
    }

    dispatch = manager_node(
        {"plan": plan, "completed_tasks": [], "all_results": {}, "review_result": "CONTINUE"}
    )
    followup = manager_node(
        {
            **dispatch,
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

    assert followup["manager_output"]["next_agent"] == "CoderAgent"
    assert followup["manager_output"]["agent_input"]["dataset_id"] == "amap_poi_fixture"
    assert followup["manager_output"]["agent_input"]["input_source_url"].endswith("amap-poi-fixture.geojson")

    finished = manager_node(
        {
            **followup,
            "plan": plan,
            "last_agent": "CoderAgent",
            "agent_output": {
                "success": True,
                "input_dataset_id": "amap_poi_fixture",
                "output_layers": [
                    {
                        "url": "/data/ai-webgis-agent/generated/run-amap-poi-fixture-buffer.geojson",
                        "layer_id": "amap-poi-fixture-buffer",
                        "layer_name": "博物馆 1000 米缓冲区",
                        "source_metadata": {
                            "resultKind": "generated_analysis",
                            "datasetId": "amap_poi_fixture",
                            "generated": True,
                        },
                    }
                ],
            },
            "review_result": "CONTINUE",
        }
    )

    actions = finished["executor_input"]["actions"]
    assert [action["type"] for action in actions] == ["load_geojson_layer", "load_geojson_layer"]
    assert actions[0]["source_url"].endswith("amap-poi-fixture.geojson")
    assert actions[1]["source_metadata"]["datasetId"] == "amap_poi_fixture"


def test_interaction_boundaries_cover_clarification_revision_cancellation_and_final_text():
    clarification = interaction_module.interaction_node(
        {
            "messages": [HumanMessage(content="加载海淀区边界")],
            "pending_prompt": {"decision_kind": "clarification"},
            "current_user_message": "加载数据",
        }
    )
    assert clarification["current_user_turn"]["intent"] == "clarification_answer"
    assert clarification["executable_task"]["text"] == "加载数据"

    revision = interaction_module.interaction_node(
        {
            "messages": [HumanMessage(content="改成加载学校点位")],
            "pending_prompt": {"decision_kind": "confirmation"},
            "current_user_message": "加载海淀区边界",
            "plan": {"intent": "加载海淀区边界"},
            "plan_confirmed": False,
        }
    )
    assert revision["current_user_turn"]["intent"] == "revision"
    assert revision["revision_signal"]["requested"] is True

    cancellation = interaction_module.interaction_node(
        {
            "messages": [HumanMessage(content="取消")],
            "plan": {"intent": "找成都博物馆"},
            "task_queue": [{"agent": "AmapAgent"}],
            "active_task": {"agent": "AmapAgent"},
            "done": False,
        }
    )
    assert cancellation["cancellation_signal"]["requested"] is True
    assert cancellation["guardrails"]["cancelled"] is True

    final = interaction_module.interaction_node(
        {
            "needs_final_response": True,
            "executor_input": {"message": "执行了 1 个操作: poi_search_result"},
            "map_actions": [
                {
                    "type": "poi_search_result",
                    "query": "博物馆",
                    "pois": [{"name": "成都博物馆", "location": "104.063,30.659"}],
                    "total_count": 1,
                }
            ],
        }
    )
    assert final["interaction_route"] == "END"
    assert "地图已更新" in final["final_user_response"]
    assert final["timeline"][0]["kind"] == "assistant_text"
