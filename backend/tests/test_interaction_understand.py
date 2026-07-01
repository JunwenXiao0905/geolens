"""InteractionAgent 需求理解 LLM 的行为测试。

覆盖:clear 跳过澄清 / needs_options 按 clarify_mode 渲染(ask 文字追问 / choose 候选卡片)/
out_of_scope 结束 / 收敛轮次上限 / 创意转化 / 候选点选落 spec / 自由文本再理解 / LLM 失败回退。
"""

import json
from types import SimpleNamespace

from langchain_core.messages import HumanMessage

from geolens.agents.interaction import agent as interaction_module


class _FakeLLM:
    def __init__(self, content):
        self.content = content

    def invoke(self, _messages):
        return SimpleNamespace(content=self.content)


def _resp(*, clarity, detailed_spec=None, options=None, reply_text="", clarify_mode=None):
    payload = {"clarity": clarity, "detailed_spec": detailed_spec or {}, "options": options or [], "reply_text": reply_text}
    if clarify_mode:
        payload["clarify_mode"] = clarify_mode
    return "```json\n" + json.dumps(payload, ensure_ascii=False) + "\n```"


def _mock_understand(monkeypatch, response_content):
    monkeypatch.setattr(interaction_module, "create_llm", lambda _name: _FakeLLM(response_content))


def _exec_state(text):
    return {"messages": [HumanMessage(content=text)], "current_user_message": text}


def test_clear_intent_produces_detailed_spec_and_routes_to_manager(monkeypatch):
    _mock_understand(monkeypatch, _resp(
        clarity="clear",
        detailed_spec={"summary": "加载海淀区边界", "task_type": "data_export", "targets": ["haidian_boundary"]},
    ))
    update = interaction_module.interaction_node(_exec_state("加载海淀区边界"))

    assert update["interaction_route"] == "Manager"
    assert update["detailed_spec"]["task_type"] == "data_export"
    assert update["executable_task"]["text"] == "加载海淀区边界"
    assert update["pending_prompt"] is None
    assert update["clarity_rounds"] == 0


def test_data_or_capability_question_via_llm_yields_dataset_card(monkeypatch):
    # 关键字漏匹配的自然变体(如"现在又什么数据可以加载",不含"有什么"/"哪些"子串)
    # → executable_task → LLM 兜底识别为 data_or_capability_question → 直接出数据卡片,
    # 不进 Manager/CoderAgent(否则会被 Reviewer 反复拒掉)。
    _mock_understand(monkeypatch, _resp(clarity="data_or_capability_question"))
    update = interaction_module.interaction_node(_exec_state("现在又什么数据可以加载"))

    assert update["interaction_route"] == "END"
    assert update["pending_prompt"]["decision_kind"] == "dataset_selection"
    assert update["pending_prompt"]["prompt_id"] == "dataset-selection"
    assert update.get("detailed_spec") is None


def test_understand_uses_actual_last_message_not_stale_state_field(monkeypatch):
    # 回归:_understand_user_need 必须从 messages 取最新消息,不能用 state["current_user_message"]
    # (它在 interaction_node 本轮 update 应用前是上一轮的陈旧值,会把上一条喂给 LLM)。
    captured: list[str] = []

    class _RecordingLLM:
        def invoke(self, _messages):
            captured.append(_messages[0].content)
            return SimpleNamespace(content=_resp(clarity="clear", detailed_spec={"summary": "识别水体", "task_type": "target_segment_water"}))

    monkeypatch.setattr(interaction_module, "create_llm", lambda _name: _RecordingLLM())
    interaction_module.interaction_node({
        "messages": [
            HumanMessage(content="有啥可以加载的"),
            HumanMessage(content="识别当前视角水体并标注出来"),
        ],
        "current_user_message": "有啥可以加载的",  # 陈旧(上一轮的)
    })

    assert captured, "LLM 未被调用"
    assert "识别当前视角水体并标注出来" in captured[-1]


def test_dataset_card_entry_id_differs_per_run(monkeypatch):
    # 重复问相同数据问题(同 message+options)但不同 run → entry_id 必须不同,
    # 否则前端 mergeTimeline 按 id 去重会复用旧卡片位置,新回复不渲染卡片。
    _mock_understand(monkeypatch, _resp(clarity="data_or_capability_question"))
    update_a = interaction_module.interaction_node({**_exec_state("有啥可以加载的"), "run_id": "run-A"})
    update_b = interaction_module.interaction_node({**_exec_state("有啥可以加载的"), "run_id": "run-B"})
    card_a = next(e for e in update_a["timeline"] if e["kind"] == "interaction_card")
    card_b = next(e for e in update_b["timeline"] if e["kind"] == "interaction_card")
    assert card_a["id"] != card_b["id"]


