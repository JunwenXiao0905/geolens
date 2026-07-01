from types import SimpleNamespace

from langchain_core.messages import HumanMessage

from geolens.agents.interaction import agent as interaction_module


class FakeDatasetTool:
    def __init__(self, datasets):
        self.datasets = datasets

    def invoke(self, _args):
        return self.datasets


class _FakeLLM:
    def __init__(self, content):
        self.content = content

    def invoke(self, _messages):
        return SimpleNamespace(content=self.content)


def _understand_response(*, clarity, detailed_spec=None, options=None, reply_text=""):
    import json as _json

    return "```json\n" + _json.dumps(
        {"clarity": clarity, "detailed_spec": detailed_spec or {}, "options": options or [], "reply_text": reply_text},
        ensure_ascii=False,
    ) + "\n```"


def test_interaction_classifies_supported_turn_types():
    # 数据清单类提问不再由 classify_turn 关键字判定(已统一交 LLM);此处只验控制流 intent。
    assert interaction_module.classify_turn({"messages": [HumanMessage(content="加载海淀区边界")]})[
        "intent"
    ] == "executable_task"
    assert interaction_module.classify_turn({"messages": [HumanMessage(content="确认")]})[
        "intent"
    ] == "confirmation_answer"
    assert interaction_module.classify_turn({"messages": [HumanMessage(content="改成学校数据")]})[
        "intent"
    ] == "revision"
    assert interaction_module.classify_turn({"messages": [HumanMessage(content="取消")]})[
        "intent"
    ] == "cancellation"


def test_pending_prompt_builder_supports_controlled_interaction_card_kinds():
    for decision_kind in [
        "dataset_selection",
        "clarification",
        "confirmation",
        "revision",
        "cancellation",
    ]:
        prompt = interaction_module.build_pending_prompt(
            prompt_id=f"{decision_kind}-prompt",
            decision_kind=decision_kind,
            question="请选择",
            options=[{"id": "ok", "label": "确定"}],
        )

        assert prompt["decision_kind"] == decision_kind
        assert prompt["options"][0]["id"] == "ok"


def test_confirmation_interrupt_payload_carries_inline_card():
    plan = {"intent": "加载海淀区边界"}
    prompt = interaction_module.build_confirmation_prompt(plan)
    payload = interaction_module.prompt_to_interrupt(
        stage="plan_confirmation",
        message="方案已生成",
        prompt=prompt,
        plan=plan,
    )

    assert payload["stage"] == "plan_confirmation"
    assert payload["pending_prompt"]["decision_kind"] == "confirmation"
    assert payload["interaction_card"]["kind"] == "interaction_card"
    assert payload["interaction_card"]["decision_kind"] == "confirmation"
    assert payload["interaction_card"]["options"][0]["value"]["resume"] == "确认"


def test_clarification_and_cancellation_prompts_are_built_by_interaction_agent():
    clarification = interaction_module.build_clarification_prompt(
        question="你想执行哪个？",
        options=[{"id": "opt-1", "label": "选项一"}, {"id": "opt-2", "label": "选项二"}],
    )
    cancellation = interaction_module.build_cancellation_prompt()

    assert clarification["decision_kind"] == "clarification"
    assert clarification["question"] == "你想执行哪个？"
    assert [opt["id"] for opt in clarification["options"]] == ["opt-1", "opt-2"]
    assert cancellation["decision_kind"] == "cancellation"
    assert {option["id"] for option in cancellation["options"]} == {"cancel", "continue"}


def test_interaction_frontend_state_request_interrupt_resumes_to_manager(monkeypatch):
    frontend_state = {
        "layers": [],
        "camera": {},
        "viewport": {"west": 0, "south": 0, "east": 1, "north": 1},
    }

    monkeypatch.setattr(interaction_module, "interrupt", lambda payload: frontend_state)

    update = interaction_module.interaction_node(
        {
            "needs_user_state": {
                "stage": "frontend_state_request",
                "message": "需要当前地图视角和已加载图层状态来执行目标识别。",
            }
        }
    )

    assert update["frontend_state"] == frontend_state
    assert update["needs_user_state"] is None
    assert update["pending_prompt"] is None
    assert update["interaction_route"] == "Manager"
    assert interaction_module.interaction_router(update) == "Manager"


