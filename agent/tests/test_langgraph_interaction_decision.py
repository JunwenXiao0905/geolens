import pytest

from ai_webgis_agent.implementations.dataset_access import get_dataset
from ai_webgis_agent.modules.langgraph_api.service import (
    _build_dataset_selection_update,
    _build_interaction_decision_run_input,
    _resolve_interaction_card_decision,
)
from ai_webgis_agent.modules.langgraph_api.router import delete_thread
from ai_webgis_agent.repositories import DatasetMetadata
from ai_webgis_agent.schemas import GeoJsonLayerStyle, MapBounds


class FakeInventoryEntry:
    def __init__(self, dataset: DatasetMetadata) -> None:
        self.dataset = dataset

    def to_dataset_metadata(self) -> DatasetMetadata:
        return self.dataset


class FakeInventory:
    def __init__(self, dataset: DatasetMetadata) -> None:
        self.dataset = dataset

    def get(self, dataset_id: str) -> FakeInventoryEntry:
        if dataset_id != self.dataset.id:
            raise ValueError(f"Unknown dataset: {dataset_id}")
        return FakeInventoryEntry(self.dataset)


def _dataset(tmp_path) -> DatasetMetadata:
    file_path = tmp_path / "boundary.geojson"
    file_path.write_text('{"type":"FeatureCollection","features":[]}', encoding="utf-8")
    return DatasetMetadata(
        id="haidian_boundary",
        layer_id="haidian-boundary",
        name="北京市海淀区边界",
        description="示例边界。",
        geometry_type="polygon",
        source_url="/data/ai-webgis-agent/static/boundary.geojson",
        file_path=file_path,
        style=GeoJsonLayerStyle(
            strokeColor="#EF4444",
            fillColor="#F97316",
            strokeWidth=5,
            fillOpacity=0.35,
        ),
        bounds=MapBounds(west=116.0, south=39.8, east=116.4, north=40.2),
        source_type="static",
    )


def _state() -> dict:
    return {
        "timeline": [
            {
                "id": "card-dataset-selection",
                "kind": "interaction_card",
                "prompt_id": "dataset-selection",
                "decision_kind": "dataset_selection",
                "question": "要把哪个数据集加载到地图？",
                "options": [
                    {
                        "id": "haidian_boundary",
                        "label": "北京市海淀区边界",
                        "value": {"dataset_id": "haidian_boundary", "source_type": "static"},
                    }
                ],
                "status": "pending",
            }
        ],
        "map_actions": [],
    }


def _selection_state_for_dataset(dataset_id: str) -> dict:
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
                        "value": {"dataset_id": dataset_id, "source_type": "static"},
                    }
                ],
                "status": "pending",
            }
        ],
        "map_actions": [],
    }


def test_dataset_selection_decision_resolves_card_and_emits_trusted_actions(tmp_path):
    update = _build_dataset_selection_update(
        {
            "card_id": "card-dataset-selection",
            "prompt_id": "dataset-selection",
            "decision_kind": "dataset_selection",
            "option_id": "haidian_boundary",
        },
        _state(),
        inventory=FakeInventory(_dataset(tmp_path)),
    )

    resolved_card = update["timeline"][0]
    assert resolved_card["status"] == "resolved"
    assert resolved_card["selected_option_id"] == "haidian_boundary"

    load_action = update["map_actions"][0]
    assert load_action["type"] == "load_geojson_layer"
    assert load_action["source"]["metadata"]["datasetId"] == "haidian_boundary"
    assert load_action["source"]["url"] == "/data/ai-webgis-agent/static/boundary.geojson"
    assert update["map_actions"][1]["type"] == "fit_bounds"


def test_dataset_selection_decision_preserves_coverage_metadata():
    dataset = get_dataset("whu_building_coverage")
    update = _build_dataset_selection_update(
        {
            "card_id": "card-whu_building_coverage",
            "prompt_id": "dataset-selection",
            "decision_kind": "dataset_selection",
            "option_id": "whu_building_coverage",
        },
        _selection_state_for_dataset("whu_building_coverage"),
        inventory=FakeInventory(dataset),
    )

    load_action = update["map_actions"][0]
    assert [action["type"] for action in update["map_actions"]] == ["load_geojson_layer", "fit_bounds"]
    assert load_action["source"]["metadata"] == {
        "datasetId": "whu_building_coverage",
        "resultKind": "imagery_coverage",
        "imageryId": "whu_building_test",
        "supportedTasks": ["target_extract_buildings", "target_describe_view"],
    }


