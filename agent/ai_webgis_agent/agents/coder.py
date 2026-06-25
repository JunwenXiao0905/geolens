"""CoderAgent: GIS 代码执行 Agent.

职责：
- GIS 代码生成：用 aider editblock 格式写 Python
- 执行代码：subprocess 沙箱
- 循环修复：报错则重新生成
"""

import asyncio
import json
import subprocess
import sys
from pathlib import Path

from langchain_core.messages import HumanMessage, AIMessage

from ai_webgis_agent.core import get_settings, set_correlation_ids
from ai_webgis_agent.core.observability import annotate_tool_events, correlation_meta
from ai_webgis_agent.graph.state import MainState
from ai_webgis_agent.modules.analysis import BufferAnalysisError, generate_buffer_analysis_async
from ai_webgis_agent.modules.target_recognition import is_target_recognition_task
from ai_webgis_agent.modules.target_recognition.service import TargetRecognitionError, run_target_recognition
from ai_webgis_agent.model.llm import create_llm
from ai_webgis_agent.modules.workflow.tools import create_load_dataset_action
from ai_webgis_agent.prompts.coder import CODER_SYSTEM_PROMPT
from ai_webgis_agent.repositories import DatasetMetadata
from ai_webgis_agent.runtime_guardrails import (
    GuardrailFailure,
    GuardrailFailureKind,
    ensure_command_allowed,
    ensure_guardrail_context,
    ensure_not_cancelled,
    ensure_path_allowed,
    guardrail_failure_update,
    increment_guardrail_counter,
    resolve_guarded_path,
    run_with_timeout,
    trusted_read_roots,
    trusted_write_roots,
)
from ai_webgis_agent.schemas import GeoJsonLayerStyle
from ai_webgis_agent.tools.code_tools import CODE_TOOLS


from ai_webgis_agent.lib.paths import backend_root

DEFAULT_GENERATED_WORKSPACE = backend_root() / "public" / "data" / "ai-webgis-agent" / "generated" / "coder-workspaces"


def parse_editblocks(content: str) -> list[tuple[str, str, str]]:
    """Parse aider editblock format from LLM response.

    Format:
    <<<<<<
    {filename}
    -------
    {old_code}
    =======
    {new_code}
    >>>>>>

    Args:
        content: LLM response content

    Returns:
        List of (filename, old_code, new_code) tuples
    """
    edits = []
    lines = content.split("\n")

    i = 0
    while i < len(lines):
        if lines[i].strip().startswith("<<<<<<"):
            # Start of editblock
            i += 1
            filename = lines[i].strip()
            i += 1

            # Skip the "-------" separator
            while i < len(lines) and not lines[i].strip().startswith("-------"):
                i += 1
            i += 1

            # Collect old code until "======="
            old_lines = []
            while i < len(lines) and not lines[i].strip().startswith("======="):
                old_lines.append(lines[i])
                i += 1
            old_code = "\n".join(old_lines)
            i += 1

            # Collect new code until ">>>>>>"
            new_lines = []
            while i < len(lines) and not lines[i].strip().startswith(">>>>>>"):
                new_lines.append(lines[i])
                i += 1
            new_code = "\n".join(new_lines)
            i += 1

            edits.append((filename, old_code, new_code))

        else:
            i += 1

    return edits


def apply_edit(working_dir: Path, filename: str, old_code: str, new_code: str) -> bool:
    """Apply editblock edit to a file.

    Args:
        working_dir: Working directory
        filename: Target filename
        old_code: Code to replace
        new_code: New code

    Returns:
        True if edit applied successfully
    """
    file_path = resolve_guarded_path(working_dir, filename)
    ensure_path_allowed(file_path, trusted_write_roots(working_dir=working_dir), operation="write")

    if not file_path.exists():
        # Create new file
        file_path.write_text(new_code)
        return True

    current_content = file_path.read_text()

    if old_code in current_content:
        # Replace existing code
        new_content = current_content.replace(old_code, new_code)
        file_path.write_text(new_content)
        return True
    else:
        # Append if old code not found
        file_path.write_text(current_content + "\n" + new_code)
        return True


def execute_python_script(working_dir: Path, script_path: str, timeout: int = 60) -> dict:
    """Execute Python script in subprocess.

    Args:
        working_dir: Working directory
        script_path: Script filename
        timeout: Timeout in seconds

    Returns:
        Dict with success, stdout, stderr
    """
    full_path = resolve_guarded_path(working_dir, script_path)
    ensure_path_allowed(full_path, trusted_read_roots(working_dir=working_dir), operation="read")
    ensure_command_allowed([sys.executable, str(full_path)])

    if not full_path.exists():
        return {"success": False, "error": f"Script not found: {script_path}"}

    try:
        result = subprocess.run(
            [sys.executable, str(full_path)],
            cwd=str(working_dir),
            capture_output=True,
            text=True,
            timeout=timeout,
        )

        return {
            "success": result.returncode == 0,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "return_code": result.returncode,
        }
    except subprocess.TimeoutExpired as exc:
        raise GuardrailFailure(
            kind=GuardrailFailureKind.TIMEOUT,
            code="coder_command_timeout",
            message=f"CoderAgent 命令执行超时，已停止当前步骤",
            detail={"operation": "coder_command", "timeout_seconds": timeout},
        ) from exc
    except Exception as e:
        return {"success": False, "error": str(e)}