def test_pending_prompts_classify_confirmation_revision_and_clarification_answers():
    assert interaction_module.classify_turn(
        {
            "messages": [HumanMessage(content="确认")],
            "pending_prompt": {"decision_kind": "confirmation"},
        }
    )["intent"] == "confirmation_answer"
    assert interaction_module.classify_turn(
        {
            "messages": [HumanMessage(content="改成学校数据")],
            "pending_prompt": {"decision_kind": "confirmation"},
        }
    )["intent"] == "revision"
    assert interaction_module.classify_turn(
        {
            "messages": [HumanMessage(content="我要加载海淀区边界")],
            "pending_prompt": {"decision_kind": "clarification"},
        }
    )["intent"] == "clarification_answer"


def test_structured_interaction_decisions_classify_without_trusting_labels():
    assert interaction_module.classify_turn(
        {
            "messages": [HumanMessage(content="用户可见标签不参与判定")],
            "resolved_user_decision": {
                "decision_kind": "clarification",
                "option_id": "describe_task",
                "resume_text": "加载海淀区边界",
            },
        }
    ) == {
        "intent": "clarification_answer",
        "text": "加载海淀区边界",
        "reason": "structured_clarification",
    }
    assert interaction_module.classify_turn(
        {
            "messages": [HumanMessage(content="停止后续任务")],
            "resolved_user_decision": {
                "decision_kind": "cancellation",
                "option_id": "cancel",
                "resume_text": "取消",
            },
        }
    )["intent"] == "cancellation"


def test_interaction_data_question_answers_directly_and_records_pending_prompt(monkeypatch):
    monkeypatch.setattr(
        interaction_module,
        "get_all_datasets",
        FakeDatasetTool(
            [
                {
                    "id": "haidian_boundary",
                    "name": "海淀区边界",
                    "geometry_type": "Polygon",
                    "source_type": "static",
                    "feature_count": 1,
                }
            ]
        ),
    )

    monkeypatch.setattr(
        interaction_module,
        "create_llm",
        lambda _name: _FakeLLM(_understand_response(clarity="data_or_capability_question")),
    )

    update = interaction_module.interaction_node(
        {"messages": [HumanMessage(content="可以加载哪些数据？")]}
    )

    # classify_turn 把自由文本标为 executable_task;LLM 判定为 data_or_capability_question → 出卡片。
    assert update["current_user_turn"]["intent"] == "executable_task"
    assert update["interaction_route"] == "END"
    assert update["planner_response_complete"] is True
    assert update["plan"] is None
    assert update["pending_prompt"]["decision_kind"] == "dataset_selection"
    assert update["pending_prompt"]["options"][0]["value"]["dataset_id"] == "haidian_boundary"
    assert "haidian_boundary" in update["display_messages"][0]["content"]
    assert any(entry["kind"] == "interaction_card" for entry in update["timeline"])
    assert interaction_module.interaction_router(update) == "END"


