"""Runtime guardrails for AI WebGIS graph boundaries."""

from __future__ import annotations

import asyncio
import os
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any, Awaitable, Iterable

from ai_webgis_agent.core import (
    RuntimeSettings,
    get_run_id,
    get_settings,
    get_task_id,
    get_thread_id,
    get_tool_call_id,
)
from ai_webgis_agent.core.observability import correlation_meta, sanitize_diagnostics
from ai_webgis_agent.utils.message_filter import build_tool_event, timeline_tool_from_event, ToolStatus


class GuardrailFailureKind(str, Enum):
    BUDGET = "budget"
    TIMEOUT = "timeout"
    CANCELLATION = "cancellation"
    SAFETY = "safety"
    CIRCUIT_BREAKER = "circuit_breaker"


class GuardrailFailure(RuntimeError):
    """Structured failure raised before crossing a guarded runtime boundary."""

    def __init__(
        self,
        *,
        kind: GuardrailFailureKind,
        message: str,
        code: str,
        detail: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.message = message
        self.code = code
        self.detail = detail or {}

    def to_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind.value,
            "code": self.code,
            "message": self.message,
            **self.detail,
        }


def _now() -> str:
    return datetime.now().isoformat()


def default_guardrail_context(settings: RuntimeSettings | None = None) -> dict[str, Any]:
    settings = settings or get_settings()
    return {
        "started_at": _now(),
        "cancelled": False,
        "cancellation_reason": None,
        "last_failure": None,
        "counters": {
            "agent_steps": 0,
            "llm_calls": 0,
            "tool_calls": 0,
            "map_actions": 0,
            "reviewer_failures": 0,
            "needs_user_loops": 0,
        },
        "limits": {
            "max_agent_steps": settings.ai_webgis_max_agent_steps,
            "max_llm_calls": settings.ai_webgis_max_llm_calls,
            "max_tool_calls": settings.ai_webgis_max_tool_calls,
            "max_map_actions": settings.ai_webgis_max_map_actions,
            "max_reviewer_failures": settings.ai_webgis_max_reviewer_failures,
            "max_needs_user_loops": settings.ai_webgis_max_needs_user_loops,
            "llm_timeout_seconds": settings.ai_webgis_llm_timeout_seconds,
            "tool_timeout_seconds": settings.ai_webgis_tool_timeout_seconds,
            "coder_timeout_seconds": settings.ai_webgis_coder_timeout_seconds,
            "executor_timeout_seconds": settings.ai_webgis_executor_timeout_seconds,
        },
    }


def ensure_guardrail_context(
    context: dict[str, Any] | None,
    settings: RuntimeSettings | None = None,
) -> dict[str, Any]:
    if not context:
        return default_guardrail_context(settings)
    next_context = {
        **context,
        "counters": dict(context.get("counters") or {}),
        "limits": dict(context.get("limits") or default_guardrail_context(settings)["limits"]),
    }
    defaults = default_guardrail_context(settings)
    for key, value in defaults["counters"].items():
        next_context["counters"].setdefault(key, value)
    for key, value in defaults["limits"].items():
        next_context["limits"].setdefault(key, value)
    return next_context


def _budget_failure(counter_name: str, limit_name: str, limit: int, next_value: int) -> GuardrailFailure:
    return GuardrailFailure(
        kind=GuardrailFailureKind.BUDGET,
        code=f"{counter_name}_budget_exhausted",
        message=f"执行预算已耗尽：{counter_name} 超过上限 {limit}",
        detail={
            "counter": counter_name,
            "limit_name": limit_name,
            "limit": limit,
            "current": next_value,
        },
    )


def ensure_budget(
    context: dict[str, Any] | None,
    counter_name: str,
    limit_name: str,
    *,
    amount: int = 1,
    settings: RuntimeSettings | None = None,
) -> dict[str, Any]:
    next_context = ensure_guardrail_context(context, settings)
    counters = next_context["counters"]
    limits = next_context["limits"]
    limit = int(limits.get(limit_name) or 0)
    next_value = int(counters.get(counter_name) or 0) + amount
    if limit > 0 and next_value > limit:
        raise _budget_failure(counter_name, limit_name, limit, next_value)
    return next_context


def increment_guardrail_counter(
    context: dict[str, Any] | None,
    counter_name: str,
    limit_name: str,
    *,
    amount: int = 1,
    settings: RuntimeSettings | None = None,
) -> dict[str, Any]:
    next_context = ensure_budget(
        context,
        counter_name,
        limit_name,
        amount=amount,
        settings=settings,
    )
    next_context["counters"][counter_name] = int(next_context["counters"].get(counter_name) or 0) + amount
    return next_context


def request_cancellation(context: dict[str, Any] | None, reason: str | None = None) -> dict[str, Any]:
    next_context = ensure_guardrail_context(context)
    next_context["cancelled"] = True
    next_context["cancellation_reason"] = reason or "用户请求取消"
    return next_context


def ensure_not_cancelled(context: dict[str, Any] | None) -> dict[str, Any]:
    next_context = ensure_guardrail_context(context)
    if next_context.get("cancelled"):
        raise GuardrailFailure(
            kind=GuardrailFailureKind.CANCELLATION,
            code="run_cancelled",
            message=str(next_context.get("cancellation_reason") or "当前任务已取消"),
        )
    return next_context


def record_guardrail_failure(
    context: dict[str, Any] | None,
    failure: GuardrailFailure,
) -> dict[str, Any]:
    next_context = ensure_guardrail_context(context)
    next_context["last_failure"] = sanitize_diagnostics(failure.to_dict())
    if failure.kind == GuardrailFailureKind.CANCELLATION:
        next_context["cancelled"] = True
    return next_context


