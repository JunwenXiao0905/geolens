"""意图路由契约测试。

用户用纯意图词触发时（消息里不写模型名 sam / moondream），manager 应能基于语义
正确判别走 SAM 水体分割还是 Moondream 视角描述。判别由 manager.py 的两个确定性
纯函数完成（关键词匹配，非 LLM 调用），因此可写严格断言、不 flaky：

- _target_task_type_from_text(text)            自然语言 -> task_type
- _target_model_and_output_from_text(task_type, text) -> (model, requested_output)

真实 runner 路由靠 task_type（service.py TARGET_RECOGNITION_RUNNERS），不靠 model
字段，所以用户无需在消息里写出模型名。本文件即钉死这条契约：纯意图词 -> 正确任务。
"""
import pytest

from ai_webgis_agent.agents.manager.agent import (
    _target_model_and_output_from_text,
    _target_plan_from_task,
    _target_task_type_from_text,
)


# ---------------------------------------------------------------------------
# 1. 识别意图（纯意图词，消息中不含 "sam"） -> SAM 水体分割
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "标注出这个区域的水体",
        "识别水体",
        "提取水面",
        "分割当前视角的水体",
        "圈出湖泊",
        "把河流标注出来",
        "detect water bodies",
        "segment the water",
        "extract water",
    ],
)
def test_segmentation_intent_routes_to_sam_task(text):
    assert _target_task_type_from_text(text) == "target_segment_water"


# ---------------------------------------------------------------------------
# 2. 描述意图（纯意图词，消息中不含 "moondream"） -> Moondream 视角描述
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "描述一下当前视角",
        "当前视角有什么",
        "当前画面有什么",
        "检查一下当前视角",
        "确认这里的情况",
        "describe current view",
        "describe the current view",
        "qa check the scene",
    ],
)
def test_description_intent_routes_to_moondream_task(text):
    assert _target_task_type_from_text(text) == "target_describe_view"


# ---------------------------------------------------------------------------
# 3. 建筑识别意图 -> GeoAI 建筑提取
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    ["识别建筑物", "标注房屋", "extract buildings", "detect buildings"],
)
def test_building_intent_routes_to_extraction_task(text):
    assert _target_task_type_from_text(text) == "target_extract_buildings"


# ---------------------------------------------------------------------------
# 4. 非识别意图（普通对话 / 地图操作） -> None，不误触发任何模型
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    ["你好", "放大地图", "清除对话", "切换到卫星图"],
)
def test_non_recognition_intent_returns_none(text):
    assert _target_task_type_from_text(text) is None


# ---------------------------------------------------------------------------
# 5. 否定前缀：用户明确排除某模型时，按剩余意图词路由
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "text",
    [
        "不要用 moondream，标注水体",
        "不要描述，直接分割水体",
        "别用 moondream，识别水面",
    ],
)
def test_negation_overrides_model_preference(text):
    assert _target_task_type_from_text(text) == "target_segment_water"


# ---------------------------------------------------------------------------
# 6. 核心契约：model 由 task_type 推导，不依赖用户写出模型名
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("task_type", "text", "expected_model"),
    [
        # 分割任务 -> sam，即使文本里没有 "sam" 字样
        ("target_segment_water", "标注水体", "sam"),
        ("target_segment_water", "分割当前视角水体", "sam"),
        # 描述任务默认 moondream，即使文本里没有 "moondream" 字样
        ("target_describe_view", "描述当前视角", "moondream"),
    ],
)
def test_model_inferred_from_task_type_without_model_keyword(task_type, text, expected_model):
    model, _requested_output = _target_model_and_output_from_text(task_type, text)
    assert model == expected_model


# ---------------------------------------------------------------------------
# 7. requested_output 跟随意图：分割 -> 图层，描述 -> 摘要
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    ("task_type", "text", "expected_output"),
    [
        ("target_segment_water", "标注水体", "layer"),
        ("target_describe_view", "描述当前视角", "summary"),
    ],
)
def test_requested_output_follows_intent(task_type, text, expected_output):
    _model, requested_output = _target_model_and_output_from_text(task_type, text)
    assert requested_output == expected_output


# ---------------------------------------------------------------------------
# 8. 端到端 plan 产出：纯意图词 -> agent_input 的 task_type / model 正确
# ---------------------------------------------------------------------------
def test_plan_produces_sam_agent_input_from_pure_intent():
    plan = _target_plan_from_task(
        {
            "executable_task": {"text": "标注出这个区域的水体", "followups": []},
            "current_user_message": "",
            "messages": [],
        }
    )
    assert plan is not None
    agent_input = plan["subtasks"][0]["input"]
    assert agent_input["task_type"] == "target_segment_water"
    assert agent_input["model"] == "sam"


def test_plan_produces_moondream_agent_input_from_pure_intent():
    plan = _target_plan_from_task(
        {
            "executable_task": {"text": "描述一下当前视角", "followups": []},
            "current_user_message": "",
            "messages": [],
        }
    )
    assert plan is not None
    agent_input = plan["subtasks"][0]["input"]
    assert agent_input["task_type"] == "target_describe_view"
    assert agent_input["model"] == "moondream"


# ---------------------------------------------------------------------------
# 9. 已知漏判 gap（当前关键词规则未覆盖的自然表达；xpass 时表示已修复）
# ---------------------------------------------------------------------------
@pytest.mark.xfail(strict=False, reason="recognition/description markers 未覆盖这些日常表达，待补规则")
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("分析一下这个区域的水体", "target_segment_water"),
        ("看看这里的水体", "target_segment_water"),
        ("介绍一下当前视角", "target_describe_view"),
        ("这里的水怎么样", "target_describe_view"),
    ],
)
def test_known_intent_phrasing_gaps(text, expected):
    assert _target_task_type_from_text(text) == expected