def test_interaction_data_question_includes_previous_runtime_results(monkeypatch):
    monkeypatch.setattr(
        interaction_module,
        "get_all_datasets",
        FakeDatasetTool([]),
    )
    monkeypatch.setattr(
        interaction_module,
        "create_llm",
        lambda _name: _FakeLLM(_understand_response(clarity="data_or_capability_question")),
    )

    update = interaction_module.interaction_node(
        {
            "messages": [
                HumanMessage(content="找成都博物馆并标在地图上"),
                HumanMessage(content="有哪些数据可以加载？"),
            ],
            "current_user_message": "找成都博物馆并标在地图上",
            "done": True,
            "map_actions": [
                {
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
            ],
        }
    )

    option = update["pending_prompt"]["options"][0]
    card = next(entry for entry in update["timeline"] if entry["kind"] == "interaction_card")

    assert option["value"]["runtime_action"]["type"] == "poi_search_result"
    assert option["value"]["runtime_action"]["layerId"] == "poi-abc"
    assert option["label"] == "博物馆 POI"
    assert card["id"].startswith("card-dataset-selection-")
    assert "当前地图结果" in update["final_user_response"]


def test_interaction_executable_turn_routes_to_manager_and_resets_execution_state(monkeypatch):
    monkeypatch.setattr(
        interaction_module,
        "create_llm",
        lambda _name: _FakeLLM(_understand_response(
            clarity="clear",
            detailed_spec={"summary": "加载海淀区边界", "task_type": "data_export", "targets": ["haidian_boundary"]},
        )),
    )
    update = interaction_module.interaction_node(
        {
            "messages": [
                HumanMessage(content="找成都的博物馆并标在地图上"),
                HumanMessage(content="加载海淀区边界"),
            ],
            "current_user_message": "找成都的博物馆并标在地图上",
            "completed_tasks": [0],
            "all_results": {"AmapAgent": {"type": "poi_search", "query": "博物馆"}},
            "executor_input": {"actions": [{"type": "poi_search_result"}]},
            "map_actions": [{"type": "poi_search_result"}],
            "pending_prompt": {"decision_kind": "dataset_selection"},
            "done": True,
        }
    )

    assert update["current_user_turn"]["intent"] == "executable_task"
    assert update["interaction_route"] == "Manager"
    assert update["detailed_spec"]["task_type"] == "data_export"
    assert update["executable_task"]["text"] == "加载海淀区边界"
    assert update["completed_tasks"] == []
    assert update["all_results"] == {}
    assert update["executor_input"] is None
    assert update["map_actions"] == []
    assert update["pending_prompt"] is None
    assert update["done"] is False
    assert update["result_context"]["previous_run"]["all_results"]["AmapAgent"]["query"] == "博物馆"
    assert interaction_module.interaction_router(update) == "Manager"


def test_interaction_cancellation_during_execution_routes_to_manager_without_reset():
    update = interaction_module.interaction_node(
        {
            "messages": [
                HumanMessage(content="找成都的博物馆并标在地图上"),
                HumanMessage(content="取消"),
            ],
            "current_user_message": "找成都的博物馆并标在地图上",
            "plan": {"intent": "找成都的博物馆并标在地图上", "subtasks": [{"agent": "AmapAgent"}]},
            "plan_confirmed": True,
            "task_queue": [{"agent": "AmapAgent"}],
            "active_task": {"agent": "AmapAgent"},
            "completed_tasks": [],
            "all_results": {},
            "done": False,
        }
    )

    assert update["current_user_turn"]["intent"] == "cancellation"
    assert update["interaction_route"] == "Manager"
    assert update["cancellation_signal"]["requested"] is True
    assert "completed_tasks" not in update
    assert "all_results" not in update


def test_structured_revision_during_execution_routes_to_manager_with_followup():
    update = interaction_module.interaction_node(
        {
            "messages": [HumanMessage(content="加载海淀区边界")],
            "current_user_message": "加载海淀区边界",
            "plan": {"intent": "加载海淀区边界", "subtasks": [{"agent": "CoderAgent"}]},
            "plan_confirmed": True,
            "task_queue": [{"agent": "CoderAgent"}],
            "active_task": {"agent": "CoderAgent"},
            "done": False,
            "resolved_user_decision": {
                "decision_kind": "revision",
                "option_id": "revise",
                "resume_text": "改成加载学校点位",
            },
        }
    )

    assert update["current_user_turn"]["intent"] == "revision"
    assert update["interaction_route"] == "Manager"
    assert update["revision_signal"]["text"] == "改成加载学校点位"
    assert update["executable_task"]["text"] == "加载海淀区边界"
    assert update["executable_task"]["followups"] == ["改成加载学校点位"]


def test_interaction_finalizes_executor_outputs_without_map_actions():
    update = interaction_module.interaction_node(
        {
            "done": True,
            "needs_final_response": True,
            "executor_input": {
                "message": "生成 1 个数据文件。执行了 1 个操作: load_geojson_layer",
                "actions": [
                    {
                        "type": "load_geojson_layer",
                        "source_url": "/data/ai-webgis-agent/generated/result.geojson",
                    }
                ],
            },
            "map_actions": [{"type": "load_geojson_layer"}],
            "timeline": [{"id": "map-1", "kind": "map_action", "action": {"type": "load_geojson_layer"}}],
        }
    )

    assert update["interaction_route"] == "END"
    assert update["final_user_response"]
    assert "地图已更新" in update["final_user_response"]
    assert "map_actions" not in update
    assert all(entry["kind"] == "assistant_text" for entry in update["timeline"])


def test_interaction_final_response_summarizes_poi_page_counts():
    update = interaction_module.interaction_node(
        {
            "done": True,
            "needs_final_response": True,
            "executor_input": {"message": "POI 搜索完成"},
            "map_actions": [
                {
                    "type": "poi_search_result",
                    "query": "博物馆",
                    "pois": [{"name": "成都博物馆", "location": "104.063,30.659"}],
                    "total_count": 12,
                    "limit": 1,
                    "page": 1,
                }
            ],
        }
    )

    assert "本次展示 1 条" in update["final_user_response"]
    assert "总结果 12 条" in update["final_user_response"]
    assert "追加下一页" in update["final_user_response"]
