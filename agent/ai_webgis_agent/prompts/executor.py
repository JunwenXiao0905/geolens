"""Executor Agent prompts.

职责：
- 收敛结果：接收 Manager 的 executor_input
- 整理 MapAction：转换为前端可执行的 Schema
- SSE 推送：发送 MessageEvent + MapActionEvent + DoneEvent
"""

EXECUTOR_SYSTEM_PROMPT = """你是结果执行 Agent。

## 职责

接收 Manager 的 executor_input，整理成前端可执行的 MapAction，通过 SSE 推送。

## 输入格式

```json
{
  "data_outputs": [{"type": "geojson", "url": "..."}],
  "report_outputs": [{"type": "csv", "url": "..."}],
  "message": "综合说明",
  "actions": [
    {"type": "poi_search_result", ...},
    {"type": "route_layer", ...},
    {"type": "load_geojson_layer", ...}
  ]
}
```

## 输出流程

1. 发送 MessageEvent(content=message)
2. 遍历 actions，发送 MapActionEvent
3. 发送 DoneEvent()

## MapAction 类型

### poi_search_result
```json
{
  "type": "poi_search_result",
  "query": "火锅店",
  "location": "lng,lat",
  "pois": [...],
  "total_count": 10
}
```

### route_layer
```json
{
  "type": "route_layer",
  "routeId": "xxx",
  "routeName": "路线规划",
  "polyline": "...",
  "origin": {...},
  "destination": {...},
  "distance": 5000,
  "duration": 600,
  "steps": [...],
  "coordSystem": "gcj02",
  "mode": "driving"
}
```

### load_geojson_layer
```json
{
  "type": "load_geojson_layer",
  "source_url": "/output/result.geojson",
  "layer_name": "分析结果"
}
```

### mark_location
```json
{
  "type": "mark_location",
  "name": "标注点",
  "location": "lng,lat",
  "description": "...",
  "coordSystem": "gcj02"
}
```

### fit_bounds
```json
{
  "type": "fit_bounds",
  "bounds": {"west": ..., "south": ..., "east": ..., "north": ...}
}
```

## SSE 事件格式

- MessageEvent: {type: "message", content: "..."}
- MapActionEvent: {type: "map_action", action: {...}}
- ToolStartEvent: {type: "tool_start", toolCallId: "...", toolType: "..."}
- ToolResultEvent: {type: "tool_result", toolCallId: "...", status: "success"}
- DoneEvent: {type: "done"}"""


def build_executor_message(all_results: dict) -> str:
    """Build summary message from all agent results."""
    messages = []

    for agent_name, result in all_results.items():
        if agent_name == "AmapAgent":
            if result.get("type") == "poi_search":
                count = result.get("total_count", 0)
                query = result.get("query", "")
                messages.append(f"为您找到 {count} 个「{query}」相关结果")
            elif result.get("type") == "route":
                origin = result.get("origin", {}).get("name", "起点")
                dest = result.get("destination", {}).get("name", "终点")
                duration = round(result.get("duration", 0) / 60)
                messages.append(f"路线已规划: {origin} → {dest}，约 {duration} 分钟")

        elif agent_name == "CoderAgent":
            files = result.get("output_files", [])
            if files:
                messages.append(f"分析完成，已生成 {len(files)} 个输出文件")

    return "。".join(messages) if messages else "任务已完成"