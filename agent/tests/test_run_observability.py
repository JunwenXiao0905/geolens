import asyncio
import logging
from types import SimpleNamespace

from fastapi.testclient import TestClient

from ai_webgis_agent.agents import coder as coder_module
from ai_webgis_agent.agents import executor as executor_module
from ai_webgis_agent.agents.executor import executor_node
from ai_webgis_agent.agents.manager import manager_node
from ai_webgis_agent.modules.langgraph_api.router import stream_generator
from ai_webgis_agent.modules.langgraph_api.schemas import ResumeCommand, RunRequest
from ai_webgis_agent.runtime_guardrails import (
    GuardrailFailure,
    GuardrailFailureKind,
    guardrail_failure_update,
)
from ai_webgis_agent.core.observability import (
    build_run_summary,
    record_recent_run_summary,
    sanitize_diagnostics,
)
from ai_webgis_agent.core.logging import ColorFormatter
from ai_webgis_agent.main import app


client = TestClient(app)


def _plan() -> dict:
    return {
        "intent": "加载并分析数据",
        "resources": {"available": ["haidian_school_poi"], "missing": []},
        "subtasks": [
            {
                "agent": "CoderAgent",
                "description": "生成缓冲区",
                "input": {"task_type": "buffer_analysis", "dataset_id": "haidian_school_poi"},
            }
        ],
    }


def test_manager_dispatch_adds_correlation_to_task_and_tool_event():
    update = manager_node(
        {
            "session_id": "thread-1",
            "run_id": "run-test-1",
            "plan": _plan(),
            "completed_tasks": [],
            "all_results": {},
            "review_result": "CONTINUE",
            "revision_count": 0,
        }
    )

    manager_output = update["manager_output"]
    tool_event = update["tool_events"][0]
    timeline_entry = update["timeline"][0]

    assert manager_output["task_id"].startswith("task-run-test-1-1")
    assert manager_output["tool_call_id"].startswith("tool-task-run-test-1-1-coderagent")
    assert update["active_task"]["task_id"] == manager_output["task_id"]
    assert tool_event["meta"]["thread_id"] == "thread-1"
    assert tool_event["meta"]["run_id"] == "run-test-1"
    assert tool_event["meta"]["task_id"] == manager_output["task_id"]
    assert timeline_entry["meta"] == tool_event["meta"]


def test_coder_worker_output_preserves_dispatch_correlation(monkeypatch, tmp_path):
    async def fake_buffer_analysis(_agent_input, _run_id, _working_dir):
        return {
            "output_files": ["/data/ai-webgis-agent/generated/result.geojson"],
            "success": True,
            "tool_events": [{"tool_type": "buffer_analysis", "status": "success", "detail": "done"}],
        }

    monkeypatch.setattr(coder_module, "_run_materialized_buffer_analysis", fake_buffer_analysis)

    update = asyncio.run(
        coder_module.coder_node(
            {
                "session_id": "thread-1",
                "run_id": "run-test-1",
                "working_dir": str(tmp_path),
                "manager_output": {
                    "task_id": "task-run-test-1-1",
                    "tool_call_id": "tool-task-run-test-1-1-coderagent",
                    "task_description": "生成缓冲区",
                    "agent_input": {"task_type": "buffer_analysis", "input_geojson": "input.geojson"},
                },
            }
        )
    )

    output = update["agent_output"]
    assert output["meta"]["run_id"] == "run-test-1"
    assert output["meta"]["task_id"] == "task-run-test-1-1"
    assert output["tool_events"][0]["meta"]["tool_call_id"] == "tool-task-run-test-1-1-coderagent"


def test_executor_map_action_timeline_is_correlated_without_polluting_action(monkeypatch):
    monkeypatch.setattr(executor_module, "interrupt", lambda _payload: {"layers": []})

    update = asyncio.run(
        executor_node(
            {
                "session_id": "thread-1",
                "run_id": "run-test-1",
                "manager_output": {
                    "task_id": "task-run-test-1-1",
                    "tool_call_id": "tool-task-run-test-1-1-coderagent",
                },
                "executor_input": {
                    "message": "ok",
                    "actions": [
                        {
                            "type": "mark_location",
                            "_meta": {
                                "task_id": "task-run-test-1-1",
                                "tool_call_id": "tool-task-run-test-1-1-coderagent",
                            },
                            "name": "A",
                            "location": "104,30",
                        }
                    ],
                },
            },
            store=None,
        )
    )

    assert "_meta" not in update["map_actions"][0]
    assert update["timeline"][0]["meta"]["run_id"] == "run-test-1"
    assert update["timeline"][0]["meta"]["task_id"] == "task-run-test-1-1"
    assert update["timeline"][0]["meta"]["tool_call_id"] == "tool-task-run-test-1-1-coderagent"


