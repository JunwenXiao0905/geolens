"""State definitions for LangGraph multi-agent workflow."""

from typing import Annotated, TypedDict

from langgraph.graph.message import add_messages


def merge_timeline(left: list[dict] | None, right: list[dict] | None) -> list[dict]:
    """Reducer for the unified conversation timeline.

    The timeline is the single source of truth for what the chat UI shows:
    user bubbles, assistant text, tool cards, and map actions — in order.
    Both live streaming (each `values` event carries the full state) and
    history reload read from this one list, so they render identically.

    Append-with-replace by `id`: a new entry with an existing id replaces it
    in place (keeps original position); otherwise it is appended. This makes
    re-run-on-resume paths (inline cards, Executor request_state, history
    replay) idempotent — re-emitting the same id can't duplicate an entry.
    """
    if not left:
        return list(right or [])
    if not right:
        return list(left)

    merged = list(left)
    index = {entry.get("id"): i for i, entry in enumerate(merged) if entry.get("id")}
    for entry in right:
        entry_id = entry.get("id")
        if entry_id is not None and entry_id in index:
            merged[index[entry_id]] = entry
        else:
            if entry_id is not None:
                index[entry_id] = len(merged)
            merged.append(entry)
    return merged


class RouteSchema(TypedDict):
    """Manager output: routing decision for next agent."""

    subtask_num: int
    total_subtasks: int
    next_agent: str  # "AmapAgent" | "CoderAgent" | "Executor"
    task_description: str
    agent_input: dict
    all_results: dict
    executor_input: dict | None  # Built when all tasks complete
    done_flag: bool
    task_id: str
    tool_call_id: str


class MainState(TypedDict):
    """Main state for multi-agent collaboration graph."""

    # Conversation history
    messages: Annotated[list, add_messages]

    # Planner output
    plan: dict | None
    plan_confirmed: bool
    planner_response_complete: bool

    # InteractionAgent output
    current_user_turn: dict | None
    current_user_message: str | None
    pending_prompt: dict | None
    resolved_user_decision: dict | None
    cancellation_signal: dict | None
    revision_signal: dict | None
    executable_task: dict | None
    # InteractionAgent 需求理解产物:详细需求 spec(Manager 消费)+ 收敛计数
    detailed_spec: dict | None
    clarity_rounds: int
    final_user_response: str | None
    interaction_route: str | None
    result_context: dict | None
    guardrails: dict | None

    # Manager output
    manager_output: RouteSchema | None
    working_plan: dict | None
    task_queue: list[dict]
    active_task: dict | None
    manager_completed_tasks: list[dict]
    manager_all_results: dict
    reviewer_feedback: list[dict]
    needs_user_state: dict | None

    # Agent execution results
    last_agent: str | None  # "AmapAgent" | "CoderAgent"
    agent_output: dict | None

    # Task tracking
    completed_tasks: list[int]  # Indices of completed subtasks

    # Converged results
    all_results: dict  # {agent_name: output}

    # Reviewer output
    review_result: str | None  # "CONTINUE" | "REVISION"

    # Revision tracking: caps retries per subtask so a永远失败的 agent
    # (e.g. CoderAgent 读不到数据) cannot drive an infinite
    # ReviewerCoder→Manager→Agent loop. Reset to 0 when a subtask advances.
    revision_count: int

    # Executor input (built by Manager)
    executor_input: dict | None

    # Completion flag
    done: bool  # Set by Executor to signal workflow completion
    needs_final_response: bool  # Set by Executor so InteractionAgent writes final wording

    # Runtime info
    run_id: str
    session_id: str | None
    working_dir: str
    run_summary: dict | None

    # Frontend state (from interrupt resume)
    frontend_state: dict | None  # {layers, camera, viewport}

    # Map actions for frontend (streamed via LangGraph Platform)
    map_actions: list[dict] | None  # Actions to be executed on the map

    # Currently-loaded layers (sent by frontend with each message, so the
    # InteractionAgent can resolve deictic refs like "这些咖啡店").
    loaded_layers: list[dict] | None

    # === Frontend Display Fields ===
    # These fields are specifically for frontend display, not internal messages

    # 用户可见对话历史，使用 add_messages reducer 自动累积
    # 消息格式：{role: "assistant", content: str, timestamp: str}
    display_messages: Annotated[list[dict], add_messages]

    # 工具/Agent 执行事件列表：用于显示工具调用卡片
    tool_events: list[dict] | None  # [{tool_type, status, detail, timestamp}]

    # Agent 执行进度：显示当前执行状态
    agent_progress: dict | None  # {agent: str, step: int, total: int, status: str}

    # === Unified conversation timeline ===
    # Single source of truth for the chat UI. Ordered, id'd entries of kind
    # "user" | "assistant_text" | "tool" | "interaction_card" | "map_action".
    # Both live streaming and history reload rebuild the conversation from THIS
    # list, so they match.
    # See merge_timeline for the append-with-replace-by-id semantics.
    timeline: Annotated[list[dict], merge_timeline]
