"""DeepSeek LLM service with function calling support."""

import json
import logging

import httpx

from ai_webgis_agent.core import RuntimeSettings
from ai_webgis_agent.schemas import (
    AIAction,
    BufferAnalysisAIAction,
    ChatAIAction,
    ClarifyAIAction,
    FitBoundsAIAction,
    LoadDatasetAIAction,
    UnsupportedAIAction,
)
from ai_webgis_agent.modules.llm.prompts import (
    AI_ROUTING_SYSTEM_PROMPT,
    build_routing_user_prompt,
)


logger = logging.getLogger(__name__)


class DeepSeekConfigurationError(RuntimeError):
    """Raised when DeepSeek API key is not configured."""
    pass


class AIRoutingError(RuntimeError):
    """Raised when AI routing fails."""
    pass


# Function calling schema for DeepSeek (OpenAI-compatible)
ROUTING_FUNCTION_SCHEMA = {
    "name": "execute_map_action",
    "description": "执行地图操作决策",
    "parameters": {
        "type": "object",
        "properties": {
            "action_type": {
                "type": "string",
                "enum": ["load_dataset", "buffer_analysis", "fit_bounds", "clarify", "chat", "unsupported"],
                "description": "操作类型",
            },
            "dataset_id": {
                "type": "string",
                "description": "目标数据集 ID（load_dataset/buffer_analysis/fit_bounds 时需要）",
            },
            "distance_meters": {
                "type": "number",
                "description": "缓冲距离（buffer_analysis 时需要，范围 1-10000 米）",
            },
            "target": {
                "type": "string",
                "enum": ["dataset", "buffer_result", "custom"],
                "description": "fit_bounds 的目标类型",
            },
            "question": {
                "type": "string",
                "description": "澄清问题（clarify 时需要）",
            },
            "options": {
                "type": "array",
                "items": {"type": "string"},
                "description": "澄清选项 ID 列表",
            },
            "response": {
                "type": "string",
                "description": "直接回复内容（chat 时需要）",
            },
            "reason": {
                "type": "string",
                "description": "决策理由",
            },
            "fallback_message": {
                "type": "string",
                "description": "不支持时的提示消息（unsupported 时需要）",
            },
        },
        "required": ["action_type", "reason"],
    },
}


async def call_deepseek_routing(
    message: str,
    available_datasets: list[dict],
    settings: RuntimeSettings,
    uploaded_datasets: list[dict] | None = None,
) -> AIAction:
    """Use DeepSeek for routing decision with function calling."""

    if not settings.model_configured:
        raise DeepSeekConfigurationError("DeepSeek 配置缺失：请设置 DEEPSEEK_API_KEY")

    url = f"{settings.deepseek_base_url.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }

    user_prompt = build_routing_user_prompt(message, available_datasets, uploaded_datasets)

    payload = {
        "model": settings.deepseek_model,
        "messages": [
            {"role": "system", "content": AI_ROUTING_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ],
        "tools": [
            {
                "type": "function",
                "function": ROUTING_FUNCTION_SCHEMA,
            }
        ],
        "tool_choice": {"type": "function", "function": {"name": "execute_map_action"}},
        "temperature": 0.1,  # Low temperature for stable routing
    }

    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()

        # Extract tool call result
        choices = data.get("choices", [])
        if not choices:
            raise AIRoutingError("DeepSeek 返回空响应")

        message_obj = choices[0].get("message", {})
        tool_calls = message_obj.get("tool_calls", [])

        if not tool_calls:
            # Fallback: try to parse content as JSON
            content = message_obj.get("content", "")
            logger.warning(f"No tool_calls in response, trying to parse content: {content[:100]}")
            return parse_fallback_response(content)

        tool_call = tool_calls[0]
        function_args = json.loads(tool_call["function"]["arguments"])

        return convert_to_ai_action(function_args)

    except httpx.TimeoutException as e:
        logger.error(f"DeepSeek API timeout: {e}")
        raise AIRoutingError(f"DeepSeek API 超时: {e}") from e
    except httpx.HTTPStatusError as e:
        logger.error(f"DeepSeek API error: {e.response.status_code}")
        raise AIRoutingError(f"DeepSeek API 错误: {e.response.status_code}") from e
    except json.JSONDecodeError as e:
        logger.error(f"Failed to parse function arguments: {e}")
        raise AIRoutingError(f"解析 LLM 返回失败: {e}") from e


def convert_to_ai_action(args: dict) -> AIAction:
    """Convert function calling arguments to AIAction."""

    action_type = args.get("action_type", "unsupported")

    if action_type == "load_dataset":
        return LoadDatasetAIAction(
            type="load_dataset",
            dataset_id=args.get("dataset_id", ""),
            reason=args.get("reason", ""),
        )
    elif action_type == "buffer_analysis":
        distance = args.get("distance_meters", 1000)
        # Clamp distance to valid range
        distance = max(1, min(10000, distance))
        return BufferAnalysisAIAction(
            type="buffer_analysis",
            dataset_id=args.get("dataset_id", ""),
            distance_meters=distance,
            reason=args.get("reason", ""),
        )
    elif action_type == "fit_bounds":
        return FitBoundsAIAction(
            type="fit_bounds",
            target=args.get("target", "dataset"),
            dataset_id=args.get("dataset_id"),
            reason=args.get("reason", ""),
        )
    elif action_type == "clarify":
        return ClarifyAIAction(
            type="clarify",
            question=args.get("question", "请选择一个数据集"),
            options=args.get("options", []),
            reason=args.get("reason", ""),
        )
    elif action_type == "chat":
        return ChatAIAction(
            type="chat",
            response=args.get("response", ""),
            reason=args.get("reason", ""),
        )
    else:
        return UnsupportedAIAction(
            type="unsupported",
            reason=args.get("reason", ""),
            fallback_message=args.get("fallback_message", "暂不支持此操作"),
        )


def parse_fallback_response(content: str) -> AIAction:
    """When function calling fails, try to parse JSON content."""
    try:
        # Try to extract JSON from content
        content = content.strip()
        # Handle potential markdown code blocks
        if content.startswith("```json"):
            content = content[7:]
        if content.startswith("```"):
            content = content[3:]
        if content.endswith("```"):
            content = content[:-3]
        content = content.strip()

        data = json.loads(content)
        return convert_to_ai_action(data)
    except json.JSONDecodeError:
        # Return as chat response
        return ChatAIAction(
            type="chat",
            response=content,
            reason="fallback to plain text response",
        )


async def call_deepseek(message: str, settings: RuntimeSettings) -> str:
    """Call DeepSeek for plain text chat (backward compatible)."""

    if not settings.model_configured:
        raise DeepSeekConfigurationError("DeepSeek 配置缺失：请设置 DEEPSEEK_API_KEY 后再使用通用对话。")

    url = f"{settings.deepseek_base_url.rstrip('/')}/chat/completions"
    headers = {
        "Authorization": f"Bearer {settings.deepseek_api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": settings.deepseek_model,
        "messages": [
            {
                "role": "system",
                "content": "你是 AI WebGIS Agent。回答要简洁，并说明当前首个 GIS 工具命令是\"加载海淀区边界\"。",
            },
            {"role": "user", "content": message},
        ],
        "temperature": 0.2,
    }

    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.post(url, headers=headers, json=payload)
        response.raise_for_status()
        data = response.json()

    content = data["choices"][0]["message"]["content"]
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("DeepSeek 返回了空响应。")

    return content.strip()