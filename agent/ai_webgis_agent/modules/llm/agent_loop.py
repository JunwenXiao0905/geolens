"""Agent Loop with tool chaining capability."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator
from typing import TYPE_CHECKING, Callable

import httpx

from ai_webgis_agent.core import RuntimeSettings
from ai_webgis_agent.modules.llm.prompts import get_agent_system_prompt
from ai_webgis_agent.modules.llm.tools import AGENT_TOOLS, MAX_ITERATIONS
from ai_webgis_agent.modules.llm.tool_executor import ToolExecutor
from ai_webgis_agent.schemas import (
    AIAction,
    BufferAnalysisAIAction,
    ChatAIAction,
    POISearchResultAIAction,
    RouteLayerAIAction,
    RequestLocationAIAction,
    UnsupportedAIAction,
)
from ai_webgis_agent.schemas.session import HistoryMessage

if TYPE_CHECKING:
    from ai_webgis_agent.repositories import DatasetRepository, UploadRepository

logger = logging.getLogger(__name__)


class DeepSeekConfigurationError(RuntimeError):
    """Raised when DeepSeek API key is not configured."""

    pass


class AgentLoop:
    """True Agent with tool chaining capability."""

    def __init__(
        self,
        dataset_repo: "DatasetRepository",
        uploads: "UploadRepository | None" = None,
        uploaded_dataset_ids: list[str] | None = None,
        settings: RuntimeSettings | None = None,
        last_loaded_dataset_id: str | None = None,
        history: list[HistoryMessage] | None = None,
        stream_callback: Callable[[str, str], None] | None = None,
    ):
        self.dataset_repo = dataset_repo
        self.uploads = uploads
        self.uploaded_dataset_ids = uploaded_dataset_ids or []
        self.settings = settings
        self.last_loaded_dataset_id = last_loaded_dataset_id
        self.history = history or []
        self.tool_executor = ToolExecutor(
            dataset_repo, uploads, uploaded_dataset_ids, settings
        )
        self.stream_callback = stream_callback

    async def run(self, message: str, state: dict | None = None) -> AIAction:
        """Execute agent loop with tool chaining."""
        import time
        timestamp = time.strftime("%H:%M:%S")
        print(f"[{timestamp}] AGENT_LOOP: run called, message={message[:30]}..., history_len={len(self.history)}")

        # 特殊请求：欢迎消息，不调用LLM直接返回
        if message == "__welcome__":
            welcome_content = self._get_welcome_message()
            # If stream_callback provided, emit the welcome message as chunks
            if self.stream_callback:
                run_id = state.get("run_id", "unknown") if state else "unknown"
                message_id = f"msg-{run_id}-welcome"
                # Emit welcome in chunks (by sentences for natural feel)
                chunks = self._split_into_chunks(welcome_content)
                for chunk in chunks:
                    self.stream_callback(message_id, chunk)
            return ChatAIAction(
                type="chat",
                response=welcome_content,
                reason="Initial welcome message for new session",
            )

        # Raise error if API not configured
        if not self.settings or not self.settings.model_configured:
            raise DeepSeekConfigurationError(
                "DeepSeek API key 未配置，请设置 DEEPSEEK_API_KEY 环境变量"
            )

        # Build messages: system + history + user
        messages = [
            {"role": "system", "content": get_agent_system_prompt(self.last_loaded_dataset_id)},
        ]

        # Add conversation history
        for h in self.history:
            if h.role == "user":
                messages.append({"role": "user", "content": h.content})
            else:
                # Assistant message with optional tool summary
                content = h.content
                if h.tool_calls_summary:
                    content += f"\n[执行: {h.tool_calls_summary}]"
                messages.append({"role": "assistant", "content": content})

        # Add current user message
        messages.append({"role": "user", "content": message})

        iteration = 0
        final_action: AIAction | None = None

        while iteration < MAX_ITERATIONS:
            iteration += 1
            logger.info(f"Agent iteration {iteration}")

            # Always use non-streaming call for tool detection
            # Streaming causes issues when LLM outputs text before deciding to call tools
            llm_response = await self._call_llm(messages)

            # Check if LLM wants to call tools
            tool_calls = llm_response.get("tool_calls", [])

            if not tool_calls:
                # No tool calls - pure chat response, can stream if callback provided
                content = llm_response.get("content", "")
                if not content:
                    content = "未能理解您的请求，请更明确地描述。"
                logger.info(f"Chat response (no tools), content length: {len(content)}")

                # Stream the content if callback provided and this is first iteration
                if self.stream_callback and iteration == 1 and content:
                    message_id = f"msg-{state.get('run_id', 'unknown') if state else 'unknown'}-{iteration}"
                    chunks = self._split_into_chunks(content)
                    for chunk in chunks:
                        self.stream_callback(message_id, chunk)

                return ChatAIAction(
                    type="chat",
                    response=content,
                    reason="LLM returned text without tool call",
                )

            # Execute tool calls
            tool_results = await self.tool_executor.execute_batch(tool_calls)

            # Check for direct_action from tool results (bypass execute_map_action)
            transit_failed = False
            for result in tool_results:
                if isinstance(result.result, dict) and result.result.get("transit_unavailable"):
                    transit_failed = True
                    # 直接返回chat，不继续迭代
                    return ChatAIAction(
                        type="chat",
                        response="公交导航功能暂不可用（需要开通高德公交权限）。您需要步行或驾车路线吗？",
                        reason="Transit API权限不足，阻止自动回退",
                    )

            for result in tool_results:
                if isinstance(result.result, dict) and "direct_action" in result.result:
                    direct_action_type = result.result["direct_action"]
                    logger.info(f"Direct action from tool: {direct_action_type}")
                    if direct_action_type == "route_layer":
                        return self._create_route_layer_action(result.result)
                    elif direct_action_type == "poi_search_result":
                        return self._create_poi_search_result_action(result.result)
                    elif direct_action_type == "mark_location":
                        return self._create_mark_location_action(result.result)
                    elif direct_action_type == "chat":
                        return ChatAIAction(
                            type="chat",
                            response=result.result.get("response", ""),
                            reason=result.result.get("reason", ""),
                        )

            # Check if execute_map_action was called
            for result in tool_results:
                if result.name == "execute_map_action" and not result.error:
                    final_action = self._parse_final_action(result.result)
                    if final_action:
                        logger.info(f"Final action: {final_action.type}")
                        return final_action

            # Add assistant message with tool_calls to messages
            # Note: OpenAI format requires tool_calls in the assistant message
            messages.append({
                "role": "assistant",
                "content": None,
                "tool_calls": tool_calls,
            })

            # Add tool results to messages for next iteration
            for result in tool_results:
                content = (
                    json.dumps(result.result)
                    if isinstance(result.result, dict)
                    else str(result.result)
                )
                messages.append({
                    "role": "tool",
                    "tool_call_id": result.tool_call_id,
                    "content": content,
                })

        # Max iterations reached without final action
        logger.warning(f"Max iterations reached ({MAX_ITERATIONS})")
        return UnsupportedAIAction(
            type="unsupported",
            reason="Agent 循环达到最大迭代次数",
            fallback_message="请更明确地描述您的请求",
        )

    async def _call_llm(self, messages: list) -> dict:
        """Call DeepSeek API with tools."""
        url = f"{self.settings.deepseek_base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "model": self.settings.deepseek_model,
            "messages": messages,
            "tools": AGENT_TOOLS,
            "tool_choice": "auto",  # LLM decides whether to call tools
            "temperature": 0.1,
            "max_tokens": 16384,  # Allow large responses for polyline data
        }

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0)) as client:
                response = await client.post(url, headers=headers, json=payload)
                response.raise_for_status()
                data = response.json()

            # Log raw response for debugging
            logger.debug(f"DeepSeek response: {json.dumps(data, ensure_ascii=False)[:500]}")

            choice = data["choices"][0]
            finish_reason = choice.get("finish_reason", "")
            if finish_reason == "length":
                logger.warning(f"DeepSeek response truncated (finish_reason=length)")

            message_obj = choice["message"]
            tool_calls = message_obj.get("tool_calls", [])
            if tool_calls:
                for tc in tool_calls:
                    func = tc.get("function", {})
                    logger.info(
                        f"Tool call: {func.get('name')}, args_len={len(func.get('arguments', '{}'))}"
                    )
                    logger.debug(f"Tool call args: {func.get('arguments', '{}')[:200]}")
            return {
                "content": message_obj.get("content"),
                "tool_calls": tool_calls,
            }
        except httpx.TimeoutException as e:
            import time
            timestamp = time.strftime("%H:%M:%S")
            print(f"[{timestamp}] AGENT_LOOP: DeepSeek API timeout after 60s!")
            logger.error(f"DeepSeek API timeout: {e}")
            raise RuntimeError(f"DeepSeek API 超时: {e}") from e
        except httpx.HTTPStatusError as e:
            logger.error(f"DeepSeek API error: {e.response.status_code}")
            raise RuntimeError(
                f"DeepSeek API 错误: {e.response.status_code}"
            ) from e

    async def _call_llm_streaming(
        self, messages: list, message_id: str
    ) -> AsyncIterator[str]:
        """Call DeepSeek API with streaming, yield text chunks."""
        url = f"{self.settings.deepseek_base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "model": self.settings.deepseek_model,
            "messages": messages,
            "stream": True,
            "temperature": 0.1,
            "max_tokens": 4096,
        }

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0)) as client:
                async with client.stream("POST", url, headers=headers, json=payload) as response:
                    response.raise_for_status()
                    accumulated = ""
                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        if line.startswith("data: "):
                            data = line[6:]
                            if data == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data)
                                delta = chunk.get("choices", [{}])[0].get("delta", {})
                                content = delta.get("content", "")
                                if content:
                                    accumulated += content
                                    # Emit chunk via callback if provided
                                    if self.stream_callback:
                                        self.stream_callback(message_id, content)
                                    yield content
                            except json.JSONDecodeError:
                                continue

            logger.info(f"Streaming completed, total length: {len(accumulated)}")
        except httpx.TimeoutException as e:
            logger.error(f"DeepSeek streaming API timeout: {e}")
            raise RuntimeError(f"DeepSeek API 超时: {e}") from e
        except httpx.HTTPStatusError as e:
            logger.error(f"DeepSeek streaming API error: {e.response.status_code}")
            raise RuntimeError(
                f"DeepSeek API 错误: {e.response.status_code}"
            ) from e

    async def _call_llm_streaming_with_tools(
        self, messages: list, message_id: str
    ) -> dict:
        """Call DeepSeek with streaming + tools, emit text chunks, return tool_calls."""
        url = f"{self.settings.deepseek_base_url.rstrip('/')}/chat/completions"
        headers = {
            "Authorization": f"Bearer {self.settings.deepseek_api_key}",
            "Content-Type": "application/json",
        }

        payload = {
            "model": self.settings.deepseek_model,
            "messages": messages,
            "tools": AGENT_TOOLS,
            "tool_choice": "auto",
            "stream": True,
            "temperature": 0.1,
            "max_tokens": 16384,
        }

        accumulated_content = ""
        tool_calls_data: dict[str, dict] = {}  # tool_call_id -> {name, arguments}

        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(60.0, connect=10.0)) as client:
                async with client.stream("POST", url, headers=headers, json=payload) as response:
                    response.raise_for_status()
                    async for line in response.aiter_lines():
                        if not line:
                            continue
                        if line.startswith("data: "):
                            data = line[6:]
                            if data == "[DONE]":
                                break
                            try:
                                chunk = json.loads(data)
                                delta = chunk.get("choices", [{}])[0].get("delta", {})
                                # Handle content
                                content = delta.get("content", "")
                                if content:
                                    accumulated_content += content
                                    if self.stream_callback:
                                        self.stream_callback(message_id, content)
                                # Handle tool_calls
                                tool_calls_delta = delta.get("tool_calls", [])
                                for tc in tool_calls_delta:
                                    tc_id = tc.get("id")
                                    tc_function = tc.get("function", {})
                                    if tc_id:
                                        if tc_id not in tool_calls_data:
                                            tool_calls_data[tc_id] = {
                                                "id": tc_id,
                                                "type": "function",
                                                "function": {
                                                    "name": tc_function.get("name", ""),
                                                    "arguments": "",
                                                },
                                            }
                                        # Append arguments
                                        if tc_function.get("arguments"):
                                            tool_calls_data[tc_id]["function"]["arguments"] += tc_function.get("arguments", "")
                            except json.JSONDecodeError:
                                continue

            # Build final tool_calls list
            tool_calls_list = list(tool_calls_data.values())
            if tool_calls_list:
                logger.info(f"Streaming detected {len(tool_calls_list)} tool calls")
                for tc in tool_calls_list:
                    logger.info(f"Tool: {tc['function']['name']}, args_len={len(tc['function']['arguments'])}")

            return {
                "content": accumulated_content,
                "tool_calls": tool_calls_list,
            }
        except httpx.TimeoutException as e:
            logger.error(f"DeepSeek streaming with tools timeout: {e}")
            raise RuntimeError(f"DeepSeek API 超时: {e}") from e
        except httpx.HTTPStatusError as e:
            logger.error(f"DeepSeek streaming with tools error: {e.response.status_code}")
            raise RuntimeError(
                f"DeepSeek API 错误: {e.response.status_code}"
            ) from e

    def _parse_final_action(self, args: dict) -> AIAction | None:
        """Parse execute_map_action arguments into AIAction."""
        if not args:
            return None

        action_type = args.get("action_type", "unsupported")

        if action_type == "load_dataset":
            return self._create_load_action(args)
        elif action_type == "buffer_analysis":
            return self._create_buffer_action(args)
        elif action_type == "fit_bounds":
            return self._create_fit_bounds_action(args)
        elif action_type == "clarify":
            return self._create_clarify_action(args)
        elif action_type == "chat":
            return self._create_chat_action(args)
        elif action_type == "poi_search_result":
            return self._create_poi_search_result_action(args)
        elif action_type == "route_layer":
            return self._create_route_layer_action(args)
        elif action_type == "request_location":
            return self._create_request_location_action(args)
        elif action_type == "mark_location":
            return self._create_mark_location_action(args)
        else:
            return self._create_unsupported_action(args)

    def _create_load_action(self, args: dict) -> AIAction:
        """Create LoadDatasetAIAction from args."""
        from ai_webgis_agent.schemas import LoadDatasetAIAction

        return LoadDatasetAIAction(
            type="load_dataset",
            dataset_id=args.get("dataset_id", ""),
            reason=args.get("reason", ""),
        )

    def _create_buffer_action(self, args: dict) -> AIAction:
        """Create BufferAnalysisAIAction from args with validation."""
        distance = args.get("distance_meters", 1000)
        # Clamp distance to valid range
        distance = max(1, min(10000, distance))

        return BufferAnalysisAIAction(
            type="buffer_analysis",
            dataset_id=args.get("dataset_id", ""),
            distance_meters=distance,
            reason=args.get("reason", ""),
        )

    def _create_fit_bounds_action(self, args: dict) -> AIAction:
        """Create FitBoundsAIAction from args."""
        from ai_webgis_agent.schemas import FitBoundsAIAction

        return FitBoundsAIAction(
            type="fit_bounds",
            target=args.get("target", "dataset"),
            dataset_id=args.get("dataset_id"),
            reason=args.get("reason", ""),
        )

    def _create_clarify_action(self, args: dict) -> AIAction:
        """Create ClarifyAIAction from args."""
        from ai_webgis_agent.schemas import ClarifyAIAction

        return ClarifyAIAction(
            type="clarify",
            question=args.get("question", "请选择一个数据集"),
            options=args.get("options", []),
            reason=args.get("reason", ""),
        )

    def _create_chat_action(self, args: dict) -> AIAction:
        """Create ChatAIAction from args."""
        return ChatAIAction(
            type="chat",
            response=args.get("response", ""),
            reason=args.get("reason", ""),
        )

    def _create_unsupported_action(self, args: dict) -> AIAction:
        """Create UnsupportedAIAction from args."""
        return UnsupportedAIAction(
            type="unsupported",
            reason=args.get("reason", ""),
            fallback_message=args.get("fallback_message", "暂不支持此操作"),
        )

    def _create_poi_search_result_action(self, args: dict) -> AIAction:
        """Create POISearchResultAIAction from args."""
        return POISearchResultAIAction(
            type="poi_search_result",
            query=args.get("query", ""),
            location=args.get("location", ""),
            pois=args.get("pois", []),
            total_count=args.get("total_count", 0),
            reason=args.get("reason", ""),
        )

    def _create_route_layer_action(self, args: dict) -> AIAction:
        """Create RouteLayerAIAction from args."""
        return RouteLayerAIAction(
            type="route_layer",
            route_id=args.get("route_id"),
            origin=args.get("origin", {}),
            destination=args.get("destination", {}),
            polyline=args.get("polyline", ""),
            distance=args.get("distance", 0),
            duration=args.get("duration", 0),
            steps=args.get("steps", []),
            mode=args.get("mode", "driving"),
            reason=args.get("reason", ""),
        )

    def _create_request_location_action(self, args: dict) -> AIAction:
        """Create RequestLocationAIAction from args."""
        return RequestLocationAIAction(
            type="request_location",
            reason=args.get("reason", "需要获取您的位置以搜索附近店铺"),
            fallback_prompt=args.get("fallback_prompt", "请告诉我您在哪个城市？"),
        )

    def _create_mark_location_action(self, args: dict) -> AIAction:
        """Create MarkLocationAIAction from args."""
        from ai_webgis_agent.schemas import MarkLocationAIAction

        return MarkLocationAIAction(
            type="mark_location",
            name=args.get("name", "标注点"),
            location=args.get("location", ""),
            description=args.get("description"),
            reason=args.get("reason", ""),
        )

    def _get_welcome_message(self) -> str:
        """Generate welcome message for new session."""
        return """👋 你好！我是 **AI WebGIS Agent**，一个智能地图助手。