def test_public_safe_diagnostics_redact_paths_secrets_and_stacks():
    payload = {
        "deepseek_api_key": "sk-1234567890abcdef",
        "message": "failed at D:\\private\\workspace\\file.py and /tmp/private/file.py",
        "trace": 'Traceback (most recent call last):\n  File "D:\\private\\x.py", line 1',
    }

    safe = sanitize_diagnostics(payload)
    safe_text = str(safe)

    assert safe["deepseek_api_key"] == "[redacted-secret]"
    assert "sk-1234567890abcdef" not in safe_text
    assert "D:\\private" not in safe_text
    assert "/tmp/private" not in safe_text
    assert safe["trace"] == "[redacted-stack]"


def test_logging_formatter_keeps_parameterized_urls_format_safe():
    formatter = ColorFormatter("%(message)s", use_color=False)
    record = logging.LogRecord(
        "uvicorn",
        logging.INFO,
        __file__,
        1,
        "Uvicorn running on %s://%s:%d",
        ("http", "127.0.0.1", 2025),
        None,
    )

    assert formatter.format(record) == "Uvicorn running on http://127.0.0.1:2025"


def test_logging_formatter_redacts_parameterized_paths():
    formatter = ColorFormatter("%(message)s", use_color=False)
    record = logging.LogRecord(
        "ai_webgis_agent",
        logging.INFO,
        __file__,
        1,
        "failed at %s",
        ("D:\\private\\secret.geojson",),
        None,
    )

    formatted = formatter.format(record)

    assert "[redacted-path]" in formatted
    assert "D:\\private" not in formatted


def test_guardrail_failure_update_redacts_state_and_events():
    failure = GuardrailFailure(
        kind=GuardrailFailureKind.SAFETY,
        code="read_path_denied",
        message="denied D:\\private\\secret.geojson",
        detail={
            "path": "D:\\private\\secret.geojson",
            "api_key": "sk-1234567890abcdef",
        },
    )

    update = guardrail_failure_update({}, failure)
    update_text = str(update)

    assert update["guardrails"]["last_failure"]["path"] == "[redacted-path]"
    assert update["tool_events"][0]["guardrail"]["api_key"] == "[redacted-secret]"
    assert "D:\\private" not in update_text
    assert "sk-1234567890abcdef" not in update_text


def test_run_summary_counts_successful_outputs_and_map_actions():
    summary = build_run_summary(
        {
            "session_id": "thread-1",
            "run_id": "run-success",
            "done": True,
            "current_user_turn": {"intent": "executable_task"},
            "working_plan": {"total_subtasks": 1},
            "manager_completed_tasks": [{"status": "completed"}],
            "tool_events": [{"tool_type": "coder", "status": "success"}],
            "executor_input": {
                "data_outputs": [{"type": "geojson", "url": "/data/ai-webgis-agent/generated/result.geojson"}],
                "report_outputs": [],
            },
            "map_actions": [{"type": "load_geojson_layer", "source": {"url": "/data/ai-webgis-agent/generated/result.geojson"}}],
            "final_user_response": "已完成。",
        },
        thread_id="thread-1",
    )

    assert summary["final_status"] == "success"
    assert summary["counts"]["executed_tasks"] == 1
    assert summary["counts"]["generated_outputs"] == 1
    assert summary["counts"]["map_actions"] == 1
    assert summary["generated_outputs"][0]["url"].startswith("/data/")


def test_run_summary_reports_failed_guardrail_with_last_safe_message():
    summary = build_run_summary(
        {
            "session_id": "thread-1",
            "run_id": "run-failed",
            "done": True,
            "guardrails": {
                "last_failure": {
                    "kind": "safety",
                    "code": "read_path_denied",
                    "message": "denied D:\\private\\secret.geojson",
                }
            },
            "timeline": [{"kind": "assistant_text", "content": "已停止当前任务。"}],
        },
        thread_id="thread-1",
    )

    assert summary["final_status"] == "failed"
    assert summary["failure"]["kind"] == "safety"
    assert "D:\\private" not in str(summary)
    assert summary["last_user_visible_message"] == "已停止当前任务。"


