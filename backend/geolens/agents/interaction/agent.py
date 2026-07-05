"""InteractionAgent: user-facing turn boundary for AI WebGIS."""

from __future__ import annotations

import json
import hashlib
import logging
from typing import Literal, TypedDict

from langchain_core.messages import HumanMessage
from langgraph.types import interrupt

from geolens.agents.graph.state import MainState
from geolens.model.llm import create_llm
from geolens.prompts.capabilities import render_capabilities_for_prompt
from .interaction_understand import INTERACTION_UNDERSTAND_PROMPT
from .welcome import WELCOME_MESSAGE
from geolens.lib.guardrails import default_guardrail_context, request_cancellation
from geolens.tools.data_tools import get_all_datasets
from geolens.utils.llm_json import parse_llm_json
from geolens.utils.message_filter import (
    build_display_message,
    timeline_assistant_text,
    timeline_interaction_card,
)

logger = logging.getLogger("geolens.interaction")

InteractionIntent = Literal[
    "answer_only",
    "executable_task",
    "clarification_answer",
    "confirmation_answer",
    "revision",
    "cancellation",
    "unsupported",
]
InteractionDecisionKind = Literal[
    "dataset_selection",
    "clarification",
    "confirmation",
    "revision",
    "cancellation",
]

_CONFIRM_EXACT = {"ok", "okay", "yes", "y", "是", "好", "好的", "行", "可以"}
_CONFIRM_SUBSTR = ("确认", "确定", "开始执行", "没问题")
_FOLLOWUP_PREFIXES = ("[澄清]", "[补充数据]", "[修改意见]")
_CANCEL_TERMS = ("取消", "停止", "不用了", "终止", "cancel", "stop")
_REVISION_TERMS = ("修改", "调整", "改成", "换成", "重新", "revision", "revise")
_MAX_CONTEXT_CHARS = 4000
_MAX_CLARITY_ROUNDS = 3


class InteractionClassification(TypedDict):
    """Structured user-turn classification."""

    intent: InteractionIntent
    text: str
    reason: str


class PendingInteractionPrompt(TypedDict, total=False):
    """Backend-controlled prompt payload for inline interaction cards."""

    prompt_id: str
    decision_kind: InteractionDecisionKind
    title: str
    question: str
    options: list[dict]


def build_pending_prompt(
    *,
    prompt_id: str,
    decision_kind: InteractionDecisionKind,
    question: str,
    options: list[dict],
    title: str | None = None,
) -> PendingInteractionPrompt:
    """Build the backend-owned prompt state mirrored by an inline card."""
    prompt: PendingInteractionPrompt = {
        "prompt_id": prompt_id,
        "decision_kind": decision_kind,
        "question": question,
        "options": options,
    }
    if title:
        prompt["title"] = title
    return prompt


def build_interaction_card_entry(prompt: PendingInteractionPrompt, entry_id: str | None = None) -> dict:
    """Build the timeline entry for a backend-owned prompt."""
    return timeline_interaction_card(
        prompt_id=prompt["prompt_id"],
        decision_kind=prompt["decision_kind"],
        title=prompt.get("title"),
        question=prompt["question"],
        options=prompt["options"],
        entry_id=entry_id,
    )


def _message_content(message) -> str:
    """Read content from LangChain messages or serialized message dicts."""
    if isinstance(message, dict):
        return str(message.get("content") or "")
    return str(getattr(message, "content", "") or "")


def _is_human_message(message) -> bool:
    if isinstance(message, dict):
        return message.get("type") == "human" or message.get("role") == "user"
    return getattr(message, "type", None) == "human"


def _is_confirmation(text: str) -> bool:
    compact = text.strip().lower()
    if compact in _CONFIRM_EXACT:
        return True
    if any(marker in compact for marker in ("?", "？", "哪些", "什么", "如何", "怎么")):
        return False
    return any(word in text for word in _CONFIRM_SUBSTR)


def _is_followup_text(text: str) -> bool:
    return text.startswith(_FOLLOWUP_PREFIXES)


def _is_planning_message(text: str) -> bool:
    if not text or text == "__welcome__":
        return False
    if _is_confirmation(text):
        return False
    return True


def _has_active_execution(state: MainState) -> bool:
    if state.get("done") or state.get("needs_final_response"):
        return False
    return bool(
        state.get("working_plan")
        or state.get("task_queue")
        or state.get("active_task")
        or state.get("manager_output")
        or state.get("completed_tasks")
        or state.get("all_results")
        or (state.get("plan") and state.get("plan_confirmed"))
    )


def _resolved_decision_text(state: MainState) -> str:
    decision = state.get("resolved_user_decision") or {}
    return str(decision.get("resume_text") or "").strip()


