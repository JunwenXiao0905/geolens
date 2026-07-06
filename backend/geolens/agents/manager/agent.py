"""Manager Agent: 任务调度器.

职责：
- 任务拆解：按 Planner 的 plan 分发子任务
- 路由决策：用 response_format 输出 RouteSchema
- 收敛结果：收集各 Agent 的输出
- 判断完成：构建 executor_input 传递给 Executor
"""

import json
import logging
import hashlib
from datetime import datetime
from typing import Literal

from langchain_core.messages import HumanMessage
from pydantic import BaseModel, Field

from geolens.core import set_correlation_ids
from geolens.core.observability import (
    annotate_tool_events,
    correlation_meta,
    task_id_for_index,
    tool_call_id_for_task,
)
from geolens.agents.graph.state import MainState, RouteSchema
from .materialization import materialize_poi_search_result
from geolens.capabilities.target_recognition import (
    TargetRecognitionStateError,
    is_target_recognition_task,
    resolve_frontend_target_context,
)
from geolens.model.llm import create_llm
from .prompt import MANAGER_SYSTEM_PROMPT
from geolens.prompts.capabilities import TARGET_TASK_TYPES
from .planner import PLANNER_SYSTEM_PROMPT
from geolens.lib.guardrails import (
    GuardrailFailure,
    GuardrailFailureKind,
    ensure_guardrail_context,
    ensure_not_cancelled,
    guardrail_failure_update,
    increment_guardrail_counter,
    request_cancellation,
)
from geolens.tools.data_tools import get_all_datasets
from geolens.utils.llm_json import parse_llm_json
from geolens.utils.message_filter import (
    build_tool_event,
    ToolStatus,
    timeline_tool_from_event,
)

logger = logging.getLogger("geolens.manager")

# 每个子任务最多返工次数。超过后放弃该子任务、继续往下，
# 避免 ReviewerCoder→Manager→Agent 无限循环（任务 #8）。
MAX_REVISIONS = 2


def _empty_executor_input(message: str) -> dict:
    return {
        "data_outputs": [],
        "report_outputs": [],
        "message": message,
        "actions": [],
    }


def _message_content(message) -> str:
    if isinstance(message, dict):
        return str(message.get("content") or "")
    return str(getattr(message, "content", "") or "")


def _latest_user_text(messages: list) -> str:
    for message in reversed(messages):
        if isinstance(message, dict):
            is_user = message.get("type") == "human" or message.get("role") == "user"
        else:
            is_user = getattr(message, "type", None) == "human"
        if is_user:
            text = _message_content(message).strip()
            if text and text != "__welcome__":
                return text
    return ""


def _parse_plan(content: str) -> dict | None:
    """Parse Manager plan JSON. Thin wrapper over the shared :func:`parse_llm_json`."""
    return parse_llm_json(content)


def _executable_task_text(state: MainState) -> str:
    spec = state.get("detailed_spec")
    if spec and spec.get("summary"):
        return str(spec["summary"]).strip()
    task = state.get("executable_task") or {}
    text = str(task.get("text") or "").strip()
    return text or str(state.get("current_user_message") or "").strip() or _latest_user_text(state.get("messages", []))


def _target_task_type_from_text(text: str) -> str | None:
    compact = _strip_negated_target_markers(text.lower().replace(" ", ""))
    water_markers = ("水体", "水面", "河流", "湖泊", "water")
    description_markers = ("描述", "当前视角有什么", "当前画面有什么", "describe", "qa", "检查", "确认", "是否")
    geometry_output_markers = ("图层", "矢量", "geojson", "多边形", "框", "路径", "layer", "polygon", "box", "path")
    recognition_markers = (
        "标注",
        "识别",
        "提取",
        "分割",
        "圈出",
        "detect",
        "extract",
        "segment",
        "annotate",
    )
    if any(marker in compact for marker in recognition_markers):
        if any(marker in compact for marker in ("建筑", "房屋", "building", "buildings")):
            return "target_extract_buildings"
        if any(marker in compact for marker in water_markers):
            return "target_segment_water"
    if "moondream" in compact and any(marker in compact for marker in (*water_markers, *description_markers, *geometry_output_markers)):
        return "target_describe_view"
    if any(marker in compact for marker in description_markers):
        return "target_describe_view"
    return None


def _strip_negated_target_markers(compact: str) -> str:
    for marker in ("moondream", "描述", "qa", "检查", "确认"):
        for prefix in ("不要使用", "不要用", "不使用", "不用", "不要", "别使用", "别用", "禁止", "不需要", "无需"):
            compact = compact.replace(f"{prefix}{marker}", "")
    return compact