def _buffer_distance_from_input(agent_input: dict) -> float:
    distance = (
        agent_input.get("distance_meters")
        or agent_input.get("buffer_distance_meters")
        or agent_input.get("radius")
        or 1000
    )
    try:
        return float(distance)
    except (TypeError, ValueError) as exc:
        raise BufferAnalysisError(f"缓冲距离无效：{distance}") from exc


async def _run_materialized_buffer_analysis(agent_input: dict, run_id: str | None, working_dir: Path) -> dict | None:
    if agent_input.get("task_type") != "buffer_analysis" or not agent_input.get("input_geojson"):
        return None

    input_geojson = resolve_guarded_path(working_dir, agent_input["input_geojson"])
    ensure_path_allowed(input_geojson, trusted_read_roots(working_dir=working_dir), operation="read")
    dataset_id = agent_input.get("dataset_id") or "materialized_poi"
    layer_id = agent_input.get("input_layer_id") or dataset_id.replace("_", "-")
    layer_name = agent_input.get("input_layer_name") or "POI 搜索结果"
    source_url = agent_input.get("input_source_url") or str(input_geojson)
    distance_meters = _buffer_distance_from_input(agent_input)

    dataset = DatasetMetadata(
        id=dataset_id,
        layer_id=layer_id,
        name=layer_name,
        description=f"{layer_name} 临时物化点数据。",
        geometry_type="point",
        source_url=source_url,
        file_path=input_geojson,
        style=GeoJsonLayerStyle(
            strokeColor="#2563EB",
            fillColor="#F59E0B",
            strokeWidth=2,
            fillOpacity=0.9,
        ),
    )
    result = await generate_buffer_analysis_async(
        dataset,
        distance_meters=distance_meters,
        run_id=run_id or "coder",
    )

    return {
        "output_files": [result.source_url],
        "output_layers": [
            {
                "url": result.source_url,
                "layer_id": result.layer_id,
                "layer_name": result.layer_name,
                "bounds": result.bounds.model_dump(),
                "source_metadata": {
                    "resultKind": "generated_analysis",
                    "datasetId": dataset_id,
                    "generated": True,
                },
                "style": {
                    "strokeColor": "#DC2626",
                    "fillColor": "#F97316",
                    "strokeWidth": 2,
                    "fillOpacity": 0.32,
                },
            }
        ],
        "input_dataset_id": dataset_id,
        "input_source_url": source_url,
        "success": True,
        "error": None,
    }


async def _run_target_recognition(agent_input: dict, run_id: str | None) -> dict | None:
    if not is_target_recognition_task(str(agent_input.get("task_type") or "")):
        return None
    return await asyncio.to_thread(run_target_recognition, agent_input, run_id)


async def _run_static_dataset_load(agent_input: dict) -> dict | None:
    if agent_input.get("task_type") != "data_export" or not agent_input.get("dataset_id"):
        return None
    action = str(agent_input.get("action") or "load_layer")
    if action not in {"load_layer", "load_dataset", "show_layer", "display_layer"}:
        return None

    try:
        load_action = create_load_dataset_action(str(agent_input["dataset_id"]))
    except Exception as exc:
        return {
            "output_files": [],
            "output_layers": [],
            "success": False,
            "error": str(exc),
            "controlled_failure": True,
        }

    source = load_action.source
    return {
        "output_files": [source.url],
        "output_layers": [
            {
                "url": source.url,
                "layer_id": load_action.layerId,
                "layer_name": load_action.layerName,
                "bounds": load_action.bounds.model_dump() if load_action.bounds else None,
                "fit_bounds": load_action.bounds is not None,
                "source_metadata": source.metadata,
                "style": load_action.style.model_dump(),
            }
        ],
        "input_dataset_id": str(agent_input["dataset_id"]),
        "input_source_url": source.url,
        "success": True,
        "error": None,
    }