def current_user_message(messages: list) -> str:
    """Return the latest real user request, excluding internal follow-up markers."""
    for message in reversed(messages):
        if not _is_human_message(message):
            continue
        text = _message_content(message).strip()
        if _is_planning_message(text) and not _is_followup_text(text):
            return text
    return ""


def current_followups(messages: list, current_message: str) -> list[str]:
    """Return clarification/revision texts that belong to the current request."""
    if not current_message:
        return []

    current_index = -1
    for i, message in enumerate(messages):
        if not _is_human_message(message):
            continue
        text = _message_content(message).strip()
        if text == current_message:
            current_index = i

    followups: list[str] = []
    for message in messages[current_index + 1 :]:
        if not _is_human_message(message):
            continue
        text = _message_content(message).strip()
        if _is_planning_message(text):
            followups.append(text)
    return followups


def _merge_result_context(state: MainState, new_turn: bool) -> dict:
    context = dict(state.get("result_context") or {})
    if not new_turn:
        return context

    previous_run: dict = {}
    if state.get("all_results"):
        previous_run["all_results"] = state.get("all_results")
    if state.get("executor_input"):
        previous_run["executor_input"] = state.get("executor_input")
    if state.get("map_actions"):
        previous_run["map_actions"] = state.get("map_actions")
    if previous_run:
        context["previous_run"] = previous_run
    return context


def new_turn_reset_update(state: MainState, current_message: str) -> dict:
    """Reset per-run execution state when a new user request starts."""
    previous_message = state.get("current_user_message")
    has_finished_execution = bool(
        state.get("done") or state.get("executor_input") or state.get("completed_tasks")
    )
    if not current_message or (current_message == previous_message and not has_finished_execution):
        return {"current_user_message": current_message}

    update = {
        "current_user_message": current_message,
        "plan": None,
        "plan_confirmed": False,
        "planner_response_complete": False,
        "manager_output": None,
        "last_agent": None,
        "agent_output": None,
        "completed_tasks": [],
        "review_result": None,
        "revision_count": 0,
        "executor_input": None,
        "done": False,
        "all_results": {},
        "map_actions": [],
        "tool_events": [],
        "agent_progress": None,
        "pending_prompt": None,
        "resolved_user_decision": None,
        "cancellation_signal": None,
        "revision_signal": None,
        "final_user_response": None,
        "executable_task": None,
        "detailed_spec": None,
        "clarity_rounds": 0,
        "needs_final_response": False,
        "working_plan": None,
        "task_queue": [],
        "active_task": None,
        "manager_completed_tasks": [],
        "manager_all_results": {},
        "reviewer_feedback": [],
        "needs_user_state": None,
        "frontend_state": None,
        "guardrails": default_guardrail_context(),
    }
    result_context = _merge_result_context(state, new_turn=True)
    if result_context:
        update["result_context"] = result_context
    return update


def compact_json(value) -> str:
    text = json.dumps(value, ensure_ascii=False, indent=2)
    if len(text) <= _MAX_CONTEXT_CHARS:
        return text
    return text[:_MAX_CONTEXT_CHARS] + "\n...（已截断）"


def completed_context_text(state: MainState, result_context: dict) -> str:
    """Summarize completed outputs without treating old turns as requests."""
    context: dict = {}
    if result_context:
        context["result_context"] = result_context
    if state.get("all_results"):
        context["current_results"] = state.get("all_results")
    if state.get("map_actions"):
        context["map_actions"] = state.get("map_actions")

    timeline_context = []
    for entry in state.get("timeline") or []:
        if not isinstance(entry, dict):
            continue
        kind = entry.get("kind")
        if kind == "map_action":
            timeline_context.append({"kind": kind, "action": entry.get("action")})
        elif kind == "tool":
            timeline_context.append(
                {
                    "kind": kind,
                    "tool_type": entry.get("tool_type"),
                    "status": entry.get("status"),
                    "detail": entry.get("detail"),
                }
            )
    if timeline_context:
        context["timeline_results"] = timeline_context[-12:]

    if not context:
        return "无"
    return compact_json(context)


def _stable_digest(value: dict) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _runtime_action_name(action: dict) -> str:
    if action.get("type") == "poi_search_result":
        return str(action.get("layerName") or f"{action.get('query') or 'POI'} POI")
    if action.get("type") == "route_layer":
        return str(action.get("routeName") or "路线规划")
    return str(action.get("layerName") or action.get("name") or action.get("type") or "地图结果")


