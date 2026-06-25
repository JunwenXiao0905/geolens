"""LangGraph API router - Threads + Runs endpoints.

统一使用 SqliteSaver 作为状态持久化，不使用 SessionRepository。
支持 interrupt/resume：通过 Command(resume=value) 继续中断的图执行。
"""

import asyncio
import json
import logging
import uuid
from datetime import datetime
from typing import Any, AsyncGenerator

from fastapi import APIRouter
from fastapi.responses import StreamingResponse
from langgraph.types import Command
from langgraph.errors import GraphRecursionError

from ai_webgis_agent.core import set_correlation_ids
from ai_webgis_agent.core.observability import (
    build_run_summary,
    correlation_meta,
    generate_run_id,
    record_recent_run_summary,
    sanitize_diagnostics,
)
from ai_webgis_agent.modules.workflow.tools import create_fit_dataset_bounds_action, create_load_dataset_action
from ai_webgis_agent.utils.message_filter import timeline_assistant_text, timeline_map_action, timeline_user
from .schemas import RunRequest, HistoryRequest, ThreadStateResponse, ThreadCreateResponse

langgraph_router = APIRouter(prefix="/threads", tags=["langgraph"])

logger = logging.getLogger("ai_webgis_agent.stream")


def _with_run_summary(values: dict[str, Any], thread_id: str) -> dict[str, Any]:
    if not values:
        return values
    summary = build_run_summary(values, thread_id=thread_id)
    return {**values, "run_summary": summary}


def _safe_error_payload(error: Any, *, kind: str | None = None, message: str | None = None) -> dict[str, str]:
    payload = {"error": str(sanitize_diagnostics(message if message is not None else error))}
    if kind:
        payload["kind"] = kind
    return payload


def _resume_text_for_timeline(value: Any) -> str:
    """Normalize a Command(resume=...) value into the user-visible reply text
    for the timeline bubble."""
    if isinstance(value, dict):
        return str(value.get("confirmation") or value.get("text") or value)
    return str(value)


def _request_field(value: dict[str, Any], snake_name: str, camel_name: str) -> Any:
    if snake_name in value:
        return value[snake_name]
    return value.get(camel_name)


def _model_to_dict(value: Any) -> dict[str, Any]:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    return dict(value)


def _sync_dataset_inventory():
    from ai_webgis_agent.dependencies import (
        get_dataset_inventory_repository,
        get_dataset_repository,
        get_upload_repository,
    )

    inventory = get_dataset_inventory_repository()
    inventory.ensure_layout()
    inventory.upsert_static_datasets(get_dataset_repository().list())
    inventory.upsert_uploaded_datasets(get_upload_repository().list())
    return inventory


