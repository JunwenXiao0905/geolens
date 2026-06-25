"""Executor tools for SSE event emission."""

from langchain_core.tools import tool

from ai_webgis_agent.repositories import RunRepository
from ai_webgis_agent.dependencies import get_run_repository
from ai_webgis_agent.schemas import (
    MessageEvent,
    MapActionEvent,
    DoneEvent,
    ErrorEvent,
    ToolStartEvent,
    ToolResultEvent,
)


@tool
def emit_message(run_id: str, content: str) -> str:
    """发送消息事件给前端.

    Args:
        run_id: Run ID
        content: 消息内容

    Returns:
        发送结果
    """
    store = get_run_repository()
    event = MessageEvent(type="message", content=content)
    store.append_event_sync(run_id, event)
    return f"Message sent: {content[:50]}..."


@tool
def emit_map_action(run_id: str, action: dict, tool_call_id: str | None = None) -> str:
    """发送地图操作事件给前端.

    Args:
        run_id: Run ID
        action: MapAction 字典，包含 type 和相关参数
        tool_call_id: 工具调用ID，可选

    Returns:
        发送结果
    """
    store = get_run_repository()
    event = MapActionEvent(
        type="map_action",
        toolCallId=tool_call_id or f"action-{run_id[:8]}",
        action=action,
    )
    store.append_event_sync(run_id, event)
    return f"Map action sent: {action.get('type')}"


@tool
def emit_tool_start(run_id: str, tool_type: str, detail: str) -> str:
    """发送工具开始事件.

    Args:
        run_id: Run ID
        tool_type: 工具类型
        detail: 详细说明

    Returns:
        发送结果
    """
    store = get_run_repository()
    tool_call_id = f"{tool_type}-{run_id[:8]}"
    event = ToolStartEvent(
        type="tool_start",
        toolCallId=tool_call_id,
        toolType=tool_type,
        detail=detail,
    )
    store.append_event_sync(run_id, event)
    return tool_call_id


@tool
def emit_tool_result(run_id: str, tool_call_id: str, status: str, detail: str) -> str:
    """发送工具结果事件.

    Args:
        run_id: Run ID
        tool_call_id: 工具调用ID
        status: 状态 - "success" 或 "error"
        detail: 详细说明

    Returns:
        发送结果
    """
    store = get_run_repository()
    event = ToolResultEvent(
        type="tool_result",
        toolCallId=tool_call_id,
        status=status,
        detail=detail,
    )
    store.append_event_sync(run_id, event)
    return f"Tool result sent: {status}"


@tool
def emit_done(run_id: str) -> str:
    """发送完成事件.

    Args:
        run_id: Run ID

    Returns:
        发送结果
    """
    store = get_run_repository()
    event = DoneEvent(type="done")
    store.append_event_sync(run_id, event)
    return "Done event sent"


@tool
def emit_error(run_id: str, message: str, tool_call_id: str | None = None) -> str:
    """发送错误事件.

    Args:
        run_id: Run ID
        message: 错误消息
        tool_call_id: 相关工具调用ID，可选

    Returns:
        发送结果
    """
    store = get_run_repository()
    event = ErrorEvent(
        type="error",
        message=message,
        toolCallId=tool_call_id,
    )
    store.append_event_sync(run_id, event)
    return f"Error sent: {message[:50]}..."


# Tool list for agent creation
EXECUTOR_TOOLS = [
    emit_message,
    emit_map_action,
    emit_tool_start,
    emit_tool_result,
    emit_done,
    emit_error,
]