def _runtime_action_description(action: dict) -> str:
    if action.get("type") == "poi_search_result":
        shown = len(action.get("pois") or [])
        total = action.get("total_count") or shown
        return f"当前地图结果 · POI · {shown}/{total} 条"
    if action.get("type") == "route_layer":
        distance = action.get("distance")
        duration = action.get("duration")
        details = ["当前地图结果", "路线"]
        if distance is not None:
            details.append(f"{distance} 米")
        if duration is not None:
            details.append(f"{duration} 秒")
        return " · ".join(details)
    return "当前地图结果"


def _runtime_result_actions(state: MainState) -> list[dict]:
    actions: list[dict] = []
    sources = [
        state.get("map_actions") or [],
        ((state.get("result_context") or {}).get("previous_run") or {}).get("map_actions") or [],
    ]
    seen: set[str] = set()
    for source in sources:
        for action in source:
            if not isinstance(action, dict) or action.get("type") not in {"poi_search_result", "route_layer"}:
                continue
            action_key = str(action.get("layerId") or action.get("routeId") or _stable_digest(action))
            if action_key in seen:
                continue
            seen.add(action_key)
            actions.append(action)
    return actions


def _runtime_result_options(state: MainState) -> list[dict]:
    options = []
    for action in _runtime_result_actions(state):
        action_id = str(action.get("layerId") or action.get("routeId") or _stable_digest(action))
        options.append(
            {
                "id": f"runtime-{action_id}",
                "label": _runtime_action_name(action),
                "description": _runtime_action_description(action),
                "value": {"runtime_action": action},
            }
        )
    return options


def _build_data_or_capability_response(
    datasets: list[dict],
    include_capabilities: bool,
    runtime_options: list[dict] | None = None,
) -> str:
    lines = ["当前可以使用这些数据："]
    if datasets:
        for ds in datasets:
            dataset_id = ds.get("id") or ds.get("dataset_id") or "unknown"
            name = ds.get("name") or dataset_id
            geometry_type = ds.get("geometry_type") or "unknown"
            dataset_type = ds.get("type")
            suffix = f"，{dataset_type}" if dataset_type else ""
            lines.append(f"- {name}（id: {dataset_id}，geometry: {geometry_type}{suffix}）")
    else:
        lines.append("- 暂无已登记数据集")

    if runtime_options:
        lines.extend(["", "当前地图结果："])
        for option in runtime_options:
            description = option.get("description")
            suffix = f"（{description}）" if description else ""
            lines.append(f"- {option.get('label')}{suffix}")

    if include_capabilities:
        lines.extend(
            [
                "",
                "当前支持的主要操作：",
                "- 在线 POI 搜索、地理编码、路线规划",
                "- 加载 GeoJSON 图层、标注点位、绘制路线",
                "- 对已有点/面数据做缓冲区、空间查询和导出",
            ]
        )
    return "\n".join(lines)


def _dataset_selection_options(datasets: list[dict]) -> list[dict]:
    options = []
    for dataset in datasets:
        dataset_id = dataset.get("id") or dataset.get("dataset_id")
        if not dataset_id:
            continue
        name = dataset.get("name") or dataset_id
        source_type = dataset.get("source_type") or dataset.get("type") or "static"
        geometry_type = dataset.get("geometry_type") or "unknown"
        feature_count = dataset.get("feature_count")
        detail = f"{source_type} · {geometry_type}"
        if feature_count is not None:
            detail += f" · {feature_count} features"
        options.append(
            {
                "id": str(dataset_id),
                "label": str(name),
                "description": detail,
                "value": {
                    "dataset_id": str(dataset_id),
                    "source_type": source_type,
                },
            }
        )
    return options


def build_clarification_prompt(
    *, question: str, options: list[dict], title: str = "需要澄清"
) -> PendingInteractionPrompt:
    """Intent-clarification card driven by LLM-generated candidate options (≤4).

    options 来自需求理解 LLM 的收敛候选(clarify_mode=choose/ask_with_options)。用户既能
    点候选、也能在输入框自由回答(前端常驻输入框)。硬上限 4 个选项。
    """
    return build_pending_prompt(
        prompt_id="intent-clarification",
        decision_kind="clarification",
        title=title,
        question=question,
        options=list(options)[:4],
    )


def build_data_request_prompt(missing: list[str]) -> PendingInteractionPrompt:
    missing_text = "、".join(missing) if missing else "必要数据"
    return build_pending_prompt(
        prompt_id="data-request",
        decision_kind="clarification",
        title="需要数据",
        question=f"缺少 {missing_text}。请上传相关 GeoJSON，或回复已有数据集名称。",
        options=[
            {
                "id": "provide_dataset",
                "label": "补充数据集",
                "description": "输入已上传或已登记的数据集名称。",
                "value": {"resume": ""},
            }
        ],
    )