def guardrail_tool_event(failure: GuardrailFailure) -> dict[str, Any]:
    safe_failure = sanitize_diagnostics(failure.to_dict())
    safe_message = str(sanitize_diagnostics(failure.message))
    return {
        **build_tool_event(
            tool_type="guardrail",
            status=ToolStatus.ERROR,
            detail=safe_message,
            meta=correlation_meta(
                thread_id=_context_value(get_thread_id()),
                run_id=_context_value(get_run_id()),
                task_id=_context_value(get_task_id()),
                tool_call_id=_context_value(get_tool_call_id()),
            ),
        ),
        "guardrail": safe_failure,
    }


def guardrail_timeline_event(
    failure: GuardrailFailure,
    entry_id: str | None = None,
) -> dict[str, Any]:
    event = guardrail_tool_event(failure)
    timeline_entry = timeline_tool_from_event(event, entry_id=entry_id)
    timeline_entry["guardrail"] = event["guardrail"]
    return timeline_entry


def guardrail_failure_update(
    context: dict[str, Any] | None,
    failure: GuardrailFailure,
    *,
    final: bool = True,
) -> dict[str, Any]:
    next_context = record_guardrail_failure(context, failure)
    event = guardrail_tool_event(failure)
    safe_message = event["detail"]
    update: dict[str, Any] = {
        "guardrails": next_context,
        "tool_events": [event],
        "timeline": [guardrail_timeline_event(failure)],
    }
    if final:
        update.update(
            {
                "manager_output": None,
                "executor_input": {
                    "data_outputs": [],
                    "report_outputs": [],
                    "message": safe_message,
                    "actions": [],
                },
                "map_actions": [],
                "done": True,
                "needs_final_response": True,
                "agent_output": None,
            }
        )
    return update


async def run_with_timeout(awaitable: Awaitable[Any], timeout_seconds: float, label: str) -> Any:
    try:
        return await asyncio.wait_for(awaitable, timeout=timeout_seconds)
    except asyncio.TimeoutError as exc:
        raise GuardrailFailure(
            kind=GuardrailFailureKind.TIMEOUT,
            code=f"{label}_timeout",
            message=f"{label} 执行超时，已停止当前步骤",
            detail={"operation": label, "timeout_seconds": timeout_seconds},
        ) from exc


def trusted_read_roots(
    *,
    working_dir: str | Path | None = None,
    repo_root: str | Path | None = None,
) -> list[Path]:
    root = Path(repo_root) if repo_root else _default_repo_root()
    public_data_root = root / "public" / "data" / "ai-webgis-agent"
    roots = [
        public_data_root,
        public_data_root / "generated",
        public_data_root / "uploads",
        root / "agents" / "data" / "uploads",
    ]
    if working_dir:
        roots.append(Path(working_dir))
        roots.append(Path(working_dir) / "output")
    return _resolve_existing_parents(roots)


def trusted_write_roots(
    *,
    working_dir: str | Path | None = None,
    repo_root: str | Path | None = None,
) -> list[Path]:
    root = Path(repo_root) if repo_root else _default_repo_root()
    public_data_root = root / "public" / "data" / "ai-webgis-agent"
    roots = [public_data_root / "generated"]
    if working_dir:
        roots.append(Path(working_dir))
        roots.append(Path(working_dir) / "output")
    return _resolve_existing_parents(roots)


def resolve_guarded_path(base_dir: str | Path | None, path: str | Path) -> Path:
    candidate = Path(path)
    if not candidate.is_absolute() and base_dir:
        candidate = Path(base_dir) / candidate
    return candidate.resolve()


def ensure_path_allowed(
    path: str | Path,
    roots: Iterable[str | Path],
    *,
    operation: str,
) -> Path:
    resolved = Path(path).resolve()
    resolved_roots = [Path(root).resolve() for root in roots]
    if not any(_is_relative_to(resolved, root) for root in resolved_roots):
        raise GuardrailFailure(
            kind=GuardrailFailureKind.SAFETY,
            code=f"{operation}_path_denied",
            message=f"{operation} 被安全策略拒绝：路径不在允许目录内",
            detail={
                "operation": operation,
                "path": str(resolved),
                "allowed_roots": [str(root) for root in resolved_roots],
            },
        )
    return resolved


def ensure_command_allowed(command: list[str] | tuple[str, ...], allowed: Iterable[str] | None = None) -> None:
    if not command:
        raise GuardrailFailure(
            kind=GuardrailFailureKind.SAFETY,
            code="command_denied",
            message="命令被安全策略拒绝：命令为空",
            detail={"operation": "command"},
        )
    executable = Path(str(command[0])).name.lower()
    allowed_commands = {item.lower() for item in (allowed or ("python", "python.exe", "python3"))}
    if executable not in allowed_commands:
        raise GuardrailFailure(
            kind=GuardrailFailureKind.SAFETY,
            code="command_denied",
            message=f"命令被安全策略拒绝：{executable} 不在允许列表内",
            detail={"operation": "command", "command": executable, "allowed": sorted(allowed_commands)},
        )


def _default_repo_root() -> Path:
    from ai_webgis_agent.lib.paths import backend_root
    return backend_root()


def _resolve_existing_parents(roots: Iterable[Path]) -> list[Path]:
    resolved = []
    for root in roots:
        try:
            resolved.append(root.resolve())
        except OSError:
            resolved.append(root)
    return resolved


def _is_relative_to(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
        return True
    except ValueError:
        return False


def _context_value(value: str | None) -> str | None:
    return value if value and value != "-" else None
