"""Executor Agent: 结果收敛和状态更新.

职责：
- 接收 Manager 的 executor_input
- 整理 MapAction
- 返回状态更新（LangGraph Platform 自动流式传输）

LangGraph Platform 自动流式传输返回的状态更新，
替代之前的自定义 SSE 发送方式。
"""

from langgraph.types import interrupt

import hashlib
import json

from ai_webgis_agent.core import set_correlation_ids
from ai_webgis_agent.core.observability import correlation_meta
from ai_webgis_agent.graph.state import MainState
from ai_webgis_agent.repositories import RunRepository
from ai_webgis_agent.runtime_guardrails import (
    GuardrailFailure,
    ensure_guardrail_context,
    ensure_not_cancelled,
    guardrail_failure_update,
    increment_guardrail_counter,
)
from ai_webgis_agent.schemas.action import (
    POISearchResultAction,
    RouteLayerAction,
    LoadGeoJsonLayerAction,
    MarkLocationAction,
    FitBoundsAction,
    ShowAnalysisSummaryAction,
)
from ai_webgis_agent.utils.message_filter import timeline_map_action


def build_map_action(action_data: dict):
    """根据 action 类型构建具体的 MapAction 对象.

    Args:
        action_data: Action 字典数据

    Returns:
        具体 Action 对象
    """
    action_type = action_data.get("type")

    if action_type == "poi_search_result":
        return POISearchResultAction(
            type="poi_search_result",
            layerId=action_data.get("layerId"),
            layerName=action_data.get("layerName"),
            query=action_data.get("query") or "",
            location=action_data.get("location") or "",  # city-wide search has no center → None
            pois=action_data.get("pois", []),
            total_count=action_data.get("total_count", 0),
            limit=action_data.get("limit"),
            page=action_data.get("page"),
        )

    elif action_type == "route_layer":
        return RouteLayerAction(
            type="route_layer",
            routeId=action_data.get("routeId", ""),
            routeName=action_data.get("routeName", "路线规划"),
            polyline=action_data.get("polyline", ""),
            origin=action_data.get("origin", {}),
            destination=action_data.get("destination", {}),
            distance=action_data.get("distance", 0),
            duration=action_data.get("duration", 0),
            steps=action_data.get("steps", []),
            coordSystem=action_data.get("coordSystem", "gcj02"),
            mode=action_data.get("mode", "driving"),
        )

    elif action_type == "load_geojson_layer":
        from ai_webgis_agent.schemas.common import GeoJsonLayerSource, GeoJsonLayerStyle
        style = action_data.get("style") or {}
        return LoadGeoJsonLayerAction(
            type="load_geojson_layer",
            layerId=action_data.get("layerId") or action_data.get("layer_id") or action_data.get("layer_name", ""),
            layerName=action_data.get("layerName") or action_data.get("layer_name", ""),
            source=GeoJsonLayerSource(
                url=action_data.get("source_url", ""),
                metadata=action_data.get("source_metadata"),
            ),
            style=GeoJsonLayerStyle(
                strokeColor=style.get("strokeColor", "#3388ff"),
                fillColor=style.get("fillColor", "#3388ff"),
                strokeWidth=style.get("strokeWidth", 2),
                fillOpacity=style.get("fillOpacity", 0.2),
            ),
            bounds=action_data.get("bounds"),
        )

    elif action_type == "mark_location":
        return MarkLocationAction(
            type="mark_location",
            name=action_data.get("name") or "",
            location=action_data.get("location") or "",
            description=action_data.get("description") or "",
            coordSystem=action_data.get("coordSystem") or "gcj02",
        )

    elif action_type == "fit_bounds":
        return FitBoundsAction(
            type="fit_bounds",
            bounds=action_data.get("bounds", {}),
            padding=action_data.get("padding"),
        )

    elif action_type == "show_analysis_summary":
        return ShowAnalysisSummaryAction(
            type="show_analysis_summary",
            title=action_data.get("title") or "分析结果",
            summary=action_data.get("summary") or "",
            metrics=action_data.get("metrics"),
        )

    else:
        # Unknown action type
        return action_data


