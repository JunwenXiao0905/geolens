"""Reviewer Agent: 结果检查 Agent.

职责：检查上一个 Agent 的输出是否有效。
"""

import logging

from ai_webgis_agent.core import set_correlation_ids
from ai_webgis_agent.graph.state import MainState
from ai_webgis_agent.prompts.reviewer import (
    review_amap_result,
    review_coder_result,
)

logger = logging.getLogger("ai_webgis_agent.reviewer")


def _bind_reviewer_context(state: MainState) -> dict:
    result = state.get("agent_output") or {}
    meta = result.get("meta") if isinstance(result, dict) and isinstance(result.get("meta"), dict) else {}
    manager_output = state.get("manager_output") or {}
    task_id = meta.get("task_id") or manager_output.get("task_id")
    tool_call_id = meta.get("tool_call_id") or manager_output.get("tool_call_id")
    set_correlation_ids(
        thread_id=state.get("session_id"),
        run_id=state.get("run_id"),
        task_id=task_id,
        tool_call_id=tool_call_id,
    )
    return meta


def reviewer_amap_node(state: MainState) -> dict:
    """Reviewer for AmapAgent results.

    Args:
        state: Current state with agent_output

    Returns:
        State update with review_result: "CONTINUE" or "REVISION"
    """
    _bind_reviewer_context(state)
    result = state.get("agent_output")

    if state.get("done") and state.get("needs_final_response"):
        return {"review_result": "CONTINUE"}

    if not result:
        return {"review_result": "REVISION"}

    review = review_amap_result(result)
    logger.info("[ReviewerAmap] result=%s", review)
    return {"review_result": review}


def reviewer_coder_node(state: MainState) -> dict:
    """Reviewer for CoderAgent results.

    Args:
        state: Current state with agent_output

    Returns:
        State update with review_result: "CONTINUE" or "REVISION"
    """
    _bind_reviewer_context(state)
    result = state.get("agent_output")
    working_dir = state.get("working_dir")

    if state.get("done") and state.get("needs_final_response"):
        return {"review_result": "CONTINUE"}

    if not result:
        return {"review_result": "REVISION"}

    review = review_coder_result(result)
    logger.info("[ReviewerCoder] result=%s", review)
    return {"review_result": review}


def get_reviewer_for_agent(agent_name: str):
    """Get the appropriate reviewer function for an agent.

    Args:
        agent_name: Agent name ("AmapAgent" | "CoderAgent")

    Returns:
        Reviewer function
    """
    if agent_name == "AmapAgent":
        return reviewer_amap_node
    elif agent_name == "CoderAgent":
        return reviewer_coder_node
    else:
        # Generic reviewer - always pass
        return lambda state: {"review_result": "CONTINUE"}
