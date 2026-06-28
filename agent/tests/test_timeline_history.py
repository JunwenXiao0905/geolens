from ai_webgis_agent.agents.graph.state import merge_timeline


def test_timeline_replay_replaces_generated_map_actions_by_id():
    original = [
        {"id": "user-1", "kind": "user", "content": "加载生成数据"},
        {
            "id": "exec-action-abc-0",
            "kind": "map_action",
            "action": {
                "type": "load_geojson_layer",
                "source": {
                    "url": "/data/ai-webgis-agent/generated/result.geojson",
                    "metadata": {"resultKind": "generated_analysis", "datasetId": "generated_result"},
                },
            },
        },
    ]
    replayed = [
        {
            "id": "exec-action-abc-0",
            "kind": "map_action",
            "action": {
                "type": "load_geojson_layer",
                "source": {
                    "url": "/data/ai-webgis-agent/generated/result.geojson",
                    "metadata": {"resultKind": "generated_analysis", "datasetId": "generated_result"},
                },
                "bounds": {"west": 1, "south": 2, "east": 3, "north": 4},
            },
        },
        {"id": "final-msg-abc", "kind": "assistant_text", "content": "地图已更新。"},
    ]

    merged = merge_timeline(original, replayed)

    assert [entry["id"] for entry in merged] == ["user-1", "exec-action-abc-0", "final-msg-abc"]
    assert merged[1]["action"]["bounds"]["east"] == 3
    assert len([entry for entry in merged if entry["id"] == "exec-action-abc-0"]) == 1


def test_timeline_replay_restores_interaction_cards_without_duplicate_prompts():
    original = [
        {"id": "asst-1", "kind": "assistant_text", "content": "当前可以使用这些数据："},
        {
            "id": "card-dataset-selection",
            "kind": "interaction_card",
            "prompt_id": "dataset-selection",
            "decision_kind": "dataset_selection",
            "question": "要把哪个数据集加载到地图？",
            "options": [
                {"id": "generated_result", "label": "生成结果", "value": {"dataset_id": "generated_result"}}
            ],
            "status": "pending",
        },
    ]
    resolved_replay = [
        {
            "id": "card-dataset-selection",
            "kind": "interaction_card",
            "prompt_id": "dataset-selection",
            "decision_kind": "dataset_selection",
            "question": "要把哪个数据集加载到地图？",
            "options": [
                {"id": "generated_result", "label": "生成结果", "value": {"dataset_id": "generated_result"}}
            ],
            "status": "resolved",
            "selected_option_id": "generated_result",
        }
    ]

    merged = merge_timeline(original, resolved_replay)

    assert len(merged) == 2
    assert merged[1]["status"] == "resolved"
    assert merged[1]["selected_option_id"] == "generated_result"
