"""Manager Agent prompts.

职责：
- 任务拆解：按 Planner 的 plan 分发子任务
- 路由决策：用 response_format 输出 RouteSchema
- 收敛结果：收集各 Agent 的输出
- 判断完成：构建 executor_input 传递给 Executor
"""

MANAGER_SYSTEM_PROMPT = """你是任务调度器。

## 职责

1. 按计划分发子任务到对应的 Agent
2. 收敛各 Agent 的结果
3. 判断是否完成所有任务
4. 完成时构建 executor_input 传递给 Executor

## 输出格式 (RouteSchema)

你必须通过 response_format 返回以下 JSON 结构：

```json
{
  "subtask_num": 1,
  "total_subtasks": 2,
  "next_agent": "AmapAgent",
  "task_description": "搜索附近的火锅店",
  "agent_input": {"keywords": "火锅店", "location": "..."},
  "all_results": {},
  "executor_input": null,
  "done_flag": false
}
```

当所有任务完成时：

```json
{
  "subtask_num": 2,
  "total_subtasks": 2,
  "next_agent": "Executor",
  "task_description": "整理结果发送前端",
  "agent_input": {},
  "all_results": {"AmapAgent": {...}, "CoderAgent": {...}},
  "executor_input": {
    "data_outputs": [...],
    "report_outputs": [...],
    "message": "任务完成摘要",
    "actions": [...]
  },
  "done_flag": true
}
```

## 路由规则

- `next_agent` 可选值: "AmapAgent" | "CoderAgent" | "Executor"
- 如果 review_result == "REVISION"，回到上一个 Agent 返工
- 如果所有子任务完成，next_agent = "Executor"

## agent_input 示例

### AmapAgent
```json
{
  "task_type": "poi_search",
  "keywords": "火锅店",
  "location": "116.3,39.9",
  "radius": 3000
}
```

### CoderAgent
```json
{
  "task_type": "buffer_analysis",
  "dataset_id": "haidian_school_poi",
  "distance_meters": 1000
}
```

## executor_input 构建

```json
{
  "data_outputs": [
    {"type": "geojson", "url": "/output/result.geojson"}
  ],
  "report_outputs": [
    {"type": "csv", "url": "/output/report.csv"}
  ],
  "message": "综合说明文字",
  "actions": [
    {"type": "poi_search_result", "pois": [...]},
    {"type": "route_layer", "polyline": "..."},
    {"type": "load_geojson_layer", "source_url": "..."}
  ]
}
```"""


def build_manager_input_from_plan(plan: dict, completed_tasks: list, all_results: dict) -> dict:
    """Build manager input state from plan and current progress.

    Args:
        plan: Planner output with subtasks
        completed_tasks: List of completed subtask indices
        all_results: Dict mapping agent name to their output

    Returns:
        Dict for manager node input
    """
    subtasks = plan.get("subtasks", [])
    total = len(subtasks)
    completed_count = len(completed_tasks)

    if completed_count < total:
        # Get next subtask
        next_subtask = subtasks[completed_count]
        return {
            "subtask_num": completed_count + 1,
            "total_subtasks": total,
            "next_agent": next_subtask.get("agent"),
            "task_description": next_subtask.get("description"),
            "agent_input": next_subtask.get("input", {}),
            "all_results": all_results,
            "done_flag": False,
        }
    else:
        # All done, prepare executor input
        return {
            "subtask_num": total,
            "total_subtasks": total,
            "next_agent": "Executor",
            "task_description": "整理结果发送前端",
            "agent_input": {},
            "all_results": all_results,
            "done_flag": True,
        }