def _target_model_and_output_from_text(task_type: str, text: str) -> tuple[str | None, str]:
    compact = _strip_negated_target_markers(text.lower().replace(" ", ""))
    geometry_output_markers = (
        "图层",
        "矢量",
        "geojson",
        "多边形",
        "框",
        "路径",
        "标注",
        "圈出",
        "分割",
        "提取",
        "layer",
        "polygon",
        "box",
        "path",
        "annotate",
        "detect",
        "segment",
        "extract",
    )
    description_markers = ("描述", "当前视角有什么", "当前画面有什么", "describe", "qa", "检查", "确认", "是否")
    model = None
    if "sam" in compact or task_type == "target_segment_water":
        model = "sam"
    elif "moondream" in compact or task_type == "target_describe_view":
        model = "moondream"
    requested_output = "summary" if task_type == "target_describe_view" else "layer"
    if any(marker in compact for marker in geometry_output_markers):
        requested_output = "layer"
    elif any(marker in compact for marker in description_markers):
        requested_output = "summary"
    return model, requested_output


def _build_target_plan(task_type: str, task_text: str, model: str | None, requested_output: str) -> dict:
    agent_input = {
        "task_type": task_type,
        "intent": task_text,
        "requested_output": requested_output,
    }
    if model:
        agent_input["model"] = model
    descriptions = {
        "target_extract_buildings": "识别当前视角内的建筑物",
        "target_segment_water": "识别当前视角内的水体",
        "target_describe_view": "描述当前视角内的影像内容",
    }
    return {
        "intent": task_text,
        "resources": {"available": ["trusted imagery coverage"], "missing": []},
        "subtasks": [
            {
                "agent": "CoderAgent",
                "description": descriptions[task_type],
                "input": agent_input,
            }
        ],
        "total_subtasks": 1,
    }


def _target_plan_from_task(state: MainState) -> dict | None:
    task_text = _executable_task_text(state)
    task = state.get("executable_task") or {}
    followups = " ".join(str(item) for item in task.get("followups") or [] if item)
    routing_text = f"{task_text} {followups}".strip()
    task_type = _target_task_type_from_text(routing_text)
    if not task_type:
        return None
    model, requested_output = _target_model_and_output_from_text(task_type, routing_text)
    return _build_target_plan(task_type, task_text, model, requested_output)


def _target_plan_from_spec(state: MainState, spec: dict) -> dict | None:
    """从 InteractionAgent 理解产出的 detailed_spec.task_type 直接产 target plan。

    确定性路由(不调 LLM):spec.task_type 已是 target_*,model/requested_output 仍从文本推断。
    """
    task_type = spec.get("task_type")
    if task_type not in TARGET_TASK_TYPES:
        return None
    task_text = str(spec.get("summary") or "").strip() or _executable_task_text(state)
    followups = " ".join(str(item) for item in (spec.get("followups") or []) if item)
    routing_text = f"{task_text} {followups}".strip()
    model, requested_output = _target_model_and_output_from_text(task_type, routing_text)
    return _build_target_plan(task_type, task_text, model, requested_output)


def _build_manager_plan_context(state: MainState, task_text: str) -> str:
    task = state.get("executable_task") or {}
    followups = task.get("followups") or []
    followup_text = "\n".join(str(item) for item in followups if item) or "无"
    result_context = state.get("result_context") or {}
    datasets = get_all_datasets.invoke({})
    spec = state.get("detailed_spec")
    spec_section = (
        "\n## 已理解的需求（InteractionAgent 需求理解产出，以此为准规划）\n\n"
        f"{json.dumps(spec, ensure_ascii=False, indent=2)}\n"
        if spec
        else ""
    )
    return f"""
## 可用数据集

{json.dumps(datasets, ensure_ascii=False, indent=2)}
{spec_section}
## 当前用户请求

{task_text}

## 当前交互补充

{followup_text}

## 已完成上下文（结果/地图图层；不要当作新的用户请求）

{json.dumps(result_context, ensure_ascii=False, indent=2) if result_context else "无"}
"""


def _generate_initial_plan(state: MainState, guardrails: dict) -> tuple[dict | None, dict | None, dict]:
    spec = state.get("detailed_spec")

    # 1. InteractionAgent 理解出的 detailed_spec 优先：target_* 确定性路由(不调 LLM)
    if spec:
        target_plan = _target_plan_from_spec(state, spec)
        if target_plan:
            return target_plan, None, guardrails
        # spec 判定为 unsupported 时 Interaction 本应已 END，到这里是防御性拦截
        if spec.get("task_type") == "unsupported":
            return None, None, guardrails

    task_text = _executable_task_text(state)
    if not task_text:
        # Interaction 应已填 detailed_spec；缺失则交回 Interaction 兜底(不再弹开放问卡)
        return None, None, guardrails

    # 2. 无 spec 时退回文本确定性 target 路由(legacy / 防御 fallback)
    if not spec:
        target_plan = _target_plan_from_task(state)
        if target_plan:
            return target_plan, None, guardrails

    # 3. LLM 规划(prompt 带 detailed_spec 作为“已理解需求”)
    guardrails = increment_guardrail_counter(guardrails, "llm_calls", "max_llm_calls")
    llm = create_llm("planner")
    response = llm.invoke([HumanMessage(content=PLANNER_SYSTEM_PROMPT + "\n\n" + _build_manager_plan_context(state, task_text))])
    plan = _parse_plan(response.content)
    if not plan:
        # 撤 intent_clarification：parse 失败不再弹开放问卡，返回空交回 Interaction 轻量回复
        return None, None, guardrails

    missing = (plan.get("resources") or {}).get("missing") or []
    if missing:
        return plan, {
            "stage": "data_request",
            "reason": "missing_data",
            "missing": missing,
            "message": f"缺少必要数据：{', '.join(missing)}",
        }, guardrails

    if not plan.get("subtasks"):
        return None, None, guardrails

    plan.setdefault("intent", task_text)
    plan["total_subtasks"] = len(plan.get("subtasks") or [])
    return plan, None, guardrails


