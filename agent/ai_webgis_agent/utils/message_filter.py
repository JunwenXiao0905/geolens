"""Message classification utilities for frontend display.

消息类型判断规则：
1. interrupt: 需要用户输入/回复的消息
2. tool_events: 执行进度/工具调用状态
3. display_message: 单向通知/结果消息
4. 内部消息: 不发送到前端

参见 ARCHITECTURE.md "消息类型判断流程" 章节。
"""

from enum import Enum
from typing import Literal
from datetime import datetime
import uuid

from ai_webgis_agent.core.observability import merge_meta


class MessageType(Enum):
    """消息类型分类."""

    INTERRUPT = "interrupt"        # 需要用户交互
    TOOL_EVENT = "tool_event"      # 执行进度/状态
    DISPLAY_MESSAGE = "display"    # 单向通知
    INTERNAL = "internal"          # 内部消息，不发送前端


class InterruptStage(Enum):
    """Interrupt 阶段类型."""

    INTENT_CLARIFICATION = "intent_clarification"  # 澄清意图
    DATA_REQUEST = "data_request"                  # 缺少数据
    PLAN_CONFIRMATION = "plan_confirmation"        # 确认方案
    REQUEST_STATE = "request_state"                # 请求前端状态


class ToolStatus(Enum):
    """工具执行状态."""

    PENDING = "pending"    # 开始执行
    SUCCESS = "success"    # 执行成功
    ERROR = "error"        # 执行失败


# === 消息构建函数 ===

def build_interrupt(
    stage: InterruptStage,
    message: str,
    question: str | None = None,
    plan: dict | None = None,
) -> dict:
    """构建 interrupt 消息.

    Args:
        stage: Interrupt 阶段
        message: 主要消息内容
        question: 可选的问题文本
        plan: 可选的计划数据（用于 plan_confirmation）

    Returns:
        interrupt dict，用于 interrupt() 函数
    """
    result = {
        "stage": stage.value,
        "message": message,
    }
    if question:
        result["question"] = question
    if plan:
        result["plan"] = plan
    return result


def build_tool_event(
    tool_type: str,
    status: ToolStatus,
    detail: str,
    timestamp: str | None = None,
    meta: dict | None = None,
) -> dict:
    """构建 tool_event 消息.

    Args:
        tool_type: 工具类型（如 "poi_search", "route", "geocode"）
        status: 执行状态
        detail: 详细说明
        timestamp: 可选的时间戳，默认当前时间

    Returns:
        tool_event dict
    """
    event = {
        "tool_type": tool_type,
        "status": status.value,
        "detail": detail,
        "timestamp": timestamp or datetime.now().isoformat(),
    }
    return merge_meta(event, meta)


def build_display_message(content: str, role: str = "assistant") -> dict:
    """构建 display_messages 中的单条消息.

    Args:
        content: 消息内容
        role: 角色，默认 "assistant"

    Returns:
        消息 dict，格式: {role, content, timestamp}
    """
    return {
        "role": role,
        "content": content,
        "timestamp": datetime.now().isoformat(),
    }


# === Unified timeline entry builders ===
# Every entry carries a stable `id` so the merge_timeline reducer can replace
# (not duplicate) re-emitted entries on resume, and the frontend can dedup
# map-action replays. Entry kinds: "user" | "assistant_text" | "tool" |
# "interaction_card" | "map_action".


def _ts() -> str:
    return datetime.now().isoformat()


def timeline_user(content: str, entry_id: str | None = None) -> dict:
    """User message bubble. `entry_id` should be the frontend-generated id when
    available, so the optimistic bubble and the echoed entry share an id."""
    return {
        "id": entry_id or f"user-{uuid.uuid4().hex}",
        "kind": "user",
        "content": content,
        "timestamp": _ts(),
    }


def timeline_assistant_text(content: str, entry_id: str | None = None) -> dict:
    """Assistant text bubble (welcome, plan summary, completion message)."""
    return {
        "id": entry_id or f"asst-{uuid.uuid4().hex}",
        "kind": "assistant_text",
        "content": content,
        "timestamp": _ts(),
    }


