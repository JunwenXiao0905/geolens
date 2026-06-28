"""LangGraph API router - Threads + Runs endpoints.

统一使用 SqliteSaver 作为状态持久化。
支持 interrupt/resume：通过 Command(resume=value) 继续中断的图执行。

业务逻辑(SSE 序列化、交互卡片决策、stream_generator)在 service.py。
"""

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter
from fastapi.responses import StreamingResponse

from .schemas import HistoryRequest, RunRequest, ThreadCreateResponse, ThreadStateResponse
from .service import _with_run_summary, serialize_value, stream_generator

langgraph_router = APIRouter(prefix="/threads", tags=["langgraph"])


@langgraph_router.post("", response_model=ThreadCreateResponse)
async def create_thread() -> ThreadCreateResponse:
    """创建新 thread.

    直接生成 UUID。
    SqliteSaver 在第一次 stream_run 时自动初始化状态。
    """
    thread_id = str(uuid.uuid4())
    created_at = datetime.now().isoformat()

    return ThreadCreateResponse(
        thread_id=thread_id,
        created_at=created_at,
    )


@langgraph_router.get("/{thread_id}/state", response_model=ThreadStateResponse)
async def get_state(thread_id: str) -> ThreadStateResponse:
    """获取 thread 当前状态.

    直接从 LangGraph SqliteSaver 获取状态，保证与 stream_run 一致。
    """
    from ai_webgis_agent.agents.graph.build import get_graph
    from ai_webgis_agent.dependencies import ensure_checkpointer_ready
    from datetime import datetime

    await ensure_checkpointer_ready()
    graph = get_graph()
    config = {"configurable": {"thread_id": thread_id}}

    state = await graph.aget_state(config)
    serialized_values = _with_run_summary(serialize_value(state.values or {}), thread_id)

    # Handle both datetime and string for created_at
    created_at_str = None
    if state.created_at:
        if isinstance(state.created_at, str):
            created_at_str = state.created_at
        elif isinstance(state.created_at, datetime):
            created_at_str = state.created_at.isoformat()
        else:
            created_at_str = str(state.created_at)

    return ThreadStateResponse(
        values=serialized_values,
        next=list(state.next) if state.next else [],
        created_at=created_at_str,
    )


@langgraph_router.post("/{thread_id}/history")
async def get_history(thread_id: str, request: HistoryRequest) -> list[dict[str, Any]]:
    """获取 thread 历史 checkpoints.

    调用 graph.get_state_history() 获取 SqliteSaver 中持久化的历史状态。
    用于前端加载对话历史。
    """
    from ai_webgis_agent.agents.graph.build import get_graph
    from ai_webgis_agent.dependencies import ensure_checkpointer_ready
    from datetime import datetime

    await ensure_checkpointer_ready()
    graph = get_graph()
    config = {"configurable": {"thread_id": thread_id}}

    def format_datetime(value) -> str | None:
        """Convert datetime to ISO string, handling both datetime and string inputs."""
        if value is None:
            return None
        if isinstance(value, str):
            return value
        if isinstance(value, datetime):
            return value.isoformat()
        return str(value)

    history_items = []
    i = 0
    async for state in graph.aget_state_history(config):
        if i >= request.limit:
            break
        i += 1
        created_at_str = format_datetime(state.created_at)
        if request.before and created_at_str:
            if created_at_str >= request.before:
                continue

        history_items.append({
            "values": _with_run_summary(serialize_value(state.values or {}), thread_id),
            "config": state.config,
            "created_at": created_at_str,
        })

    return history_items


@langgraph_router.post("/{thread_id}/runs/stream")
async def stream_run(thread_id: str, request: RunRequest):
    """创建 run 并 SSE 流式返回.

    Supports both new input and resume from interrupt:
    - New input: { input: { message: "..." } }
    - Resume: { input: {}, command: { resume: "user_response" } }
    """
    return StreamingResponse(
        stream_generator(thread_id, request),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )


@langgraph_router.delete("/{thread_id}")
async def delete_thread(thread_id: str) -> dict[str, str]:
    """删除 thread.

    清理 LangGraph checkpointer 中该 thread 的 checkpoints/writes。
    """
    from ai_webgis_agent.dependencies import ensure_checkpointer_ready

    checkpointer = await ensure_checkpointer_ready()
    await checkpointer.adelete_thread(thread_id)
    return {"status": "deleted", "thread_id": thread_id}