def build_confirmation_prompt(plan: dict) -> PendingInteractionPrompt:
    intent = plan.get("intent") or "执行计划"
    return build_pending_prompt(
        prompt_id="plan-confirmation",
        decision_kind="confirmation",
        title="确认执行方案",
        question="确认执行该方案？",
        options=[
            {
                "id": "confirm",
                "label": "开始执行",
                "description": intent,
                "value": {"resume": "确认"},
            },
            {
                "id": "revise",
                "label": "修改方案",
                "description": "通过输入框补充修改意见。",
                "value": {"resume": ""},
            },
            {
                "id": "cancel",
                "label": "取消",
                "description": "不执行当前方案。",
                "value": {"resume": "取消"},
            },
        ],
    )


def build_cancellation_prompt() -> PendingInteractionPrompt:
    return build_pending_prompt(
        prompt_id="cancellation",
        decision_kind="cancellation",
        title="取消任务",
        question="要停止后续任务吗？",
        options=[
            {
                "id": "cancel",
                "label": "停止后续任务",
                "value": {"resume": "取消"},
            },
            {
                "id": "continue",
                "label": "继续执行",
                "value": {"resume": "继续"},
            },
        ],
    )


def prompt_to_interrupt(
    *,
    stage: str,
    message: str,
    prompt: PendingInteractionPrompt,
    plan: dict | None = None,
) -> dict:
    """Build a LangGraph interrupt payload with an inline-card mirror."""
    payload = {
        "stage": stage,
        "message": message,
        "question": prompt["question"],
        "interaction_card": build_interaction_card_entry(prompt),
        "pending_prompt": prompt,
    }
    if plan is not None:
        payload["plan"] = plan
    return payload


def build_data_or_capability_update(
    state: MainState,
    current_message: str,
    reset_update: dict | None = None,
) -> dict:
    """Build a direct dataset/capability answer with an optional selection card."""
    datasets = get_all_datasets.invoke({})
    include_capabilities = any(
        term in current_message.lower()
        for term in ("能力", "功能", "操作", "能做什么", "支持什么", "会做什么")
    )
    runtime_options = _runtime_result_options(state)
    response_text = _build_data_or_capability_response(datasets, include_capabilities, runtime_options)
    timeline_entries = [timeline_assistant_text(response_text)]
    options = [*_dataset_selection_options(datasets), *runtime_options]
    pending_prompt = None
    if options:
        pending_prompt = build_pending_prompt(
            prompt_id="dataset-selection",
            decision_kind="dataset_selection",
            title="选择要加载的数据",
            question="要把哪个数据集加载到地图？",
            options=options,
        )
        # entry_id 含 run_id:同一 run 内稳定(卡片 pending→resolved 可原地更新);
        # 跨 run(重复问“有啥可以加载的”)则不同 → 前端 mergeTimeline 追加新卡片而非复用旧位置。
        card_key = _stable_digest({"run": state.get("run_id") or "", "message": current_message, "options": options})
        timeline_entries.append(timeline_interaction_card(**pending_prompt, entry_id=f"card-dataset-selection-{card_key}"))

    update = {
        **(reset_update or {}),
        "display_messages": [build_display_message(response_text)],
        "timeline": timeline_entries,
        "plan": None,
        "plan_confirmed": False,
        "planner_response_complete": True,
        "interaction_route": "END",
        "final_user_response": response_text,
    }
    if pending_prompt is not None:
        update["pending_prompt"] = pending_prompt
    return update