def _find_interaction_card(
    timeline: list[dict[str, Any]],
    *,
    card_id: str | None,
    prompt_id: str,
    extra_cards: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    for entry in [*(timeline or []), *(extra_cards or [])][::-1]:
        if not isinstance(entry, dict) or entry.get("kind") != "interaction_card":
            continue
        if card_id and entry.get("id") == card_id:
            return entry
        if not card_id and entry.get("prompt_id") == prompt_id:
            return entry
    raise ValueError("未找到待处理的交互卡片")


def _interaction_cards_from_interrupts(interrupts: Any) -> list[dict[str, Any]]:
    cards: list[dict[str, Any]] = []
    for interrupt_value in interrupts or []:
        serialized = serialize_value(interrupt_value)
        if not isinstance(serialized, dict):
            continue
        card = serialized.get("interaction_card")
        if isinstance(card, dict):
            cards.append(card)
    return cards


def _build_dataset_selection_update(
    decision: dict[str, Any],
    state_values: dict[str, Any],
    inventory: Any | None = None,
) -> dict[str, Any]:
    prompt_id = _request_field(decision, "prompt_id", "promptId")
    decision_kind = _request_field(decision, "decision_kind", "decisionKind")
    option_id = _request_field(decision, "option_id", "optionId")
    card_id = _request_field(decision, "card_id", "cardId")
    meta = correlation_meta(
        thread_id=str(state_values.get("session_id") or ""),
        run_id=state_values.get("run_id"),
    )

    if decision_kind != "dataset_selection":
        raise ValueError(f"不支持的交互决策类型：{decision_kind}")
    if not prompt_id or not option_id:
        raise ValueError("交互决策缺少 prompt_id 或 option_id")

    timeline = state_values.get("timeline") or []
    card = _find_interaction_card(timeline, card_id=card_id, prompt_id=str(prompt_id))
    if card.get("prompt_id") != prompt_id:
        raise ValueError("交互卡片 prompt_id 不匹配")
    if card.get("decision_kind") != decision_kind:
        raise ValueError("交互卡片 decision_kind 不匹配")
    if card.get("status", "pending") != "pending":
        raise ValueError("该交互卡片已经处理")

    options = card.get("options") or []
    selected_option = next(
        (option for option in options if isinstance(option, dict) and option.get("id") == option_id),
        None,
    )
    if selected_option is None:
        raise ValueError("交互卡片选项无效")

    selected_value = selected_option.get("value")
    runtime_action = selected_value.get("runtime_action") if isinstance(selected_value, dict) else None
    if isinstance(runtime_action, dict):
        map_actions = [runtime_action]
        selected_name = str(selected_option.get("label") or runtime_action.get("layerName") or runtime_action.get("routeName") or option_id)
        resolved_card = {
            **card,
            "status": "resolved",
            "selected_option_id": str(option_id),
            "detail": f"已选择：{selected_name}",
        }
        card_entry_id = resolved_card.get("id") or f"card-{prompt_id}"
        timeline_entries = [
            resolved_card,
            timeline_assistant_text(f"已加载 {selected_name} 到地图。", entry_id=f"decision-msg-{card_entry_id}-{option_id}"),
            timeline_map_action(runtime_action, entry_id=f"decision-action-{card_entry_id}-{option_id}-0", meta=meta),
        ]
        return {
            "done": True,
            "map_actions": [*(state_values.get("map_actions") or []), *map_actions],
            "timeline": timeline_entries,
        }

    dataset_id = selected_value.get("dataset_id") if isinstance(selected_value, dict) else selected_option.get("id")
    if not dataset_id:
        raise ValueError("交互卡片选项缺少受信任的数据集 id")

    dataset_inventory = inventory or _sync_dataset_inventory()
    dataset = dataset_inventory.get(str(dataset_id)).to_dataset_metadata()

    load_action = _model_to_dict(create_load_dataset_action(str(dataset_id), dataset=dataset))
    map_actions = [load_action]
    if dataset.bounds is not None:
        map_actions.append(_model_to_dict(create_fit_dataset_bounds_action(str(dataset_id), dataset=dataset)))

    resolved_card = {
        **card,
        "status": "resolved",
        "selected_option_id": str(option_id),
        "detail": f"已选择：{dataset.name}",
    }
    card_entry_id = resolved_card.get("id") or f"card-{prompt_id}"
    timeline_entries = [
        resolved_card,
        timeline_assistant_text(f"已加载 {dataset.name} 到地图。", entry_id=f"decision-msg-{card_entry_id}-{option_id}"),
    ]
    for index, action in enumerate(map_actions):
        timeline_entries.append(
            timeline_map_action(action, entry_id=f"decision-action-{card_entry_id}-{option_id}-{index}", meta=meta)
        )

    return {
        "done": True,
        "map_actions": [*(state_values.get("map_actions") or []), *map_actions],
        "timeline": timeline_entries,
    }


def _resolve_interaction_card_decision(
    decision: dict[str, Any],
    state_values: dict[str, Any],
    *,
    interrupt_cards: list[dict[str, Any]] | None = None,
) -> tuple[dict[str, Any], str]:
    prompt_id = _request_field(decision, "prompt_id", "promptId")
    decision_kind = _request_field(decision, "decision_kind", "decisionKind")
    option_id = _request_field(decision, "option_id", "optionId")
    card_id = _request_field(decision, "card_id", "cardId")

    if not prompt_id or not decision_kind or not option_id:
        raise ValueError("交互决策缺少 prompt_id、decision_kind 或 option_id")
    if decision_kind == "dataset_selection":
        raise ValueError("dataset_selection must use dataset update path")

    timeline = state_values.get("timeline") or []
    card = _find_interaction_card(
        timeline,
        card_id=card_id,
        prompt_id=str(prompt_id),
        extra_cards=interrupt_cards,
    )
    if card.get("prompt_id") != prompt_id:
        raise ValueError("交互卡片 prompt_id 不匹配")
    if card.get("decision_kind") != decision_kind:
        raise ValueError("交互卡片 decision_kind 不匹配")
    if card.get("status", "pending") != "pending":
        raise ValueError("该交互卡片已经处理")

    selected_option = next(
        (option for option in card.get("options") or [] if isinstance(option, dict) and option.get("id") == option_id),
        None,
    )
    if selected_option is None:
        raise ValueError("交互卡片选项无效")

    selected_value = selected_option.get("value")
    resume_text = ""
    if isinstance(selected_value, dict):
        resume_text = str(selected_value.get("resume") or "")
    if not resume_text:
        resume_text = str(selected_option.get("label") or option_id)

    resolved_card = {
        **card,
        "status": "resolved",
        "selected_option_id": str(option_id),
        "detail": f"已选择：{selected_option.get('label') or option_id}",
    }
    return resolved_card, resume_text


def _structured_decision_from_request(input_data: dict[str, Any]) -> dict[str, Any] | None:
    value = input_data.get("decision")
    return value if isinstance(value, dict) else None


def _decision_message_content(decision_kind: str, resume_text: str) -> str:
    if decision_kind == "clarification":
        return f"[澄清] {resume_text}"
    if decision_kind == "revision":
        return f"[修改意见] {resume_text}"
    return resume_text


def _build_interaction_decision_run_input(
    *,
    decision: dict[str, Any],
    resolved_card: dict[str, Any],
    resume_text: str,
) -> dict[str, Any]:
    decision_kind = str(_request_field(decision, "decision_kind", "decisionKind"))
    card_id = resolved_card.get("id") or f"card-{resolved_card.get('prompt_id')}"
    option_id = str(resolved_card.get("selected_option_id") or _request_field(decision, "option_id", "optionId"))
    message_id = f"decision-user-{card_id}-{option_id}"
    message_content = _decision_message_content(decision_kind, resume_text)

    return {
        "messages": [{"role": "user", "content": message_content}],
        "timeline": [
            resolved_card,
            timeline_user(resume_text, message_id),
        ],
        "pending_prompt": None,
        "resolved_user_decision": {
            "prompt_id": resolved_card.get("prompt_id"),
            "decision_kind": decision_kind,
            "option_id": option_id,
            "resume_text": resume_text,
            "value": _request_field(decision, "value", "value"),
        },
    }


def serialize_value(value: Any) -> Any:
    """Serialize a value, handling LangChain messages, Interrupts, and Pydantic models."""
    # Handle Interrupt objects (LangGraph interrupt)
    if hasattr(value, "__class__") and value.__class__.__name__ == "Interrupt":
        intr_dict = serialize_value(value.value) if hasattr(value, "value") else str(value)
        if hasattr(value, "interrupt_id"):
            intr_dict["interrupt_id"] = value.interrupt_id
        return intr_dict
    # Handle LangChain messages and other Pydantic models
    if hasattr(value, "model_dump"):
        return value.model_dump()
    elif isinstance(value, dict):
        return {k: serialize_value(v) for k, v in value.items()}
    elif isinstance(value, (list, tuple)):
        return [serialize_value(item) for item in value]
    else:
        return value


@langgraph_router.post("", response_model=ThreadCreateResponse)
async def create_thread() -> ThreadCreateResponse:
    """创建新 thread.

    直接生成 UUID，不依赖 SessionRepository。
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
    from ai_webgis_agent.graph.build import get_graph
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
    from ai_webgis_agent.graph.build import get_graph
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


async def stream_generator(
    thread_id: str,
    request: RunRequest,
) -> AsyncGenerator[str, None]:
    """SSE stream generator for LangGraph execution.

    Native async: drives the graph with `astream` (AsyncSqliteSaver checkpointer),
    so async nodes (AmapAgent/CoderAgent/Executor) run directly. Handles both new
    inputs and resume from interrupts via Command(resume=value).
    """
    from ai_webgis_agent.graph.build import get_graph
    from ai_webgis_agent.dependencies import ensure_checkpointer_ready

    set_correlation_ids(thread_id=thread_id)
    await ensure_checkpointer_ready()
    graph = get_graph()
    # recursion_limit is the hard safety net (default 25). The real guard against
    # runaway returns is the Manager's MAX_REVISIONS cap; this just stops a truly
    # pathological graph from spinning forever and surfaces it as event: error.
    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 50}

    decision = _structured_decision_from_request(request.input)
    if decision is not None:
        snapshot = await graph.aget_state(config)
        existing_values = serialize_value(snapshot.values or {})
        existing_run_id = existing_values.get("run_id")
        set_correlation_ids(thread_id=thread_id, run_id=existing_run_id)
        logger.info(
            "stream structured decision: kind=%s prompt=%s option=%s",
            _request_field(decision, "decision_kind", "decisionKind"),
            _request_field(decision, "prompt_id", "promptId"),
            _request_field(decision, "option_id", "optionId"),
        )
        try:
            decision_kind = _request_field(decision, "decision_kind", "decisionKind")
            if decision_kind == "dataset_selection":
                state_values = {**(snapshot.values or {}), "session_id": thread_id}
                update = _build_dataset_selection_update(decision, state_values)
                summary_values = {**state_values, **update}
                update["run_summary"] = build_run_summary(summary_values, thread_id=thread_id)
                record_recent_run_summary(update["run_summary"])
                await graph.aupdate_state(config, update, as_node="Executor")
                next_snapshot = await graph.aget_state(config)
                data = json.dumps(_with_run_summary(serialize_value(next_snapshot.values or {}), thread_id), ensure_ascii=False)
                yield f"event: values\ndata: {data}\n\n"
                yield "event: done\ndata: {}\n\n"
            else:
                resolved_card, resume_text = _resolve_interaction_card_decision(
                    decision,
                    snapshot.values or {},
                    interrupt_cards=_interaction_cards_from_interrupts(snapshot.interrupts),
                )
                if snapshot.interrupts:
                    card_id = resolved_card.get("id") or f"card-{resolved_card.get('prompt_id')}"
                    message_id = f"decision-user-{card_id}-{resolved_card.get('selected_option_id')}"
                    run_input = Command(
                        resume=resume_text,
                        update={
                            "timeline": [
                                resolved_card,
                                timeline_user(resume_text, message_id),
                            ],
                        },
                    )
                else:
                    run_input = _build_interaction_decision_run_input(
                        decision=decision,
                        resolved_card=resolved_card,
                        resume_text=resume_text,
                    )
                async for state in graph.astream(run_input, config, stream_mode="values"):
                    data = json.dumps(_with_run_summary(serialize_value(state), thread_id), ensure_ascii=False)
                    yield f"event: values\ndata: {data}\n\n"
                next_snapshot = await graph.aget_state(config)
                if next_snapshot.interrupts:
                    interrupts_data = [serialize_value(intr) for intr in next_snapshot.interrupts]
                    interrupt_json = json.dumps(interrupts_data, ensure_ascii=False)
                    yield f"event: interrupt\ndata: {interrupt_json}\n\n"
                yield "event: done\ndata: {}\n\n"
        except Exception as e:
            logger.exception("structured decision failed: %s", e)
            error_data = json.dumps(_safe_error_payload(e), ensure_ascii=False)
            yield f"event: error\ndata: {error_data}\n\n"
            yield "event: done\ndata: {}\n\n"
        return

    # Determine run input: resume or new message
    if request.command and request.command.resume is not None:
        snapshot = await graph.aget_state(config)
        existing_values = serialize_value(snapshot.values or {})
        existing_run_id = existing_values.get("run_id")
        set_correlation_ids(thread_id=thread_id, run_id=existing_run_id)
        # Resume from interrupt. If the frontend tagged this resume with a
        # message_id, it's a user-typed reply (clarification / confirmation /
        # revision) → inject a user bubble into the timeline at resume time.
        # Auto-resume of request_state (map state) carries no message_id.
        if request.message_id:
            resume_text = _resume_text_for_timeline(request.command.resume)
            run_input = Command(
                resume=request.command.resume,
                update={"timeline": [timeline_user(resume_text, request.message_id)]},
            )
        else:
            run_input = Command(resume=request.command.resume)
    else:
        # New input — transform frontend format
        input_data = request.input
        if "input" in input_data and isinstance(input_data["input"], dict):
            input_data = input_data["input"]

        if "message" in input_data and "messages" not in input_data:
            message_text = input_data["message"]
            run_id = None if message_text == "__welcome__" else generate_run_id()
            set_correlation_ids(thread_id=thread_id, run_id=run_id)
            run_input = {
                "messages": [{"role": "user", "content": message_text}],
                "session_id": thread_id,
            }
            if run_id:
                run_input["run_id"] = run_id
            # Record the user's message in the timeline (skip the synthetic
            # __welcome__ trigger, which isn't a real user turn).
            if message_text != "__welcome__":
                run_input["timeline"] = [timeline_user(message_text, request.message_id)]
        else:
            run_input = input_data
            run_id = generate_run_id()
            run_input.setdefault("run_id", run_id)
            run_input.setdefault("session_id", thread_id)
            set_correlation_ids(thread_id=thread_id, run_id=run_input.get("run_id"))

    is_resume = bool(request.command and request.command.resume is not None)
    logger.info("stream start (resume=%s)", is_resume)

    event_count = 0
    try:
        async for state in graph.astream(run_input, config, stream_mode="values"):
            event_count += 1
            data = json.dumps(_with_run_summary(serialize_value(state), thread_id), ensure_ascii=False)
            yield f"event: values\ndata: {data}\n\n"

        # After stream ends, check for interrupts (not included in values events)
        snapshot = await graph.aget_state(config)
        final_values = serialize_value(snapshot.values or {})
        summary = build_run_summary(final_values, thread_id=thread_id)
        if snapshot.interrupts:
            if final_values:
                record_recent_run_summary(summary)
            interrupts_data = [serialize_value(intr) for intr in snapshot.interrupts]
            stages = [i.get("stage") for i in interrupts_data if isinstance(i, dict)]
            logger.info("stream paused on interrupt: stages=%s", stages)
            interrupt_json = json.dumps(interrupts_data, ensure_ascii=False)
            yield f"event: interrupt\ndata: {interrupt_json}\n\n"
        else:
            if final_values:
                record_recent_run_summary(summary)
                await graph.aupdate_state(config, {"run_summary": summary}, as_node="InteractionAgent")
            logger.info("stream done: %d value events, next=%s", event_count, snapshot.next)

        yield "event: done\ndata: {}\n\n"
    except GraphRecursionError as e:
        # Safety net tripped — should be rare now MAX_REVISIONS caps returns.
        logger.error("graph hit recursion_limit: %s", e)
        snapshot = await graph.aget_state(config)
        summary = build_run_summary(serialize_value(snapshot.values or {}), thread_id=thread_id, error=e)
        record_recent_run_summary(summary)
        error_data = json.dumps(_safe_error_payload(e, kind="recursion_limit", message="执行超过最大步数限制，已终止"), ensure_ascii=False)
        yield f"event: error\ndata: {error_data}\n\n"
    except Exception as e:
        # Surface the real failure to the server log (was previously swallowed,
        # which is why backend logs showed only HTTP 200).
        logger.exception("graph.astream failed: %s", e)
        snapshot = await graph.aget_state(config)
        summary = build_run_summary(serialize_value(snapshot.values or {}), thread_id=thread_id, error=e)
        record_recent_run_summary(summary)
        error_data = json.dumps(_safe_error_payload(e), ensure_ascii=False)
        yield f"event: error\ndata: {error_data}\n\n"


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