async def coder_node(state: MainState) -> dict:
    """Coder node: Generate and execute GIS analysis code.

    Args:
        state: Current state with task_description, agent_input, working_dir

    Returns:
        State update with agent_output
    """
    manager_output = state.get("manager_output", {})
    task_id = manager_output.get("task_id")
    tool_call_id = manager_output.get("tool_call_id")
    meta = correlation_meta(
        thread_id=state.get("session_id"),
        run_id=state.get("run_id"),
        task_id=task_id,
        tool_call_id=tool_call_id,
    )
    set_correlation_ids(
        thread_id=state.get("session_id"),
        run_id=state.get("run_id"),
        task_id=task_id,
        tool_call_id=tool_call_id,
    )
    guardrails = ensure_guardrail_context(state.get("guardrails"))
    try:
        guardrails = increment_guardrail_counter(guardrails, "agent_steps", "max_agent_steps")
        guardrails = ensure_not_cancelled(guardrails)
    except GuardrailFailure as failure:
        return guardrail_failure_update(guardrails, failure)

    task_description = manager_output.get("task_description", "")
    agent_input = manager_output.get("agent_input", {})
    working_dir = state.get("working_dir")
    run_id = state.get("run_id")
    settings = get_settings()

    if not working_dir:
        working_dir = DEFAULT_GENERATED_WORKSPACE / str(run_id or "run")

    working_dir = Path(working_dir)
    output_dir = working_dir / "output"
    output_dir.mkdir(parents=True, exist_ok=True)

    try:
        deterministic_output = await run_with_timeout(
            _run_target_recognition(agent_input, run_id),
            settings.ai_webgis_coder_timeout_seconds,
            "CoderAgent",
        )
        if deterministic_output is None:
            deterministic_output = await run_with_timeout(
                _run_materialized_buffer_analysis(agent_input, run_id, working_dir),
                settings.ai_webgis_coder_timeout_seconds,
                "CoderAgent",
            )
        if deterministic_output is None:
            deterministic_output = await run_with_timeout(
                _run_static_dataset_load(agent_input),
                settings.ai_webgis_coder_timeout_seconds,
                "CoderAgent",
            )
    except TargetRecognitionError as exc:
        deterministic_output = {
            "output_files": [],
            "output_layers": [],
            "success": False,
            "error": str(exc),
            "controlled_failure": True,
        }
    except BufferAnalysisError as exc:
        deterministic_output = {
            "output_files": [],
            "success": False,
            "error": str(exc),
        }
    except GuardrailFailure as failure:
        return guardrail_failure_update(guardrails, failure)

    if deterministic_output is not None:
        return {
            "agent_output": {
                **deterministic_output,
                "meta": meta,
                "tool_events": annotate_tool_events(
                    deterministic_output.get("tool_events"),
                    thread_id=state.get("session_id"),
                    run_id=state.get("run_id"),
                    task_id=task_id,
                    tool_call_id=tool_call_id,
                ),
            },
            "last_agent": "CoderAgent",
            "guardrails": guardrails,
        }

    llm = create_llm("coder")

    # Build initial prompt. Use replace() not format(): the prompt contains
    # editblock examples with literal {filename}/{old_code}/{new_code} braces that
    # str.format() would treat as fields (KeyError: 'filename').
    system_prompt = CODER_SYSTEM_PROMPT.replace("{working_dir}", str(working_dir))

    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"任务: {task_description}\n参数: {json.dumps(agent_input, ensure_ascii=False)}"},
    ]

    max_iterations = 10
    output_files = []

    for iteration in range(max_iterations):
        # Call LLM (use async invoke to avoid blocking)
        try:
            guardrails = increment_guardrail_counter(guardrails, "llm_calls", "max_llm_calls")
            response = await run_with_timeout(
                llm.ainvoke(messages),
                settings.ai_webgis_llm_timeout_seconds,
                "CoderAgent LLM",
            )
        except GuardrailFailure as failure:
            return guardrail_failure_update(guardrails, failure)
        response_content = response.content

        # Parse editblocks
        edits = parse_editblocks(response_content)

        if not edits:
            # No more edits, done
            break

        # Apply edits
        for filename, old_code, new_code in edits:
            try:
                apply_edit(working_dir, filename, old_code, new_code)
            except GuardrailFailure as failure:
                return guardrail_failure_update(guardrails, failure)

        # Execute main.py if exists
        main_script = working_dir / "main.py"
        if main_script.exists():
            try:
                result = execute_python_script(
                    working_dir,
                    "main.py",
                    timeout=int(settings.ai_webgis_coder_timeout_seconds),
                )
            except GuardrailFailure as failure:
                return guardrail_failure_update(guardrails, failure)

            if not result["success"]:
                # Add error feedback
                error_msg = result.get("stderr") or result.get("error") or "Unknown error"
                messages.append({
                    "role": "user",
                    "content": f"执行失败:\n{error_msg}\n请修复代码并重新执行。"
                })
                continue
            else:
                # Success, collect output files
                output_files = [str(f.relative_to(working_dir)) for f in output_dir.iterdir() if f.is_file()]
                break

        messages.append({"role": "assistant", "content": response_content})

    # Return result
    return {
        "agent_output": {
            "output_files": output_files,
            "success": len(output_files) > 0,
            "error": None if output_files else "No output files generated",
            "meta": meta,
        },
        "last_agent": "CoderAgent",
        "guardrails": guardrails,
    }


async def run_coder_agent(task_description: str, agent_input: dict, working_dir: str) -> dict:
    """Run CoderAgent for a specific task.

    Args:
        task_description: Task description
        agent_input: Task parameters
        working_dir: Working directory path

    Returns:
        Dict with output_files, success
    """
    state = {
        "manager_output": {
            "task_description": task_description,
            "agent_input": agent_input,
        },
        "working_dir": working_dir,
    }

    return await coder_node(state)