async def executor_node(state: MainState, store: RunRepository) -> dict:
    """Executor node: 整理结果并返回状态更新.

    LangGraph Platform 自动流式传输返回的状态更新。
    前端通过 LangGraph SDK 接收 map_actions 并执行。

    Args:
        state: Current state with executor_input
        store: RunRepository (保留参数以兼容，不再用于 SSE)

    Returns:
        State update with messages and map_actions for LangGraph Platform to stream
    """
    executor_input = state.get("executor_input")
    manager_output = state.get("manager_output") or {}
    run_id = state.get("run_id")
    executor_meta = correlation_meta(
        thread_id=state.get("session_id"),
        run_id=run_id,
        task_id=manager_output.get("task_id"),
        tool_call_id=manager_output.get("tool_call_id"),
    )
    set_correlation_ids(
        thread_id=state.get("session_id"),
        run_id=run_id,
        task_id=manager_output.get("task_id"),
        tool_call_id=manager_output.get("tool_call_id"),
    )
    guardrails = ensure_guardrail_context(state.get("guardrails"))
    try:
        guardrails = increment_guardrail_counter(guardrails, "agent_steps", "max_agent_steps")
        guardrails = ensure_not_cancelled(guardrails)
    except GuardrailFailure as failure:
        return guardrail_failure_update(guardrails, failure)

    if not executor_input:
        return {
            "done": True,
            "needs_final_response": True,
            "messages": [{"role": "assistant", "content": "Executor input missing"}],
        }

    actions = executor_input.get("actions", [])
    try:
        guardrails = increment_guardrail_counter(
            guardrails,
            "map_actions",
            "max_map_actions",
            amount=len(actions),
        )
    except GuardrailFailure as failure:
        return guardrail_failure_update(guardrails, failure)

    # === interrupt to get frontend state ===
    frontend_state = interrupt({
        "kind": "request_state",
        "reason": "需要当前地图状态配置 action schema",
    })
    # frontend_state contains: {layers, camera, viewport}

    # Build map actions for frontend
    map_actions = []
    map_action_meta = []

    # Process all actions through build_map_action
    for action_data in actions:
        action_meta = action_data.get("_meta") if isinstance(action_data.get("_meta"), dict) else {}
        action_meta = {**executor_meta, **action_meta}
        clean_action_data = {key: value for key, value in action_data.items() if key != "_meta"}
        map_action = build_map_action(clean_action_data)
        # Convert to dict if it's a Pydantic model
        if hasattr(map_action, "model_dump"):
            map_actions.append(map_action.model_dump())
        else:
            map_actions.append(map_action)
        map_action_meta.append(action_meta)

    # Build timeline entries. The Executor re-runs from the top on resume
    # (interrupt above), so ids must be STABLE across that re-run yet DISTINCT
    # across different queries in the same thread (run_id is unset here). A hash
    # of executor_input satisfies both: identical input on resume → same ids
    # (merge_timeline replaces in place, no duplicate markers); different query
    # → different input → different ids.
    run_key = hashlib.sha1(
        json.dumps(executor_input, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:12]
    timeline_entries = []
    for i, action in enumerate(map_actions):
        timeline_entries.append(
            timeline_map_action(action, entry_id=f"exec-action-{run_key}-{i}", meta=map_action_meta[i])
        )

    # Return state update - LangGraph Platform streams this automatically
    return {
        "done": True,
        "needs_final_response": True,
        "messages": [],  # Clear, don't accumulate internal messages
        "map_actions": map_actions,  # Frontend receives via LangGraph Platform streaming
        "timeline": timeline_entries,
        "frontend_state": frontend_state,  # Store the received state
        "guardrails": guardrails,
    }