def build_final_response_update(state: MainState) -> dict:
    """Build the user-facing final response after Executor adapts outputs."""
    executor_input = state.get("executor_input") or {}
    map_actions = state.get("map_actions") or []
    message = str(executor_input.get("message") or "任务已完成")
    action_count = len(map_actions)
    data_count = len(executor_input.get("data_outputs") or [])
    report_count = len(executor_input.get("report_outputs") or [])

    parts = [message.rstrip("。")]
    if action_count:
        parts.append(f"地图已更新，新增 {action_count} 个地图操作")
    if data_count:
        parts.append(f"生成 {data_count} 个数据结果")
    if report_count:
        parts.append(f"生成 {report_count} 个报告结果")
    for action in map_actions:
        if not isinstance(action, dict) or action.get("type") != "poi_search_result":
            continue
        shown = len(action.get("pois") or [])
        total = int(action.get("total_count") or shown)
        parts.append(f"{action.get('query') or 'POI'} 本次展示 {shown} 条，总结果 {total} 条")
        if total > shown:
            parts.append("可以继续让我追加下一页")
    response_text = "。".join(part for part in parts if part) + "。"

    run_key = hashlib.sha1(
        json.dumps(executor_input, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    ).hexdigest()[:12]
    return {
        "display_messages": [build_display_message(response_text)],
        "timeline": [timeline_assistant_text(response_text, entry_id=f"final-msg-{run_key}")],
        "interaction_route": "END",
        "final_user_response": response_text,
        "needs_final_response": False,
    }


def build_needs_user_update(state: MainState) -> dict:
    """Turn Manager-owned needs-user state into an InteractionAgent prompt."""
    needs_user_state = state.get("needs_user_state") or {}
    stage = needs_user_state.get("stage")
    message = str(needs_user_state.get("message") or "我需要更多信息才能继续。")
    if stage == "frontend_state_request":
        frontend_state = interrupt({
            "kind": "request_state",
            "reason": message,
            "stage": "target_recognition_frontend_state",
        })
        return {
            "frontend_state": frontend_state if isinstance(frontend_state, dict) else {},
            "needs_user_state": None,
            "pending_prompt": None,
            "interaction_route": "Manager",
            "final_user_response": None,
        }
    if stage == "data_request":
        prompt = build_data_request_prompt(list(needs_user_state.get("missing") or []))
    else:
        # intent_clarification 已撤(意图澄清移到 InteractionAgent 需求理解环节)；
        # Manager 不再产此 stage，到此仅作防御，不弹开放问卡。
        return {
            "display_messages": [build_display_message(message)],
            "timeline": [timeline_assistant_text(message, entry_id=f"needs-user-msg-{stage or 'unknown'}")],
            "pending_prompt": None,
            "needs_user_state": None,
            "interaction_route": "END",
            "final_user_response": message,
        }

    return {
        "display_messages": [build_display_message(message)],
        "timeline": [
            timeline_assistant_text(message, entry_id=f"needs-user-msg-{stage or 'clarify'}"),
            build_interaction_card_entry(prompt, entry_id=f"needs-user-card-{stage or prompt['prompt_id']}"),
        ],
        "pending_prompt": prompt,
        "needs_user_state": None,
        "interaction_route": "END",
        "final_user_response": message,
    }


def classify_turn(state: MainState) -> InteractionClassification:
    """Classify the current user turn into a backend-controlled intent."""
    decision = state.get("resolved_user_decision") or {}
    if decision:
        decision_kind = decision.get("decision_kind")
        option_id = decision.get("option_id")
        text = _resolved_decision_text(state)
        if decision_kind == "clarification":
            return {"intent": "clarification_answer", "text": text, "reason": "structured_clarification"}
        if decision_kind == "confirmation":
            if option_id == "cancel":
                return {"intent": "cancellation", "text": text or "取消", "reason": "structured_confirmation_cancel"}
            if option_id == "revise":
                return {"intent": "revision", "text": text, "reason": "structured_confirmation_revision"}
            return {"intent": "confirmation_answer", "text": text or "确认", "reason": "structured_confirmation"}
        if decision_kind == "revision":
            return {"intent": "revision", "text": text, "reason": "structured_revision"}
        if decision_kind == "cancellation":
            if option_id == "continue":
                return {"intent": "confirmation_answer", "text": text or "继续", "reason": "structured_cancellation_continue"}
            return {"intent": "cancellation", "text": text or "取消", "reason": "structured_cancellation"}

    messages = state.get("messages", [])
    last = _message_content(messages[-1]).strip() if messages else ""
    if last == "__welcome__":
        return {"intent": "answer_only", "text": last, "reason": "welcome"}
    if not last:
        return {"intent": "unsupported", "text": "", "reason": "empty"}

    compact = last.lower()
    if any(term in compact for term in _CANCEL_TERMS):
        return {"intent": "cancellation", "text": last, "reason": "cancel_keyword"}

    pending_prompt = state.get("pending_prompt") or {}
    decision_kind = pending_prompt.get("decision_kind")
    if decision_kind == "clarification":
        return {"intent": "clarification_answer", "text": last, "reason": "pending_clarification"}
    if decision_kind == "confirmation":
        if _is_confirmation(last):
            return {"intent": "confirmation_answer", "text": last, "reason": "pending_confirmation"}
        return {"intent": "revision", "text": last, "reason": "confirmation_revision"}

    if _is_confirmation(last):
        return {"intent": "confirmation_answer", "text": last, "reason": "confirmation_keyword"}
    if any(term in compact for term in _REVISION_TERMS):
        return {"intent": "revision", "text": last, "reason": "revision_keyword"}
    # 数据/能力清单类提问不再走关键字短路 —— 统一落 executable_task 交 LLM 判定
    # (INTERACTION_UNDERSTAND_PROMPT 的决策树+反例负责区分“问清单”vs“具体动作”)。
    return {"intent": "executable_task", "text": current_user_message(messages) or last, "reason": "default"}


def _loaded_layers_from_timeline(timeline: list) -> list[dict]:
    """Best-effort fallback: derive loaded layers from timeline map_action entries
    (used when the frontend didn't send loaded_layers)."""
    layers: list[dict] = []
    seen: set[str] = set()
    for entry in timeline or []:
        if not isinstance(entry, dict) or entry.get("kind") != "map_action":
            continue
        action = entry.get("detail") if isinstance(entry.get("detail"), dict) else entry
        lid = action.get("layerId") or action.get("layer_id") or action.get("id")
        if not lid or lid in seen:
            continue
        seen.add(lid)
        source = action.get("source") if isinstance(action.get("source"), dict) else {}
        layers.append({
            "id": lid,
            "name": action.get("layerName") or action.get("layer_name") or lid,
            "type": action.get("type"),
            "datasetId": (source.get("metadata") or {}).get("datasetId"),
            "visible": True,
        })
    return layers


def _understand_user_need(state: MainState, classification: InteractionClassification) -> dict | None:
    """LLM 需求理解:判清晰度,产出 detailed_spec 或澄清(文字追问/候选卡片)。

    只对 executable_task(新需求)或收敛卡自由文本续接触发。返回 interaction_node 的
    update,或 None 表示理解失败/应落 legacy。澄清形态(ask/choose/ask_with_options)由
    LLM 依答案空间决定:发散用文字追问,可枚举用候选卡片。
    """
    messages = state.get("messages", [])
    # 优先从 messages 取最新 planning 消息 —— state["current_user_message"] 是
    # interaction_node 在本轮 update 里才算出的,update 应用前仍是上一轮的陈旧值,
    # 会把上一条消息喂给 LLM(如把“识别水体”误当上一条“有啥可以加载的”)。
    current_message = (
        current_user_message(messages)
        or classification.get("text", "")
        or str(state.get("current_user_message") or "").strip()
    )
    followups = current_followups(messages, current_message)
    decision_text = _resolved_decision_text(state)
    if decision_text and decision_text not in followups:
        followups.append(decision_text)
    result_context = state.get("result_context") or {}

    # 最近对话历史:让多轮收敛续接有上下文(如 ask 后用户答“火锅”能联系到上轮“推荐吃什么”)
    recent: list[str] = []
    for message in reversed(messages[-8:]):
        if _is_human_message(message):
            text = _message_content(message).strip()
            if text and text not in recent:
                recent.append(text)
    recent.reverse()
    history_text = "\n".join(recent[-6:]) or "无"

    # Currently-loaded layers (from frontend; fallback to timeline-derived).
    loaded = state.get("loaded_layers")
    if not loaded:
        loaded = _loaded_layers_from_timeline(state.get("timeline") or [])
    loaded_text = (
        "无"
        if not loaded
        else "\n".join(
            f"- {l.get('name') or l.get('id')}（id: {l.get('id')}, "
            f"type: {l.get('type') or l.get('resultKind')}, "
            f"datasetId: {l.get('datasetId')}, visible: {l.get('visible', True)}）"
            for l in loaded
        )
    )

    context = (
        f"## 最近对话（含本轮与历史，按顺序）\n{history_text}\n\n"
        f"## 本轮用户消息\n{current_message}\n\n"
        f"## 交互补充（之前的澄清/补充）\n" + ("\n".join(followups) if followups else "无") + "\n\n"
        f"## 已完成上下文（结果/地图图层）\n"
        + (json.dumps(result_context, ensure_ascii=False) if result_context else "无") + "\n\n"
        f"## 当前地图已加载图层（用户视角；用户说“这些/这个/刚才那个”默认指这些）\n{loaded_text}"
    )

    try:
        llm = create_llm("planner")
        response = llm.invoke([
            HumanMessage(content=INTERACTION_UNDERSTAND_PROMPT + "\n\n" + render_capabilities_for_prompt() + "\n\n" + context)
        ])
    except Exception:
        logger.warning("[interaction] understand LLM call failed; fallback to legacy path", exc_info=True)
        return None
    parsed = parse_llm_json(response.content)
    if not parsed:
        logger.warning("[interaction] understand LLM parse failed; fallback to legacy path")
        return None

    clarity = parsed.get("clarity")
    spec = parsed.get("detailed_spec") or {}
    rounds = int(state.get("clarity_rounds") or 0)

    def _manager_route(spec_dict: dict, reason: str) -> dict:
        return {
            "detailed_spec": spec_dict,
            "executable_task": {
                "text": str(spec_dict.get("summary") or current_message),
                "followups": followups,
                "intent": "executable_task",
                "reason": reason,
            },
            "interaction_route": "Manager",
            "clarity_rounds": 0,
                "current_user_turn": classification,
            "plan_confirmed": True,
            "planner_response_complete": True,
        }

    def _end_reply(reply: str, *, clear_rounds: bool = True) -> dict:
        return {
            "final_user_response": reply,
            "display_messages": [build_display_message(reply)],
            "timeline": [timeline_assistant_text(reply)],
            "interaction_route": "END",
            "detailed_spec": None,
            "clarity_rounds": 0 if clear_rounds else rounds,
                "current_user_turn": classification,
        }

    def _ask_reply(question: str) -> dict:
        """文字追问:发 assistant_text，无卡片（用户在输入框自由答）。"""
        return {
            "display_messages": [build_display_message(question)],
            "timeline": [timeline_assistant_text(question, entry_id=f"intent-clarify-ask-r{rounds}")],
            "interaction_route": "END",
            "clarity_rounds": rounds,
                "current_user_turn": classification,
        }

    if clarity == "out_of_scope":
        return _end_reply(parsed.get("reply_text") or "这超出了我目前的能力范围，换个跟地图/地理相关的问题试试？")

    if clarity == "data_or_capability_question":
        # LLM 判定为数据/能力清单类提问 → 直接出数据卡片(不进 Manager/CoderAgent)。
        # “识别/标注具体对象”等动作请求由 prompt 的决策树+反例保证被判为 clear,无需此处硬兜底。
        logger.info("[interaction] data/capability question -> dataset card | msg=%s", current_message)
        return build_data_or_capability_update(state, current_message)

    if clarity == "clear":
        if not spec.get("task_type"):
            spec["task_type"] = "mixed"
        return _manager_route(spec, "understood")

    # needs_options:形态由 LLM 的 clarify_mode 决定(ask 文字追问 / choose 候选卡片 / 两者)
    rounds += 1
    if rounds > _MAX_CLARITY_ROUNDS:
        if spec.get("task_type") or spec.get("operations") or spec.get("targets"):
            return _manager_route(spec or {"summary": current_message, "task_type": "mixed"}, "understood_forced")
        return _end_reply(parsed.get("reply_text") or "我暂时没能理解这个需求，能换个方式描述吗？")

    mode = parsed.get("clarify_mode") or "ask_with_options"
    question = parsed.get("reply_text") or "请补充更多信息。"

    if mode == "ask":
        # 纯文字追问:答案发散,用户在输入框自由答(无卡片)
        return _ask_reply(question)

    # choose / ask_with_options:候选卡片(用户可点选,也可在输入框自由答)
    raw_options = parsed.get("options") or []
    options = []
    for idx, opt in enumerate(raw_options[:4]):
        opt_id = opt.get("id") or f"opt-{idx + 1}"
        options.append({
            "id": opt_id,
            "label": str(opt.get("label") or "选项"),
            "description": str(opt.get("description") or ""),
            "value": {"resume": str(opt.get("label") or opt_id), "spec_delta": opt.get("spec_delta") or {}},
        })
    if not options:
        # LLM 选了卡片但没给候选 → 退化为文字追问
        return _ask_reply(question)
    prompt = build_clarification_prompt(question=question, options=options)
    card_entry = build_interaction_card_entry(prompt, entry_id=f"intent-clarify-card-r{rounds}")
    return {
        "pending_prompt": prompt,
        "clarity_rounds": rounds,
        "interaction_route": "END",
        "current_user_turn": classification,
        "display_messages": [],
        "timeline": [card_entry],
    }


def _spec_from_decision(state: MainState) -> dict | None:
    """收敛候选点选:把候选 spec_delta 落成 detailed_spec 交 Manager。

    只处理“用户点了候选 option”(resolved_user_decision.value.spec_delta 有值)。返回 None
    表示不是点选续接(自由文本/data_request resume 等),由 interaction_node 决定后续
    (收敛卡自由文本 → 再理解;data_request resume → legacy)。
    """
    decision = state.get("resolved_user_decision") or {}
    value = decision.get("value") or {}
    spec_delta = value.get("spec_delta")
    if not spec_delta:
        return None
    spec = dict(spec_delta)
    if not spec.get("task_type"):
        spec["task_type"] = "mixed"
    summary = str(spec.get("summary") or "")
    return {
        "detailed_spec": spec,
        "executable_task": {"text": summary, "followups": [], "intent": "executable_task", "reason": "clarified"},
        "interaction_route": "Manager",
        "clarity_rounds": 0,
        "plan_confirmed": True,
        "planner_response_complete": True,
    }


def interaction_node(state: MainState) -> dict:
    """Classify the user turn and handle answer-only boundary cases."""
    if state.get("needs_final_response"):
        logger.info("[interaction] finalizing executor output")
        return build_final_response_update(state)
    if state.get("needs_user_state") and not state.get("pending_prompt"):
        logger.info("[interaction] rendering manager needs-user prompt")
        return build_needs_user_update(state)

    classification = classify_turn(state)
    text = classification["text"]
    active_execution = _has_active_execution(state)
    preserves_current_task = (
        classification["intent"] in {"clarification_answer", "confirmation_answer"}
        or (active_execution and classification["intent"] in {"cancellation", "revision"})
    )

    if text == "__welcome__":
        logger.info("[interaction] welcome")
        return {
            "current_user_turn": classification,
            "display_messages": [build_display_message(WELCOME_MESSAGE)],
            "timeline": [timeline_assistant_text(WELCOME_MESSAGE, entry_id="welcome")],
            "plan": None,
            "plan_confirmed": False,
            "planner_response_complete": True,
            "interaction_route": "END",
            "final_user_response": WELCOME_MESSAGE,
        }

    current_message = str(state.get("current_user_message") or "").strip() if preserves_current_task else ""
    current_message = current_message or current_user_message(state.get("messages", [])) or text
    reset_update = (
        {"current_user_message": current_message, "pending_prompt": None}
        if preserves_current_task
        else new_turn_reset_update(state, current_message)
    )
    base_update = {
        **reset_update,
        "current_user_turn": classification,
        "interaction_route": "Manager",
    }

    if classification["intent"] == "cancellation":
        if active_execution:
            logger.info("[interaction] cancellation signal for active execution")
            return {
                **base_update,
                "cancellation_signal": {"requested": True, "text": text},
                "guardrails": request_cancellation(state.get("guardrails"), text),
                "resolved_user_decision": None,
            }

        response_text = "已收到取消请求；当前没有正在执行的任务。"
        logger.info("[interaction] cancellation signal")
        return {
            **base_update,
            "cancellation_signal": {"requested": True, "text": text},
            "guardrails": request_cancellation(state.get("guardrails"), text),
            "display_messages": [build_display_message(response_text)],
            "timeline": [timeline_assistant_text(response_text)],
            "interaction_route": "END",
            "final_user_response": response_text,
        }

    if classification["intent"] == "unsupported":
        response_text = "我还没有收到可以处理的 GIS 请求。"
        return {
            **base_update,
            "display_messages": [build_display_message(response_text)],
            "timeline": [timeline_assistant_text(response_text)],
            "interaction_route": "END",
            "final_user_response": response_text,
        }

    # 需求理解(InteractionAgent 主动收敛):新需求(executable_task)过理解 LLM；
    # 收敛候选续接(clarification_answer)把候选 spec_delta 落成 detailed_spec。
    # 两者都返回 None 时落下面的 legacy executable_task 路径。合并 base_update 以保留
    # new_turn_reset 的执行态重置(completed_tasks/all_results/executor_input 等)。
    if classification["intent"] == "executable_task":
        understood = _understand_user_need(state, classification)
        if understood is not None:
            result = {**base_update, **understood}
            result.setdefault("pending_prompt", None)
            return result
    if classification["intent"] == "clarification_answer":
        spec_update = _spec_from_decision(state)
        if spec_update is not None:
            result = {**base_update, **spec_update}
            result.setdefault("pending_prompt", None)
            return result
        # 非点选(自由文本):收敛卡(intent-clarification)的自由回复 → 再理解;
        # data_request resume 等 → 落下面的 legacy 路径
        pending = state.get("pending_prompt") or {}
        if pending.get("prompt_id") == "intent-clarification":
            understood = _understand_user_need(state, classification)
            if understood is not None:
                result = {**base_update, **understood}
                result.setdefault("pending_prompt", None)
                return result

    followups = current_followups(state.get("messages", []), current_message)
    decision_text = _resolved_decision_text(state)
    if decision_text and decision_text not in followups:
        followups.append(decision_text)
    if classification["intent"] == "revision":
        base_update["revision_signal"] = {"requested": True, "text": text}

    update = {
        **base_update,
        "executable_task": {
            "text": current_message,
            "followups": followups,
            "intent": classification["intent"],
            "reason": classification["reason"],
        },
        "plan_confirmed": True,
        "planner_response_complete": True,
        "resolved_user_decision": None,
    }
    if classification["intent"] != "confirmation_answer":
        update["plan"] = None
    return update


def interaction_router(state: MainState) -> str:
    """Route after InteractionAgent."""
    if state.get("interaction_route") == "END":
        return "END"
    return state.get("interaction_route") or "Manager"