def _coder_output_url(file: str) -> str:
    if not file:
        return ""
    normalized = file.replace("\\", "/")
    if normalized.startswith("/data/"):
        return normalized
    if normalized.startswith("public/data/"):
        return f"/{normalized.removeprefix('public/')}"

    normalized = normalized.lstrip("/")
    if normalized.startswith("output/"):
        normalized = normalized[len("output/"):]
    return f"/output/{normalized}"


def _materialize_agent_output(agent_name: str, agent_output: dict) -> dict:
    result = dict(agent_output)
    if agent_name == "AmapAgent" and result.get("type") == "poi_search":
        materialized = materialize_poi_search_result(result)
        if materialized:
            result["materialized"] = materialized
    return result


def _augment_agent_input(agent_name: str | None, agent_input: dict | None, all_results: dict) -> dict:
    augmented = dict(agent_input or {})
    if agent_name != "CoderAgent":
        return augmented

    # AmapAgent → CoderAgent data wiring (existing)
    amap_keys = sorted([k for k in all_results if k.startswith("AmapAgent#") or k == "AmapAgent"])
    amap_result = all_results[amap_keys[-1]] if amap_keys else None
    materialized = amap_result.get("materialized") if isinstance(amap_result, dict) else None
    if materialized:
        dataset_id = str(augmented.get("dataset_id") or "").strip()
        placeholders = {"", "poi_search_result", "amap_poi_result", "amap_poi", "poi", "pois", "search_result"}
        known_dataset = dataset_id in {"haidian_boundary", "haidian_school_poi"} or dataset_id.startswith("uploaded_")
        analysis_task = augmented.get("task_type") in {"buffer_analysis", "spatial_query", "data_export"}
        uses_poi_result = not augmented.get("input_geojson") and (
            dataset_id in placeholders or (analysis_task and not known_dataset)
        )
        if uses_poi_result:
            original_dataset_id = augmented.get("dataset_id")
            augmented.update({
                "source_dataset_id": original_dataset_id,
                "dataset_id": materialized["dataset_id"],
                "input_geojson": materialized["file_path"],
                "input_source_url": materialized["source_url"],
                "input_layer_id": materialized["layer_id"],
                "input_layer_name": materialized["layer_name"],
                "input_feature_count": materialized["feature_count"],
            })
    else:
        # CoderAgent → CoderAgent data wiring (new): pass previous CoderAgent's
        # output_layers as input_geojson so the next subtask can read it.
        coder_keys = sorted([k for k in all_results if k.startswith("CoderAgent#")])
        if coder_keys and not augmented.get("input_geojson"):
            prev = all_results[coder_keys[-1]]
            prev_layers = prev.get("output_layers") or []
            logger.info("[Manager] CoderAgent→CoderAgent wiring: coder_keys=%s, prev_layers=%d", coder_keys, len(prev_layers))
            if prev_layers and isinstance(prev_layers[0], dict):
                url = prev_layers[0].get("url") or prev_layers[0].get("source_url")
                if url:
                    try:
                        from geolens.dependencies import get_dataset_inventory_repository
                        inventory = get_dataset_inventory_repository()
                        augmented["input_geojson"] = str(inventory.file_path_for_source_url(url))
                        augmented["input_source_url"] = url
                        augmented["input_layer_name"] = prev_layers[0].get("layer_name", "")
                        logger.info("[Manager] CoderAgent→CoderAgent: set input_geojson=%s", augmented["input_geojson"])
                    except Exception as exc:
                        logger.warning("[Manager] CoderAgent→CoderAgent wiring failed: %s", exc)
    return augmented


def _is_target_recognition_input(agent_input: dict | None) -> bool:
    return is_target_recognition_task(str((agent_input or {}).get("task_type") or ""))


def _target_failure_update(
    *,
    message: str,
    guardrails: dict,
    plan: dict,
    task_queue: list[dict],
    completed_tasks: list[int],
    completed_task_records: list[dict],
    all_results: dict,
    reviewer_feedback: list[dict],
) -> dict:
    return {
        "manager_output": None,
        "executor_input": _empty_executor_input(message),
        "done": True,
        "needs_final_response": True,
        "guardrails": guardrails,
        "all_results": all_results,
        "completed_tasks": completed_tasks,
        "agent_output": None,
        "active_task": None,
        **_manager_working_state(
            plan=plan,
            task_queue=task_queue,
            active_task=None,
            completed_tasks=completed_tasks,
            completed_task_records=completed_task_records,
            all_results=all_results,
            reviewer_feedback=reviewer_feedback,
            revision_count=0,
        ),
    }