def timeline_tool(
    tool_type: str,
    status: str,
    detail: str,
    entry_id: str | None = None,
    timestamp: str | None = None,
    meta: dict | None = None,
) -> dict:
    """Per-step tool card (the granular cards shown live, not a flat summary)."""
    entry = {
        "id": entry_id or f"tool-{uuid.uuid4().hex}",
        "kind": "tool",
        "tool_type": tool_type,
        "status": status,
        "detail": detail,
        "timestamp": timestamp or _ts(),
    }
    return merge_meta(entry, meta)


def timeline_tool_from_event(event: dict, entry_id: str | None = None) -> dict:
    """Adapt a legacy tool_event dict ({tool_type, status, detail, timestamp})
    into a timeline tool entry."""
    return timeline_tool(
        tool_type=event.get("tool_type", "agent"),
        status=event.get("status", "success"),
        detail=event.get("detail", ""),
        entry_id=entry_id,
        timestamp=event.get("timestamp"),
        meta=event.get("meta"),
    )


def timeline_map_action(action: dict, entry_id: str | None = None, meta: dict | None = None) -> dict:
    """A map action to replay on the Cesium map (marker, layer, fit, etc.).
    Stored in the timeline so reload can re-render the map identically."""
    entry = {
        "id": entry_id or f"map-{uuid.uuid4().hex}",
        "kind": "map_action",
        "action": action,
        "timestamp": _ts(),
    }
    return merge_meta(entry, meta)


def timeline_interaction_card(
    *,
    prompt_id: str,
    decision_kind: str,
    question: str,
    options: list[dict],
    title: str | None = None,
    entry_id: str | None = None,
) -> dict:
    """Assistant inline card for bounded user choices."""
    return {
        "id": entry_id or f"card-{prompt_id}",
        "kind": "interaction_card",
        "prompt_id": prompt_id,
        "decision_kind": decision_kind,
        "title": title,
        "question": question,
        "options": options,
        "status": "pending",
        "timestamp": _ts(),
    }


# === 消息类型判断函数 ===

def classify_planner_message(context: str) -> MessageType:
    """判断 Planner 消息类型.

    Planner 消息分类：
    - interrupt: 澄清、数据请求、确认方案
    - display_message: 欢迎词、方案确认结果
    - internal: 思考过程（"我来分析..."）

    Args:
        context: 消息上下文/场景

    Returns:
        MessageType 分类
    """
    # interrupt 场景
    if context in ("intent_clarification", "data_request", "plan_confirmation"):
        return MessageType.INTERRUPT

    # display_message 场景
    if context in ("welcome", "plan_confirmed"):
        return MessageType.DISPLAY_MESSAGE

    # 其他为内部消息
    return MessageType.INTERNAL


def classify_agent_message(agent_name: str, context: str) -> MessageType:
    """判断 Agent（AmapAgent/CoderAgent）消息类型.

    Agent 消息分类：
    - tool_events: 执行进度（pending, success, error）
    - internal: 内部推理、ToolMessage

    Args:
        agent_name: Agent 名称
        context: 消息上下文/场景

    Returns:
        MessageType 分类
    """
    # tool_events 场景
    if context in ("pending", "success", "error"):
        return MessageType.TOOL_EVENT

    # Agent 的其他消息都是内部消息
    return MessageType.INTERNAL


def should_send_to_frontend(message_type: MessageType) -> bool:
    """判断消息是否应该发送到前端.

    Args:
        message_type: 消息类型分类

    Returns:
        True 如果应该发送，False 如果是内部消息
    """
    return message_type != MessageType.INTERNAL


# === Agent 执行进度辅助 ===

def create_agent_progress(
    agent: str,
    step: int,
    total: int,
    status: Literal["pending", "executing", "success", "error"],
) -> dict:
    """创建 agent_progress 状态.

    用于 Manager 在路由时更新进度指示。

    Args:
        agent: 当前执行的 Agent 名称
        step: 当前步骤号
        total: 总步骤数
        status: 执行状态

    Returns:
        agent_progress dict
    """
    return {
        "agent": agent,
        "step": step,
        "total": total,
        "status": status,
    }