def test_needs_options_choose_mode_yields_candidate_card(monkeypatch):
    _mock_understand(monkeypatch, _resp(
        clarity="needs_options",
        clarify_mode="choose",
        reply_text="你想做哪个？",
        options=[
            {"id": "opt-1", "label": "搜附近餐饮", "spec_delta": {"summary": "搜附近餐饮", "task_type": "poi_search"}},
            {"id": "opt-2", "label": "查区域餐厅", "spec_delta": {"summary": "查区域餐厅", "task_type": "poi_search"}},
            {"id": "opt-3", "label": "规划路线", "spec_delta": {"summary": "规划路线", "task_type": "route"}},
        ],
    ))
    update = interaction_module.interaction_node(_exec_state("推荐吃什么"))

    assert update["interaction_route"] == "END"
    assert update["pending_prompt"]["decision_kind"] == "clarification"
    options = update["pending_prompt"]["options"]
    assert len(options) == 3  # 候选卡片,不再追加开放入口
    assert all(opt["value"].get("spec_delta") for opt in options)
    assert update["clarity_rounds"] == 1


def test_needs_options_ask_mode_yields_text_question_without_card(monkeypatch):
    _mock_understand(monkeypatch, _resp(
        clarity="needs_options",
        clarify_mode="ask",
        reply_text="您在哪个城市？想吃什么类型？",
        options=[],
    ))
    update = interaction_module.interaction_node(_exec_state("推荐吃什么"))

    assert update["interaction_route"] == "END"
    assert update.get("pending_prompt") is None  # 纯文字追问,无卡片
    assert "哪个城市" in update["display_messages"][0]["content"]
    assert update["clarity_rounds"] == 1


def test_out_of_scope_replies_and_ends(monkeypatch):
    _mock_understand(monkeypatch, _resp(clarity="out_of_scope", reply_text="这超出了我目前的能力范围。"))
    update = interaction_module.interaction_node(_exec_state("讲个笑话"))

    assert update["interaction_route"] == "END"
    assert update["detailed_spec"] is None
    assert "能力范围" in update["final_user_response"]


def test_recommend_food_translates_to_mixed_when_location_known(monkeypatch):
    _mock_understand(monkeypatch, _resp(
        clarity="clear",
        detailed_spec={
            "summary": "在成都找餐饮并规划路线",
            "task_type": "mixed",
            "area": "成都",
            "targets": ["餐饮"],
            "operations": [
                {"agent": "AmapAgent", "task_type": "poi_search"},
                {"agent": "AmapAgent", "task_type": "route"},
            ],
        },
    ))
    update = interaction_module.interaction_node(_exec_state("我在成都，推荐吃什么"))

    assert update["interaction_route"] == "Manager"
    assert update["detailed_spec"]["task_type"] == "mixed"
    assert len(update["detailed_spec"]["operations"]) == 2


def test_clarity_rounds_cap_forces_clear(monkeypatch):
    _mock_understand(monkeypatch, _resp(
        clarity="needs_options",
        clarify_mode="ask",
        detailed_spec={"summary": "近似理解", "task_type": "poi_search"},
        options=[],
    ))
    state = {**_exec_state("还是模糊的需求"), "clarity_rounds": 3}
    update = interaction_module.interaction_node(state)

    assert update["interaction_route"] == "Manager"
    assert update["detailed_spec"]["task_type"] == "poi_search"
    assert update["clarity_rounds"] == 0


def test_clarification_candidate_decision_produces_spec():
    # 用户点了收敛候选 → spec_delta 落成 detailed_spec 交 Manager
    state = {
        "messages": [HumanMessage(content="搜附近餐饮")],
        "current_user_message": "推荐吃什么",
        "pending_prompt": {"prompt_id": "intent-clarification", "decision_kind": "clarification"},
        "resolved_user_decision": {
            "decision_kind": "clarification",
            "option_id": "opt-1",
            "resume_text": "搜附近餐饮",
            "value": {"resume": "搜附近餐饮", "spec_delta": {"summary": "搜附近餐饮 POI", "task_type": "poi_search", "targets": ["餐饮"]}},
        },
    }
    update = interaction_module.interaction_node(state)

    assert update["interaction_route"] == "Manager"
    assert update["detailed_spec"]["task_type"] == "poi_search"
    assert update["detailed_spec"]["summary"] == "搜附近餐饮 POI"


def test_clarification_free_text_re_understands(monkeypatch):
    # 收敛卡(intent-clarification)的自由文本回复 → 再理解(非 legacy 直接到 Manager)
    _mock_understand(monkeypatch, _resp(
        clarity="clear",
        detailed_spec={"summary": "搜成都火锅", "task_type": "poi_search", "area": "成都", "targets": ["火锅"]},
    ))
    state = {
        "messages": [HumanMessage(content="推荐吃什么"), HumanMessage(content="成都火锅")],
        "current_user_message": "推荐吃什么",
        "pending_prompt": {"prompt_id": "intent-clarification", "decision_kind": "clarification"},
        "clarity_rounds": 1,
    }
    update = interaction_module.interaction_node(state)

    assert update["interaction_route"] == "Manager"
    assert update["detailed_spec"]["targets"] == ["火锅"]


def test_understand_llm_failure_falls_back_to_legacy_executable_task(monkeypatch):
    _mock_understand(monkeypatch, "not json at all")
    update = interaction_module.interaction_node(_exec_state("加载海淀区边界"))

    assert update["interaction_route"] == "Manager"
    assert update["current_user_turn"]["intent"] == "executable_task"