def _coder_uses_materialized_poi(all_results: dict, materialized: dict | None) -> bool:
    if not materialized:
        return False
    coder_keys = [k for k in all_results if k.startswith("CoderAgent#") or k == "CoderAgent"]
    coder_result = all_results[coder_keys[-1]] if coder_keys else None
    if not isinstance(coder_result, dict):
        return False
    return coder_result.get("input_dataset_id") == materialized.get("dataset_id")


def _stable_digest(value: dict) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]


def _route_point_name(value: dict | str | None, fallback: str) -> str:
    if isinstance(value, dict):
        return str(value.get("name") or value.get("location") or fallback)
    return str(value or fallback)


class ManagerRouteOutput(BaseModel):
    """Manager routing output schema."""

    subtask_num: int = Field(description="Current subtask number")
    total_subtasks: int = Field(description="Total number of subtasks")
    next_agent: str = Field(description="Next agent to execute")
    task_description: str = Field(description="Task description for next agent")
    agent_input: dict = Field(description="Input parameters for next agent")
    all_results: dict = Field(description="All collected results")
    executor_input: dict | None = Field(default=None, description="Executor input if done")
    done_flag: bool = Field(description="Whether all tasks are complete")
    task_id: str | None = Field(default=None, description="Correlation id for this Manager task")
    tool_call_id: str | None = Field(default=None, description="Correlation id for the dispatched worker/tool call")


def _manager_working_state(
    *,
    plan: dict,
    task_queue: list[dict],
    active_task: dict | None,
    completed_tasks: list[int],
    completed_task_records: list[dict],
    all_results: dict,
    reviewer_feedback: list[dict],
    revision_count: int,
    needs_user_state: dict | None = None,
) -> dict:
    """Build Manager-owned orchestration state without changing route behavior."""
    return {
        "working_plan": {
            "intent": plan.get("intent"),
            "resources": plan.get("resources") or {},
            "total_subtasks": len(task_queue),
        },
        "task_queue": task_queue,
        "active_task": active_task,
        "manager_completed_tasks": completed_task_records,
        "manager_all_results": all_results,
        "reviewer_feedback": reviewer_feedback,
        "revision_count": revision_count,
        "needs_user_state": needs_user_state,
    }