def test_system_health_and_debug_include_safe_diagnostics():
    record_recent_run_summary(
        {
            "run_id": "run-debug",
            "final_status": "failed",
            "message": "failed at D:\\private\\file.py with sk-1234567890abcdef",
        }
    )

    health = client.get("/system/health")
    debug = client.get("/system/debug")

    assert health.status_code == 200
    assert debug.status_code == 200
    health_payload = health.json()
    debug_text = debug.text
    assert "providers" in health_payload
    assert "generated_output" in health_payload
    assert isinstance(health_payload["recent_run_status_counts"], dict)
    assert "D:\\private" not in debug_text
    assert "sk-1234567890abcdef" not in debug_text


def test_stream_error_event_redacts_exception_details(monkeypatch):
    class FakeGraph:
        async def astream(self, _run_input, _config, stream_mode):
            raise RuntimeError("failed at D:\\private\\file.py with sk-1234567890abcdef")
            yield

        async def aget_state(self, _config):
            return SimpleNamespace(values={}, next=[], interrupts=[])

    async def fake_ready():
        return None

    monkeypatch.setattr("ai_webgis_agent.graph.build.get_graph", lambda: FakeGraph())
    monkeypatch.setattr("ai_webgis_agent.dependencies.ensure_checkpointer_ready", fake_ready)

    request = RunRequest(input={"message": "run"})

    async def collect_events():
        return [event async for event in stream_generator("thread-stream-redaction", request)]

    events = asyncio.run(collect_events())
    error_event = next(event for event in events if event.startswith("event: error"))

    assert "D:\\private" not in error_event
    assert "sk-1234567890abcdef" not in error_event
    assert "[redacted-path]" in error_event
    assert "[redacted-secret]" in error_event


def test_stream_keeps_interrupt_checkpoint_resumable_when_recording_summary(monkeypatch):
    from typing import TypedDict

    from langgraph.checkpoint.memory import MemorySaver
    from langgraph.graph import END, START, StateGraph
    from langgraph.types import interrupt

    class State(TypedDict, total=False):
        needs_user_state: dict | None
        frontend_state: dict | None
        route: str | None
        run_id: str | None
        session_id: str | None
        run_summary: dict | None

    def interaction_node(state: State) -> dict:
        if state.get("needs_user_state"):
            frontend_state = interrupt({
                "kind": "request_state",
                "stage": "target_recognition_frontend_state",
            })
            return {
                "frontend_state": frontend_state,
                "needs_user_state": None,
                "route": "END",
            }
        return {"route": "END"}

    def interaction_router(state: State) -> str:
        return state.get("route") or "END"

    workflow = StateGraph(State)
    workflow.add_node("InteractionAgent", interaction_node)
    workflow.add_edge(START, "InteractionAgent")
    workflow.add_conditional_edges("InteractionAgent", interaction_router, {"END": END})
    graph = workflow.compile(checkpointer=MemorySaver())

    async def fake_ready():
        return None

    monkeypatch.setattr("ai_webgis_agent.graph.build.get_graph", lambda: graph)
    monkeypatch.setattr("ai_webgis_agent.dependencies.ensure_checkpointer_ready", fake_ready)

    thread_id = "thread-request-state-resume"
    first_request = RunRequest(
        input={"needs_user_state": {"stage": "frontend_state_request"}}
    )

    async def run_once():
        return [event async for event in stream_generator(thread_id, first_request)]

    first_events = asyncio.run(run_once())
    assert any(event.startswith("event: interrupt") for event in first_events)

    config = {"configurable": {"thread_id": thread_id}, "recursion_limit": 50}
    paused_snapshot = asyncio.run(graph.aget_state(config))
    assert paused_snapshot.interrupts
    assert "run_summary" not in (paused_snapshot.values or {})

    map_state = {
        "layers": [],
        "camera": {},
        "viewport": {"west": 0, "south": 0, "east": 1, "north": 1},
    }
    resume_request = RunRequest(input={}, command=ResumeCommand(resume=map_state))

    async def resume_once():
        return [event async for event in stream_generator(thread_id, resume_request)]

    asyncio.run(resume_once())

    final_snapshot = asyncio.run(graph.aget_state(config))
    assert not final_snapshot.interrupts
    assert final_snapshot.values["frontend_state"] == map_state
    assert final_snapshot.values["needs_user_state"] is None