我可以帮你完成以下任务：

### 🗺️ 空间分析
- 加载本地数据集（如海淀区边界、学校POI）
- 生成缓冲区分析（如"为学校POI生成1000米缓冲区"）

### 🍜 生活服务
- 搜索附近的餐厅、咖啡厅、超市等POI
- 基于高德地图实时数据，提供评分、人均消费等信息

### 🚗 路线导航
- 规划驾车/步行路线（公交暂不可用）
- 显示路线详情和导航步骤

### 📁 数据上传
- 上传 GeoJSON 文件进行分析和可视化

**试试对我说：**
- "加载海淀区边界"
- "搜索附近的火锅店"
- "从天府广场步行到春熙路"
- "上传一个GeoJSON文件"

有什么想做的吗？"""

    def _split_into_chunks(self, content: str, chunk_size: int = 20) -> list[str]:
        """Split content into chunks for streaming."""
        # Split by words/sentences for natural streaming feel
        import re
        # Split by Chinese characters and words
        chunks = []
        current_chunk = ""
        # Split by sentence-ending punctuation or newlines
        parts = re.split(r'([。\n])', content)
        for i, part in enumerate(parts):
            if part in ('。', '\n'):
                current_chunk += part
                if current_chunk:
                    chunks.append(current_chunk)
                    current_chunk = ""
            elif len(current_chunk) + len(part) >= chunk_size:
                if current_chunk:
                    chunks.append(current_chunk)
                current_chunk = part
            else:
                current_chunk += part
        if current_chunk:
            chunks.append(current_chunk)
        return chunks