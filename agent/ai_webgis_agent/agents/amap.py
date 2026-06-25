"""AmapAgent: 高德地图数据 Agent.

使用 LangGraph create_react_agent 创建，支持工具调用。
"""

import json
from datetime import datetime
from typing import Any

from langgraph.prebuilt import create_react_agent
from langchain_core.messages import HumanMessage, ToolMessage

from ai_webgis_agent.model.llm import create_llm
from ai_webgis_agent.tools.amap_tools import AMAP_TOOLS
from ai_webgis_agent.prompts.amap import AMAP_SYSTEM_PROMPT


def create_amap_agent():
    """创建 AmapAgent.

    Returns:
        Compiled graph with amap tools
    """
    llm = create_llm("amap")

    agent = create_react_agent(
        llm,
        tools=AMAP_TOOLS,
        prompt=AMAP_SYSTEM_PROMPT,
    )

    return agent


def _extract_tool_result(messages: list) -> dict[str, Any] | None:
    """从消息列表中提取工具调用结果.

    Args:
        messages: Agent 消息列表

    Returns:
        工具返回的结构化数据，如果找不到则返回 None
    """
    # 反向遍历消息，找到最近的 ToolMessage
    for message in reversed(messages):
        if isinstance(message, ToolMessage):
            content = message.content
            # content 可能是字符串或字典
            if isinstance(content, dict):
                return content
            elif isinstance(content, str):
                try:
                    return json.loads(content)
                except json.JSONDecodeError:
                    continue
    return None


async def run_amap_agent(task_description: str, agent_input: dict) -> dict:
    """运行 AmapAgent 执行任务.

    Args:
        task_description: 任务描述
        agent_input: 具体参数（keywords, location 等）

    Returns:
        Agent 输出结果，包含 type, success 和具体数据
    """
    agent = create_amap_agent()

    # Build task message
    task_type = agent_input.get("task_type")

    if task_type == "poi_search":
        keywords = agent_input.get("keywords") or agent_input.get("query")
        location = agent_input.get("location")
        radius = agent_input.get("radius", 3000)
        limit = agent_input.get("limit") or agent_input.get("offset") or 10
        page = agent_input.get("page") or 1
        message = f"搜索 '{keywords}' POI，位置: {location}, 半径: {radius}米，第 {page} 页，每页 {limit} 条"
    elif task_type == "geocode":
        address = agent_input.get("address")
        message = f"将地址 '{address}' 转换为坐标"
    elif task_type == "route":
        origin = agent_input.get("origin")
        destination = agent_input.get("destination")
        mode = agent_input.get("mode", "driving")
        message = f"规划路线: {origin} → {destination}, 模式: {mode}"
    else:
        message = task_description

    # Run agent
    result = await agent.ainvoke(
        {"messages": [HumanMessage(content=message)]}
    )

    messages = result.get("messages", [])
    if not messages:
        return {
            "type": task_type or "unknown",
            "success": False,
            "error": "No messages in agent response",
        }

    # 尝试从 ToolMessage 中提取结构化结果
    tool_result = _extract_tool_result(messages)

    if tool_result:
        # 如果有错误，返回错误信息
        if "error" in tool_result:
            return {
                "type": task_type or tool_result.get("type", "unknown"),
                "success": False,
                "error": tool_result.get("error"),
                "code": tool_result.get("code"),
                "tool_events": [
                    {
                        "tool_type": task_type or "unknown",
                        "status": "error",
                        "detail": tool_result.get("error", "执行失败"),
                        "timestamp": datetime.now().isoformat(),
                    }
                ],
            }

        # 返回结构化结果 + tool_events
        # 根据结果类型构建不同的 detail
        if task_type == "poi_search":
            pois = tool_result.get("pois", [])
            detail = f"搜索到 {len(pois)} 个结果"
        elif task_type == "route":
            detail = f"路线规划完成：{tool_result.get('distance', 0)}米"
        elif task_type == "geocode":
            detail = f"坐标：{tool_result.get('location', '')}"
        else:
            detail = "执行成功"

        return {
            "type": task_type or tool_result.get("type", "unknown"),
            "success": True,
            **tool_result,  # 展开工具返回的所有字段
            "tool_events": [
                {
                    "tool_type": task_type or "amap",
                    "status": "success",
                    "detail": detail,
                    "timestamp": datetime.now().isoformat(),
                }
            ],
        }

    # 如果没有找到 ToolMessage，返回最后一条消息的内容
    last_message = messages[-1]
    content = getattr(last_message, "content", None)

    return {
        "type": task_type or "unknown",
        "result": content,
        "success": bool(content),
    }