def test_dataset_selection_decision_replays_runtime_action_without_inventory():
    runtime_action = {
        "type": "poi_search_result",
        "layerId": "poi-abc",
        "layerName": "博物馆 POI",
        "query": "博物馆",
        "location": "成都",
        "pois": [{"id": "museum-1", "name": "成都博物馆", "location": "104.063,30.659"}],
        "total_count": 12,
        "limit": 1,
        "page": 1,
    }
    update = _build_dataset_selection_update(
        {
            "card_id": "card-runtime-selection",
            "prompt_id": "dataset-selection",
            "decision_kind": "dataset_selection",
            "option_id": "runtime-poi-abc",
        },
        {
            "timeline": [
                {
                    "id": "card-runtime-selection",
                    "kind": "interaction_card",
                    "prompt_id": "dataset-selection",
                    "decision_kind": "dataset_selection",
                    "question": "要把哪个数据集加载到地图？",
                    "options": [
                        {
                            "id": "runtime-poi-abc",
                            "label": "博物馆 POI",
                            "value": {"runtime_action": runtime_action},
                        }
                    ],
                    "status": "pending",
                }
            ],
            "map_actions": [],
        },
    )

    assert update["timeline"][0]["status"] == "resolved"
    assert update["timeline"][0]["detail"] == "已选择：博物馆 POI"
    assert update["map_actions"] == [runtime_action]
    assert update["timeline"][2]["kind"] == "map_action"
    assert update["timeline"][2]["action"]["layerId"] == "poi-abc"


def test_dataset_selection_decision_rejects_unknown_card_option(tmp_path):
    with pytest.raises(ValueError, match="选项无效"):
        _build_dataset_selection_update(
            {
                "card_id": "card-dataset-selection",
                "prompt_id": "dataset-selection",
                "decision_kind": "dataset_selection",
                "option_id": "unknown",
            },
            _state(),
            inventory=FakeInventory(_dataset(tmp_path)),
        )


def test_non_dataset_card_decision_resolves_from_pending_interrupt_card():
    resolved_card, resume_text = _resolve_interaction_card_decision(
        {
            "card_id": "card-plan-confirmation",
            "prompt_id": "plan-confirmation",
            "decision_kind": "confirmation",
            "option_id": "confirm",
        },
        {"timeline": []},
        interrupt_cards=[
            {
                "id": "card-plan-confirmation",
                "kind": "interaction_card",
                "prompt_id": "plan-confirmation",
                "decision_kind": "confirmation",
                "question": "确认执行该方案？",
                "options": [
                    {"id": "confirm", "label": "开始执行", "value": {"resume": "确认"}},
                    {"id": "revise", "label": "修改方案", "value": {"resume": ""}},
                ],
                "status": "pending",
            }
        ],
    )

    assert resolved_card["status"] == "resolved"
    assert resolved_card["selected_option_id"] == "confirm"
    assert resume_text == "确认"


def test_non_interrupt_card_decision_builds_interaction_agent_input():
    run_input = _build_interaction_decision_run_input(
        decision={
            "card_id": "card-clarification",
            "prompt_id": "intent-clarification",
            "decision_kind": "clarification",
            "option_id": "describe_task",
            "value": {"resume": "加载海淀区边界"},
        },
        resolved_card={
            "id": "card-clarification",
            "kind": "interaction_card",
            "prompt_id": "intent-clarification",
            "decision_kind": "clarification",
            "question": "你想执行什么具体的 GIS 操作？",
            "options": [{"id": "describe_task", "label": "补充操作目标"}],
            "status": "resolved",
            "selected_option_id": "describe_task",
        },
        resume_text="加载海淀区边界",
    )

    assert run_input["messages"] == [{"role": "user", "content": "[澄清] 加载海淀区边界"}]
    assert run_input["pending_prompt"] is None
    assert run_input["resolved_user_decision"]["decision_kind"] == "clarification"
    assert run_input["timeline"][0]["status"] == "resolved"
    assert run_input["timeline"][1]["kind"] == "user"


def test_non_dataset_card_decision_rejects_untrusted_option():
    with pytest.raises(ValueError, match="选项无效"):
        _resolve_interaction_card_decision(
            {
                "card_id": "card-plan-confirmation",
                "prompt_id": "plan-confirmation",
                "decision_kind": "confirmation",
                "option_id": "unknown",
            },
            {"timeline": []},
            interrupt_cards=[
                {
                    "id": "card-plan-confirmation",
                    "kind": "interaction_card",
                    "prompt_id": "plan-confirmation",
                    "decision_kind": "confirmation",
                    "question": "确认执行该方案？",
                    "options": [{"id": "confirm", "label": "开始执行", "value": {"resume": "确认"}}],
                    "status": "pending",
                }
            ],
        )


@pytest.mark.asyncio
async def test_delete_thread_removes_checkpointer_state(monkeypatch):
    class FakeCheckpointer:
        def __init__(self) -> None:
            self.deleted_thread_ids: list[str] = []

        async def adelete_thread(self, thread_id: str) -> None:
            self.deleted_thread_ids.append(thread_id)

    checkpointer = FakeCheckpointer()

    async def fake_ensure_checkpointer_ready():
        return checkpointer

    monkeypatch.setattr(
        "ai_webgis_agent.dependencies.ensure_checkpointer_ready",
        fake_ensure_checkpointer_ready,
    )

    response = await delete_thread("thread-123")

    assert response == {"status": "deleted", "thread_id": "thread-123"}
    assert checkpointer.deleted_thread_ids == ["thread-123"]