def build_executor_input(all_results: dict, plan: dict) -> dict:
    """Build executor_input from collected results.

    Args:
        all_results: Dict mapping agent name to their output
        plan: Original plan from Planner

    Returns:
        executor_input dict for Executor
    """
    executor_input = {
        "data_outputs": [],
        "report_outputs": [],
        "message": "",
        "actions": [],
    }
    message_parts = []

    for _key, result in all_results.items():
        agent_name = _key.rsplit("#", 1)[0] if "#" in _key else _key
        result_meta = result.get("meta") if isinstance(result.get("meta"), dict) else {}
        if agent_name == "AmapAgent":
            if result.get("type") == "poi_search":
                materialized = result.get("materialized")
                if _coder_uses_materialized_poi(all_results, materialized):
                    if materialized and materialized.get("source_url"):
                        executor_input["data_outputs"].append({
                            "type": "geojson",
                            "url": materialized["source_url"],
                        })
                        executor_input["actions"].append({
                            "type": "load_geojson_layer",
                            "_meta": result_meta,
                            "source_url": materialized["source_url"],
                            "layer_id": materialized.get("layer_id"),
                            "layer_name": materialized.get("layer_name") or f"{result.get('query') or 'POI'} POI",
                            "source_metadata": {
                                "resultKind": "generated_analysis",
                                "datasetId": materialized.get("dataset_id"),
                                "generated": True,
                            },
                            "style": {
                                "strokeColor": "#2563EB",
                                "fillColor": "#F59E0B",
                                "strokeWidth": 2,
                                "fillOpacity": 0.9,
                            },
                            "bounds": materialized.get("bounds"),
                        })
                    continue
                # Add POI search result action
                query = str(result.get("query") or "POI")
                location = str(result.get("location") or "")
                pois = result.get("pois", [])
                limit = int(result.get("limit") or result.get("offset") or len(pois) or 10)
                page = int(result.get("page") or 1)
                digest = _stable_digest({
                    "type": "poi_search_result",
                    "query": query,
                    "location": location,
                    "page": page,
                    "pois": [
                        (poi.get("id"), poi.get("location"))
                        for poi in pois
                        if isinstance(poi, dict)
                    ],
                })
                executor_input["actions"].append({
                    "type": "poi_search_result",
                    "_meta": result_meta,
                    "layerId": f"poi-{digest}",
                    "layerName": f"{query} POI",
                    "query": query,
                    "location": location,
                    "pois": pois,
                    "total_count": result.get("total_count", 0),
                    "limit": limit,
                    "page": page,
                })
            elif result.get("type") == "geocode" and result.get("location"):
                executor_input["actions"].append({
                    "type": "mark_location",
                    "_meta": result_meta,
                    "name": result.get("name") or result.get("address") or "位置",
                    "location": result.get("location"),
                    "description": result.get("city") or "",
                    "coordSystem": result.get("coordSystem") or "gcj02",
                })
            elif result.get("type") == "route":
                # Convert origin/destination to dict format if they're strings
                origin = result.get("origin")
                destination = result.get("destination")
                origin_dict = origin if isinstance(origin, dict) else {"name": origin, "location": ""}
                destination_dict = destination if isinstance(destination, dict) else {"name": destination, "location": ""}
                mode = result.get("mode", "driving")
                route_digest = _stable_digest({
                    "type": "route_layer",
                    "origin": origin_dict,
                    "destination": destination_dict,
                    "polyline": result.get("polyline"),
                    "mode": mode,
                })
                route_name = (
                    result.get("routeName")
                    or f"{_route_point_name(origin_dict, '起点')} → {_route_point_name(destination_dict, '终点')}"
                )
                executor_input["actions"].append({
                    "type": "route_layer",
                    "_meta": result_meta,
                    "routeId": f"route-{route_digest}",
                    "routeName": route_name,
                    "polyline": result.get("polyline"),
                    "origin": origin_dict,
                    "destination": destination_dict,
                    "distance": result.get("distance"),
                    "duration": result.get("duration"),
                    "steps": result.get("steps", []),
                    "mode": mode,
                    "coordSystem": "gcj02",
                })

        elif agent_name == "CoderAgent":
            if result.get("error") and not result.get("output_layers"):
                message_parts.append(str(result.get("error")))
            if result.get("assistant_text"):
                message_parts.append(str(result.get("assistant_text")))
            if isinstance(result.get("summary_action"), dict):
                executor_input["actions"].append(result["summary_action"])

            handled_urls = set()
            for layer in result.get("output_layers", []):
                if not isinstance(layer, dict):
                    continue
                output_url = _coder_output_url(layer.get("url", ""))
                if not output_url:
                    continue
                handled_urls.add(output_url)
                executor_input["data_outputs"].append({
                    "type": "geojson",
                    "url": output_url,
                })
                executor_input["actions"].append({
                    "type": "load_geojson_layer",
                    "_meta": result_meta,
                    "source_url": output_url,
                    "layer_id": layer.get("layer_id"),
                    "layer_name": layer.get("layer_name"),
                    "source_metadata": layer.get("source_metadata"),
                    "style": layer.get("style"),
                    "bounds": layer.get("bounds"),
                })
                if layer.get("fit_bounds") and layer.get("bounds"):
                    executor_input["actions"].append({
                        "type": "fit_bounds",
                        "_meta": result_meta,
                        "bounds": layer.get("bounds"),
                        "padding": 24,
                    })

            for file in result.get("output_files", []):
                # Skip .geojson if output_layers already handled it (they have
                # proper /data/ URLs; output_files would produce broken /output/ URLs).
                if file.endswith(".geojson") and result.get("output_layers"):
                    continue
                output_url = _coder_output_url(file)
                if output_url in handled_urls:
                    continue
                output_name = output_url.rsplit("/", 1)[-1]
                if file.endswith(".geojson"):
                    executor_input["data_outputs"].append({
                        "type": "geojson",
                        "url": output_url,
                    })
                    executor_input["actions"].append({
                        "type": "load_geojson_layer",
                        "_meta": result_meta,
                        "source_url": output_url,
                        "layer_name": output_name.removesuffix(".geojson"),
                    })
                elif file.endswith(".csv"):
                    executor_input["report_outputs"].append({
                        "type": "csv",
                        "url": output_url,
                    })

    # Build summary message
    messages = list(message_parts)
    if executor_input["data_outputs"]:
        messages.append(f"生成 {len(executor_input['data_outputs'])} 个数据文件")
    if executor_input["actions"]:
        action_types = [a["type"] for a in executor_input["actions"]]
        messages.append(f"执行了 {len(executor_input['actions'])} 个操作: {', '.join(action_types)}")

    executor_input["message"] = "。".join(messages) if messages else "任务已完成"

    return executor_input


