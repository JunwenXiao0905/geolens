"""Lightweight observability helpers for AI WebGIS graph runs."""

from __future__ import annotations

import re
import uuid
from collections import Counter, deque
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from os import PathLike, fspath
from pathlib import PurePosixPath
from typing import Any

_RECENT_RUN_SUMMARIES: deque[dict[str, Any]] = deque(maxlen=25)

_SENSITIVE_KEY_RE = re.compile(r"(api[_-]?key|token|secret|password|authorization|credential)", re.I)
_WINDOWS_PATH_RE = re.compile(r"(?<![A-Za-z0-9%])[A-Za-z]:[\\/][^\s\"']+")
_PRIVATE_UNIX_PATH_RE = re.compile(r"(?<![A-Za-z0-9])/(tmp|var/tmp|home|root|Users|mnt|app)(/[^\s\"']*)?")
_STACK_RE = re.compile(r"Traceback \(most recent call last\)|\n\s+File \"[^\"]+\", line \d+", re.I)
_SECRET_VALUE_RE = re.compile(r"(sk-[A-Za-z0-9_-]{12,}|Bearer\s+[A-Za-z0-9._-]{12,}|key=[A-Za-z0-9_-]{12,})", re.I)


def utc_now_iso() -> str:
    return datetime.now(UTC).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def generate_run_id() -> str:
    return f"run-{uuid.uuid4().hex[:12]}"


def task_id_for_index(run_id: str | None, task_index: int) -> str:
    prefix = _safe_id_part(run_id or "run")
    return f"task-{prefix}-{task_index + 1}"


def tool_call_id_for_task(task_id: str | None, tool_type: str | None) -> str:
    task = _safe_id_part(task_id or "task")
    tool = _safe_id_part(tool_type or "tool")
    return f"tool-{task}-{tool}"


def correlation_meta(
    *,
    thread_id: str | None = None,
    run_id: str | None = None,
    task_id: str | None = None,
    tool_call_id: str | None = None,
) -> dict[str, str]:
    meta: dict[str, str] = {}
    for key, value in (
        ("thread_id", thread_id),
        ("run_id", run_id),
        ("task_id", task_id),
        ("tool_call_id", tool_call_id),
    ):
        if value:
            meta[key] = str(value)
    return meta


def merge_meta(payload: dict[str, Any], meta: Mapping[str, Any] | None) -> dict[str, Any]:
    clean_meta = {str(key): str(value) for key, value in (meta or {}).items() if value is not None}
    if not clean_meta:
        return payload
    merged = dict(payload)
    existing = merged.get("meta") if isinstance(merged.get("meta"), dict) else {}
    merged["meta"] = {**existing, **clean_meta}
    for key in ("thread_id", "run_id", "task_id", "tool_call_id"):
        if key in clean_meta:
            merged[key] = clean_meta[key]
    return merged


def annotate_tool_events(
    events: Sequence[dict[str, Any]] | None,
    *,
    thread_id: str | None = None,
    run_id: str | None = None,
    task_id: str | None = None,
    tool_call_id: str | None = None,
) -> list[dict[str, Any]]:
    base_meta = correlation_meta(
        thread_id=thread_id,
        run_id=run_id,
        task_id=task_id,
        tool_call_id=tool_call_id,
    )
    annotated = []
    for index, event in enumerate(events or []):
        event_meta = dict(base_meta)
        if not event_meta.get("tool_call_id"):
            event_meta["tool_call_id"] = tool_call_id_for_task(
                task_id,
                str(event.get("tool_type") or f"tool-{index + 1}"),
            )
        annotated.append(merge_meta(dict(event), event_meta))
    return annotated


def sanitize_diagnostics(value: Any) -> Any:
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            key_text = str(key)
            if _SENSITIVE_KEY_RE.search(key_text):
                result[key_text] = "[redacted-secret]"
            else:
                result[key_text] = sanitize_diagnostics(item)
        return result
    if isinstance(value, list):
        return [sanitize_diagnostics(item) for item in value[:100]]
    if isinstance(value, tuple):
        return [sanitize_diagnostics(item) for item in value[:100]]
    if isinstance(value, str):
        return _sanitize_string(value)
    if isinstance(value, BaseException):
        return _sanitize_string(str(value))
    if isinstance(value, PathLike):
        return _sanitize_string(fspath(value))
    return value


