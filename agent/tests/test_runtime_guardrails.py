import asyncio

import pytest

from ai_webgis_agent.agents.coder import apply_edit
from ai_webgis_agent.agents.executor import executor_node
from ai_webgis_agent.agents.manager import manager_node
from ai_webgis_agent.core import RuntimeSettings
from ai_webgis_agent.runtime_guardrails import (
    GuardrailFailure,
    GuardrailFailureKind,
    default_guardrail_context,
    guardrail_timeline_event,
    run_with_timeout,
)


def _guardrails(**limits) -> dict:
    settings = RuntimeSettings(**limits)
    return default_guardrail_context(settings)


def test_manager_budget_exhaustion_stops_dispatch_and_emits_timeline_event():
    guardrails = _guardrails(ai_webgis_max_agent_steps=1)
    guardrails["counters"]["agent_steps"] = 1

    update = manager_node(
        {
            "plan": {"intent": "加载边界", "subtasks": [{"agent": "CoderAgent", "description": "加载", "input": {}}]},
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
            "guardrails": guardrails,
        }
    )

    assert update["done"] is True
    assert update["needs_final_response"] is True
    assert update["executor_input"]["actions"] == []
    assert update["guardrails"]["last_failure"]["kind"] == "budget"
    assert update["timeline"][0]["kind"] == "tool"
    assert update["timeline"][0]["guardrail"]["code"] == "agent_steps_budget_exhausted"


def test_executor_map_action_budget_prevents_fabricated_actions():
    guardrails = _guardrails(ai_webgis_max_map_actions=1)
    state = {
        "guardrails": guardrails,
        "executor_input": {
            "message": "测试",
            "actions": [
                {"type": "mark_location", "name": "A", "location": "104,30"},
                {"type": "mark_location", "name": "B", "location": "105,31"},
            ],
        },
    }

    update = asyncio.run(executor_node(state, store=None))

    assert update["done"] is True
    assert update["map_actions"] == []
    assert update["guardrails"]["last_failure"]["kind"] == "budget"
    assert update["guardrails"]["last_failure"]["counter"] == "map_actions"


def test_run_with_timeout_raises_structured_timeout_failure():
    async def slow():
        await asyncio.sleep(0.05)

    with pytest.raises(GuardrailFailure) as exc_info:
        asyncio.run(run_with_timeout(slow(), 0.001, "unit"))

    failure = exc_info.value
    assert failure.kind == GuardrailFailureKind.TIMEOUT
    assert failure.code == "unit_timeout"
    assert failure.detail["timeout_seconds"] == 0.001


def test_coder_write_rejects_paths_outside_generated_workspace(tmp_path):
    with pytest.raises(GuardrailFailure) as exc_info:
        apply_edit(tmp_path, "../outside.py", "", "print('no')")

    failure = exc_info.value
    assert failure.kind == GuardrailFailureKind.SAFETY
    assert failure.code == "write_path_denied"


def test_guardrail_timeline_event_preserves_failure_payload():
    failure = GuardrailFailure(
        kind=GuardrailFailureKind.CANCELLATION,
        code="user_cancelled",
        message="已取消当前任务",
    )

    event = guardrail_timeline_event(failure, entry_id="guardrail-1")

    assert event["id"] == "guardrail-1"
    assert event["kind"] == "tool"
    assert event["tool_type"] == "guardrail"
    assert event["status"] == "error"
    assert event["guardrail"]["kind"] == "cancellation"