def manager_node(state: MainState) -> dict:
    """Manager node: Dispatch tasks and collect results.

    Args:
        state: Current state with plan, all_results, review_result

    Returns:
        State update with manager_output
    """
    thread_id = state.get("session_id")
    run_id = state.get("run_id")
    set_correlation_ids(thread_id=thread_id, run_id=run_id)
    guardrails = ensure_guardrail_context(state.get("guardrails"))
    try:
        guardrails = increment_guardrail_counter(guardrails, "agent_steps", "max_agent_steps")
    except GuardrailFailure as failure:
        return guardrail_failure_update(guardrails, failure)

    if state.get("done") and state.get("needs_final_response"):
        return {
            "manager_output": None,
            "guardrails": guardrails,
        }

    if (state.get("cancellation_signal") or {}).get("requested"):
        guardrails = request_cancellation(guardrails, (state.get("cancellation_signal") or {}).get("text"))
        failure = GuardrailFailure(
            kind=GuardrailFailureKind.CANCELLATION,
            code="user_cancelled",
            message=str(guardrails.get("cancellation_reason") or "已取消当前任务，未继续派发后续步骤"),
        )
        logger.info("[Manager] cancellation requested; stop dispatching future tasks")
        update = guardrail_failure_update(guardrails, failure)
        update.update({
            "manager_output": None,
            "executor_input": _empty_executor_input("已取消当前任务，未继续派发后续步骤"),
            "done": True,
            "needs_final_response": True,
            "cancellation_signal": None,
            "agent_output": None,
            "active_task": None,
            "manager_all_results": dict(state.get("all_results") or {}),
        })
        return update

    try:
        guardrails = ensure_not_cancelled(guardrails)
    except GuardrailFailure as failure:
        return guardrail_failure_update(guardrails, failure)

    plan = state.get("plan")
    generated_plan_update: dict = {}
    generated_new_plan = False
    if not plan:
        try:
            plan, needs_user_state, guardrails = _generate_initial_plan(state, guardrails)
        except GuardrailFailure as failure:
            return guardrail_failure_update(guardrails, failure)
        if needs_user_state:
            fallback_plan = plan or {
                "intent": _executable_task_text(state),
                "resources": {},
                "subtasks": [],
                "total_subtasks": 0,
            }
            try:
                guardrails = increment_guardrail_counter(guardrails, "needs_user_loops", "max_needs_user_loops")
            except GuardrailFailure as failure:
                failure = GuardrailFailure(
                    kind=GuardrailFailureKind.CIRCUIT_BREAKER,
                    code="needs_user_loop_limit",
                    message="多次需要补充信息仍无法继续，已停止当前任务",
                    detail=failure.to_dict(),
                )
                return guardrail_failure_update(guardrails, failure)
            return {
                "plan": plan,
                "manager_output": None,
                "guardrails": guardrails,
                **_manager_working_state(
                    plan=fallback_plan,
                    task_queue=fallback_plan.get("subtasks") or [],
                    active_task=None,
                    completed_tasks=[],
                    completed_task_records=[],
                    all_results={},
                    reviewer_feedback=[],
                    revision_count=0,
                    needs_user_state=needs_user_state,
                ),
            }
        if not plan:
            return {"manager_output": None}
        generated_plan_update = {
            "plan": plan,
            "plan_confirmed": True,
            "planner_response_complete": True,
            "guardrails": guardrails,
            "revision_signal": None,
            "last_agent": None,
            "agent_output": None,
            "review_result": None,
        }
        generated_new_plan = True

    completed_tasks = [] if generated_new_plan else state.get("completed_tasks", [])
    completed_task_records = [] if generated_new_plan else list(state.get("manager_completed_tasks") or [])
    all_results = {} if generated_new_plan else dict(state.get("all_results") or state.get("manager_all_results") or {})
    review_result = None if generated_new_plan else state.get("review_result")
    revision_count = 0 if generated_new_plan else state.get("revision_count", 0)
    reviewer_feedback = [] if generated_new_plan else list(state.get("reviewer_feedback") or [])

    last_agent = None if generated_new_plan else state.get("last_agent")
    agent_output = None if generated_new_plan else state.get("agent_output")
    subtasks = plan.get("subtasks", [])
    task_queue = list(subtasks if generated_new_plan else state.get("task_queue") or subtasks)

    # 1. Handle revision first.
    if review_result == "REVISION":
        try:
            guardrails = increment_guardrail_counter(guardrails, "reviewer_failures", "max_reviewer_failures")
            guardrails = ensure_not_cancelled(guardrails)
        except GuardrailFailure as failure:
            if failure.kind == GuardrailFailureKind.BUDGET:
                failure = GuardrailFailure(
                    kind=GuardrailFailureKind.CIRCUIT_BREAKER,
                    code="reviewer_failure_limit",
                    message="Reviewer 多次要求返工，已停止当前任务",
                    detail=failure.to_dict(),
                )
            return guardrail_failure_update(guardrails, failure)

        active_task = state.get("active_task") or {}
        reviewer_feedback = reviewer_feedback + [{
            "task_index": len(completed_tasks),
            "agent": last_agent,
            "result": review_result,
            "revision_count": revision_count + 1,
            "timestamp": datetime.now().isoformat(),
        }]
        if revision_count < MAX_REVISIONS:
            # Still within budget → re-dispatch the same agent (idempotent retry).
            retry_task_id = str(active_task.get("task_id") or task_id_for_index(run_id, len(completed_tasks)))
            retry_tool_call_id = str(
                active_task.get("tool_call_id")
                or tool_call_id_for_task(retry_task_id, str(last_agent or "agent"))
            )
            set_correlation_ids(
                thread_id=thread_id,
                run_id=run_id,
                task_id=retry_task_id,
                tool_call_id=retry_tool_call_id,
            )
            logger.info(
                "[Manager] REVISION retry %d/%d for %s",
                revision_count + 1, MAX_REVISIONS, last_agent,
            )
            return {
                "manager_output": RouteSchema(
                    subtask_num=len(completed_tasks),
                    total_subtasks=plan.get("total_subtasks", 1),
                    next_agent=last_agent,
                    task_description=active_task.get("description") or "返工修复",
                    agent_input=active_task.get("input") or {},
                    all_results=all_results,
                    done_flag=False,
                    task_id=retry_task_id,
                    tool_call_id=retry_tool_call_id,
                ),
                "guardrails": guardrails,
                "agent_output": None,  # Clear failed output
                "all_results": all_results,
                "completed_tasks": completed_tasks,  # Keep unchanged
                **_manager_working_state(
                    plan=plan,
                    task_queue=task_queue,
                    active_task=task_queue[len(completed_tasks)] if len(completed_tasks) < len(task_queue) else None,
                    completed_tasks=completed_tasks,
                    completed_task_records=completed_task_records,
                    all_results=all_results,
                    reviewer_feedback=reviewer_feedback,
                    revision_count=revision_count + 1,
                ),
            }
        # Budget exhausted → give up this subtask, advance, and continue.
        # Prevents the infinite ReviewerCoder→Manager loop (任务 #8).
        logger.warning(
            "[Manager] subtask %d (%s) exceeded max revisions (%d), skipping",
            len(completed_tasks), last_agent, MAX_REVISIONS,
        )
        completed_tasks = completed_tasks + [len(completed_tasks)]
        completed_task_records = completed_task_records + [{
            "task_index": len(completed_task_records),
            "agent": last_agent,
            "status": "skipped_after_revision_budget",
            "task_id": (state.get("active_task") or {}).get("task_id"),
            "tool_call_id": (state.get("active_task") or {}).get("tool_call_id"),
            "timestamp": datetime.now().isoformat(),
        }]
        revision_count = 0
        agent_output = None  # Don't collect the failed output below.
        # fall through to dispatch-next / build-executor logic.

    # 2. Collect last agent result if available and approved (CONTINUE)
    # Also pass agent's tool_events to frontend
    collected_tool_events = []
    if last_agent and agent_output:
        agent_output = _materialize_agent_output(last_agent, agent_output)
        all_results[f"{last_agent}#{len(completed_tasks)}"] = agent_output
        result_meta = agent_output.get("meta") if isinstance(agent_output.get("meta"), dict) else {}
        # Extract tool_events from agent_output
        if "tool_events" in agent_output:
            collected_tool_events = annotate_tool_events(
                agent_output["tool_events"],
                thread_id=thread_id,
                run_id=run_id,
                task_id=result_meta.get("task_id"),
                tool_call_id=result_meta.get("tool_call_id"),
            )
        # Mark task as complete AFTER collection
        completed_tasks = completed_tasks + [len(completed_tasks)]
        completed_task_records = completed_task_records + [{
            "task_index": len(completed_task_records),
            "agent": last_agent,
            "status": "completed",
            "task_id": result_meta.get("task_id"),
            "tool_call_id": result_meta.get("tool_call_id"),
            "timestamp": datetime.now().isoformat(),
        }]

    # 3. Continue to next subtask (if not all complete)
    total_subtasks = len(task_queue)

    if len(completed_tasks) < total_subtasks:
        try:
            guardrails = ensure_not_cancelled(guardrails)
        except GuardrailFailure as failure:
            return guardrail_failure_update(guardrails, failure)

        task_index = len(completed_tasks)
        next_subtask = dict(task_queue[task_index])
        next_agent = next_subtask.get("agent")
        task_description = next_subtask.get("description", "")
        task_id = next_subtask.get("task_id") or task_id_for_index(run_id, task_index)
        tool_call_id = next_subtask.get("tool_call_id") or tool_call_id_for_task(task_id, next_agent)
        next_subtask["task_id"] = task_id
        next_subtask["tool_call_id"] = tool_call_id
        set_correlation_ids(thread_id=thread_id, run_id=run_id, task_id=task_id, tool_call_id=tool_call_id)
        agent_input = _augment_agent_input(next_agent, next_subtask.get("input", {}), all_results)
        if agent_input != (next_subtask.get("input") or {}):
            next_subtask["input"] = agent_input
            task_queue = list(task_queue)
            task_queue[task_index] = next_subtask

        if next_agent == "CoderAgent" and _is_target_recognition_input(agent_input):
            frontend_state = state.get("frontend_state")
            if frontend_state is None:
                return {
                    **generated_plan_update,
                    "manager_output": None,
                    "guardrails": guardrails,
                    "all_results": all_results,
                    "completed_tasks": completed_tasks,
                    **_manager_working_state(
                        plan=plan,
                        task_queue=task_queue,
                        active_task=next_subtask,
                        completed_tasks=completed_tasks,
                        completed_task_records=completed_task_records,
                        all_results=all_results,
                        reviewer_feedback=reviewer_feedback,
                        revision_count=0,
                        needs_user_state={
                            "stage": "frontend_state_request",
                            "reason": "target_recognition_requires_frontend_state",
                            "message": "需要当前地图视角和已加载图层状态来执行目标识别。",
                            "task_type": agent_input.get("task_type"),
                        },
                    ),
                }

            try:
                coverage = resolve_frontend_target_context(frontend_state, str(agent_input.get("task_type")))
            except TargetRecognitionStateError as exc:
                return _target_failure_update(
                    message=str(exc),
                    guardrails=guardrails,
                    plan=plan,
                    task_queue=task_queue,
                    completed_tasks=completed_tasks,
                    completed_task_records=completed_task_records,
                    all_results=all_results,
                    reviewer_feedback=reviewer_feedback,
                )

            imagery = coverage.imagery
            agent_input = {
                **agent_input,
                "imagery_id": imagery.imagery_id,
                "coverage_layer": coverage.coverage_layer,
                "coverage_bounds": coverage.coverage_bounds,
                "viewport": coverage.viewport,
            }
            next_subtask["input"] = agent_input
            task_queue = list(task_queue)
            task_queue[task_index] = next_subtask

        # === Send pending status: 即将执行某 Agent ===
        pending_event = build_tool_event(
            tool_type=next_agent.lower() if next_agent else "agent",
            status=ToolStatus.PENDING,
            detail=f"正在执行: {task_description}",
            meta=correlation_meta(
                thread_id=thread_id,
                run_id=run_id,
                task_id=task_id,
                tool_call_id=tool_call_id,
            ),
        )

        # Combine collected events + new pending event
        all_tool_events = collected_tool_events + [pending_event]

        return {
            **generated_plan_update,
            "manager_output": RouteSchema(
                subtask_num=len(completed_tasks) + 1,
                total_subtasks=total_subtasks,
                next_agent=next_agent,
                task_description=task_description,
                agent_input=agent_input,
                all_results=all_results,
                done_flag=False,
                task_id=task_id,
                tool_call_id=tool_call_id,
            ),
            "tool_events": all_tool_events,  # Pass all events to frontend
            "timeline": [timeline_tool_from_event(e) for e in all_tool_events],
            "guardrails": guardrails,
            "all_results": all_results,
            "completed_tasks": completed_tasks,
            **_manager_working_state(
                plan=plan,
                task_queue=task_queue,
                active_task=next_subtask,
                completed_tasks=completed_tasks,
                completed_task_records=completed_task_records,
                all_results=all_results,
                reviewer_feedback=reviewer_feedback,
                revision_count=0,
            ),
        }

    # 4. All done, build executor_input
    try:
        guardrails = ensure_not_cancelled(guardrails)
    except GuardrailFailure as failure:
        return guardrail_failure_update(guardrails, failure)

    logger.info("[Manager] build_executor_input: all_results keys=%s", list(all_results.keys()))
    executor_input = build_executor_input(all_results, plan)
    executor_task_id = task_id_for_index(run_id, total_subtasks)
    executor_tool_call_id = tool_call_id_for_task(executor_task_id, "executor")
    set_correlation_ids(
        thread_id=thread_id,
        run_id=run_id,
        task_id=executor_task_id,
        tool_call_id=executor_tool_call_id,
    )

    return {
        **generated_plan_update,
        "manager_output": RouteSchema(
            subtask_num=total_subtasks,
            total_subtasks=total_subtasks,
            next_agent="Executor",
            task_description="整理结果发送前端",
            agent_input={},
            all_results=all_results,
            executor_input=executor_input,
            done_flag=True,
            task_id=executor_task_id,
            tool_call_id=executor_tool_call_id,
        ),
        "executor_input": executor_input,
        "all_results": all_results,
        "tool_events": collected_tool_events,  # Pass final events to frontend
        "timeline": [timeline_tool_from_event(e) for e in collected_tool_events],
        "guardrails": guardrails,
        "all_results": all_results,
        "completed_tasks": completed_tasks,
        **_manager_working_state(
            plan=plan,
            task_queue=task_queue,
            active_task=None,
            completed_tasks=completed_tasks,
            completed_task_records=completed_task_records,
            all_results=all_results,
            reviewer_feedback=reviewer_feedback,
            revision_count=0,
        ),
    }


def manager_router(state: MainState) -> Literal["AmapAgent", "CoderAgent", "Executor", "InteractionAgent"]:
    """Route based on manager_output.

    Args:
        state: Current state with manager_output

    Returns:
        Next agent name
    """
    manager_output = state.get("manager_output")

    if state.get("needs_user_state"):
        return "InteractionAgent"

    if not manager_output:
        return "InteractionAgent"

    next_agent = manager_output.get("next_agent")

    if next_agent == "Executor":
        return "Executor"

    return next_agent  # "AmapAgent" or "CoderAgent"