def build_run_summary(
    state: Mapping[str, Any] | None,
    *,
    thread_id: str | None = None,
    error: Any | None = None,
) -> dict[str, Any]:
    values = dict(state or {})
    guardrails = values.get("guardrails") if isinstance(values.get("guardrails"), dict) else {}
    failure = guardrails.get("last_failure") if isinstance(guardrails, dict) else None
    if error is not None and not failure:
        failure = {"kind": "exception", "message": str(error)}

    executor_input = values.get("executor_input") if isinstance(values.get("executor_input"), dict) else {}
    tool_events = values.get("tool_events") if isinstance(values.get("tool_events"), list) else []
    map_actions = values.get("map_actions") if isinstance(values.get("map_actions"), list) else []
    manager_completed = values.get("manager_completed_tasks") if isinstance(values.get("manager_completed_tasks"), list) else []
    working_plan = values.get("working_plan") if isinstance(values.get("working_plan"), dict) else {}
    manager_output = values.get("manager_output") if isinstance(values.get("manager_output"), dict) else {}

    final_status = _final_status(values, failure)
    data_outputs = list(executor_input.get("data_outputs") or [])
    report_outputs = list(executor_input.get("report_outputs") or [])

    summary = {
        "thread_id": thread_id or values.get("session_id"),
        "run_id": values.get("run_id"),
        "final_status": final_status,
        "route": {
            "intent": (values.get("current_user_turn") or {}).get("intent")
            if isinstance(values.get("current_user_turn"), dict)
            else None,
            "interaction_route": values.get("interaction_route"),
            "next_agent": manager_output.get("next_agent"),
            "plan_intent": (values.get("plan") or {}).get("intent") if isinstance(values.get("plan"), dict) else None,
        },
        "counts": {
            "executed_tasks": len([task for task in manager_completed if task.get("status") == "completed"]),
            "completed_task_records": len(manager_completed),
            "total_tasks": int(working_plan.get("total_subtasks") or manager_output.get("total_subtasks") or 0),
            "tool_calls": len(tool_events),
            "generated_outputs": len(data_outputs) + len(report_outputs),
            "map_actions": len(map_actions),
        },
        "generated_outputs": _safe_outputs(data_outputs + report_outputs),
        "map_actions": _safe_map_actions(map_actions),
        "failure": sanitize_diagnostics(failure) if failure else None,
        "last_user_visible_message": _last_user_visible_message(values),
        "updated_at": utc_now_iso(),
    }
    return sanitize_diagnostics(summary)


def record_recent_run_summary(summary: Mapping[str, Any]) -> None:
    if not summary:
        return
    run_id = summary.get("run_id")
    if run_id:
        for index, existing in enumerate(_RECENT_RUN_SUMMARIES):
            if existing.get("run_id") == run_id:
                _RECENT_RUN_SUMMARIES[index] = dict(summary)
                return
    _RECENT_RUN_SUMMARIES.append(dict(summary))


def recent_run_status_counts() -> dict[str, int]:
    counts = Counter(str(item.get("final_status") or "unknown") for item in _RECENT_RUN_SUMMARIES)
    return dict(sorted(counts.items()))


def recent_run_summaries(limit: int = 10) -> list[dict[str, Any]]:
    return list(_RECENT_RUN_SUMMARIES)[-limit:]


def _safe_id_part(value: str) -> str:
    cleaned = "".join(char.lower() if char.isalnum() else "-" for char in str(value))
    cleaned = "-".join(part for part in cleaned.split("-") if part)
    return (cleaned or "id")[:36]


def _sanitize_string(value: str) -> str:
    if _STACK_RE.search(value):
        return "[redacted-stack]"
    redacted = _SECRET_VALUE_RE.sub("[redacted-secret]", value)
    redacted = _WINDOWS_PATH_RE.sub("[redacted-path]", redacted)
    redacted = _PRIVATE_UNIX_PATH_RE.sub("[redacted-path]", redacted)
    return redacted


def _final_status(values: Mapping[str, Any], failure: Any | None) -> str:
    if failure:
        return "failed"
    if values.get("done"):
        return "success"
    if values.get("pending_prompt") or values.get("needs_user_state"):
        return "paused"
    return "running"


def _safe_outputs(outputs: Sequence[Any]) -> list[dict[str, Any]]:
    result = []
    for item in outputs[:20]:
        if not isinstance(item, Mapping):
            continue
        url = str(item.get("url") or item.get("source_url") or "")
        result.append(
            {
                "type": item.get("type"),
                "url": url if _is_public_url(url) else None,
            }
        )
    return result


def _safe_map_actions(actions: Sequence[Any]) -> list[dict[str, Any]]:
    result = []
    for action in actions[:20]:
        if not isinstance(action, Mapping):
            continue
        source = action.get("source") if isinstance(action.get("source"), Mapping) else {}
        source_url = str(source.get("url") or action.get("source_url") or "")
        result.append(
            {
                "type": action.get("type"),
                "layer_id": action.get("layerId") or action.get("layer_id") or action.get("routeId"),
                "source_url": source_url if _is_public_url(source_url) else None,
            }
        )
    return result


def _last_user_visible_message(values: Mapping[str, Any]) -> str | None:
    final_response = values.get("final_user_response")
    if isinstance(final_response, str) and final_response.strip():
        return _sanitize_string(final_response.strip())
    timeline = values.get("timeline")
    if isinstance(timeline, Sequence):
        for entry in reversed(timeline):
            if not isinstance(entry, Mapping):
                continue
            if entry.get("kind") == "assistant_text" and isinstance(entry.get("content"), str):
                return _sanitize_string(str(entry["content"]))
            if entry.get("kind") == "tool" and isinstance(entry.get("detail"), str):
                return _sanitize_string(str(entry["detail"]))
    executor_input = values.get("executor_input") if isinstance(values.get("executor_input"), Mapping) else {}
    message = executor_input.get("message")
    return _sanitize_string(str(message)) if message else None


def _is_public_url(value: str) -> bool:
    if not value:
        return False
    if value.startswith(("http://", "https://")):
        return True
    if not value.startswith("/"):
        return False
    return not PurePosixPath(value).is_absolute() or value.startswith("/data/")
