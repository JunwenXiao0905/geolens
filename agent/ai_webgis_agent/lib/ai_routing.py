"""AI-driven routing service."""

import logging
from dataclasses import dataclass
from difflib import get_close_matches
from typing import TYPE_CHECKING, Literal

from ai_webgis_agent.core import RuntimeSettings
from ai_webgis_agent.modules.llm import (
    AIRoutingError,
    call_deepseek_routing,
    format_datasets_for_prompt,
    format_uploaded_datasets_for_prompt,
)
from ai_webgis_agent.schemas import (
    AIAction,
    BufferAnalysisAIAction,
    ChatAIAction,
    LoadDatasetAIAction,
    UnsupportedAIAction,
)

if TYPE_CHECKING:
    from ai_webgis_agent.repositories import DatasetMetadata, DatasetRepository, UploadRepository
    from ai_webgis_agent.lib.selection import ToolSelection


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AIRoutingResult:
    """Result of AI routing decision."""
    action: AIAction
    confidence: Literal["ai_high", "ai_low", "fallback"]
    candidates: list["DatasetMetadata"]
    error: str | None = None


def extract_search_query(message: str) -> str:
    """Extract search keywords from user message."""
    # Remove common operation keywords but preserve dataset name keywords
    for keyword in ["加载", "显示", "查看", "打开", "渲染", "缩放", "定位", "聚焦", "做", "生成", "给我", "帮我", "我要"]:
        message = message.replace(keyword, "")
    # Remove distance patterns but preserve the dataset context
    import re
    message = re.sub(r"\d+(?:\.\d+)?\s*(公里|千米|km|米|m)\s*缓冲区", "", message)
    message = re.sub(r"缓冲区", "", message)
    message = re.sub(r"周围", "", message)
    message = re.sub(r"附近", "", message)
    return message.strip()


async def ai_route(
    message: str,
    dataset_repo: "DatasetRepository",
    uploads: "UploadRepository | None" = None,
    uploaded_dataset_ids: list[str] | None = None,
    settings: RuntimeSettings | None = None,
) -> AIRoutingResult:
    """AI-driven routing decision.

    Flow:
    1. Search database for candidate datasets
    2. Build prompt with dataset context
    3. Call LLM for decision
    4. Validate action
    5. Fallback to select_tool_async if LLM fails
    """

    # Step 1: Search database for candidates
    search_query = extract_search_query(message)
    candidates: list["DatasetMetadata"] = []

    try:
        if len(search_query) >= 2:
            # Handle both sync and async search methods
            import asyncio
            search_result = dataset_repo.search(search_query)
            if asyncio.iscoroutine(search_result):
                candidates = await search_result
            else:
                candidates = search_result
            logger.info(f"Found {len(candidates)} candidates for query '{search_query}'")
    except Exception as e:
        logger.warning(f"Dataset search failed: {e}")

    # Step 2: Build dataset context
    available_datasets = format_datasets_for_prompt(candidates)

    uploaded_datasets = None
    if uploads and uploaded_dataset_ids:
        uploaded_datasets_raw = []
        for ds_id in uploaded_dataset_ids:
            try:
                ds = uploads.get(ds_id)
                # Handle async UploadRepository
                import asyncio
                if asyncio.iscoroutine(ds):
                    ds = await ds
                uploaded_datasets_raw.append(ds)
            except Exception as e:
                logger.warning(f"Failed to get uploaded dataset {ds_id}: {e}")
        uploaded_datasets = format_uploaded_datasets_for_prompt(uploaded_datasets_raw)

    # Step 3: Call LLM for decision
    if settings and settings.model_configured:
        try:
            action = await call_deepseek_routing(
                message=message,
                available_datasets=available_datasets,
                uploaded_datasets=uploaded_datasets,
                settings=settings,
            )

            # Step 4: Validate action
            action = validate_ai_action(action, candidates, uploaded_dataset_ids)

            confidence = "ai_high" if len(candidates) == 1 else "ai_low"

            return AIRoutingResult(
                action=action,
                confidence=confidence,
                candidates=candidates,
            )

        except (AIRoutingError, Exception) as e:
            logger.error(f"AI routing failed: {e}")
            # Fallback to select_tool_async
            return await fallback_routing(
                message=message,
                dataset_repo=dataset_repo,
                uploads=uploads,
                uploaded_dataset_ids=uploaded_dataset_ids,
                candidates=candidates,
                error=str(e),
            )

    # Settings not configured, use fallback
    return await fallback_routing(
        message=message,
        dataset_repo=dataset_repo,
        uploads=uploads,
        uploaded_dataset_ids=uploaded_dataset_ids,
        candidates=candidates,
        error="DeepSeek API key not configured",
    )


def validate_ai_action(
    action: AIAction,
    candidates: list["DatasetMetadata"],
    uploaded_dataset_ids: list[str] | None = None,
) -> AIAction:
    """Validate LLM-returned action."""

    if action.type in ("load_dataset", "buffer_analysis"):
        # Validate dataset_id exists
        dataset_id = action.dataset_id

        # Check in candidates
        valid_ids = {ds.id for ds in candidates}

        # Check in uploaded datasets
        if uploaded_dataset_ids:
            valid_ids.update(uploaded_dataset_ids)

        if dataset_id not in valid_ids:
            # Try fuzzy match
            all_names = {ds.name.lower(): ds.id for ds in candidates}
            if uploaded_dataset_ids:
                # Can't fuzzy match uploaded datasets without names
                pass

            matches = get_close_matches(dataset_id.lower(), all_names.keys(), n=1, cutoff=0.6)
            if matches:
                matched_id = all_names[matches[0]]
                logger.info(f"Fuzzy matched '{dataset_id}' to '{matched_id}'")
                if action.type == "load_dataset":
                    return LoadDatasetAIAction(
                        type="load_dataset",
                        dataset_id=matched_id,
                        reason=f"Fuzzy matched from '{dataset_id}'",
                    )
                elif action.type == "buffer_analysis":
                    return BufferAnalysisAIAction(
                        type="buffer_analysis",
                        dataset_id=matched_id,
                        distance_meters=action.distance_meters,
                        reason=f"Fuzzy matched from '{dataset_id}'",
                    )

            # No match found
            logger.warning(f"Invalid dataset_id '{dataset_id}' not in valid list: {valid_ids}")
            return UnsupportedAIAction(
                type="unsupported",
                reason=f"LLM 选择的数据集 '{dataset_id}' 不在可用列表中",
                fallback_message="请明确指定要操作的数据集名称",
            )

    if action.type == "buffer_analysis":
        # Validate buffer distance
        if action.distance_meters <= 0 or action.distance_meters > 10000:
            return UnsupportedAIAction(
                type="unsupported",
                reason=f"缓冲距离 {action.distance_meters} 超出有效范围",
                fallback_message="缓冲距离应在 1-10000 米之间",
            )

        # Validate dataset is point type (for buffer analysis)
        if candidates:
            target_ds = next((ds for ds in candidates if ds.id == action.dataset_id), None)
            if target_ds and target_ds.geometry_type != "point":
                return UnsupportedAIAction(
                    type="unsupported",
                    reason=f"数据集 {action.dataset_id} 不是点要素类型，不支持缓冲区分析",
                    fallback_message="缓冲区分析仅支持点要素数据集",
                )

    return action


async def fallback_routing(
    message: str,
    dataset_repo: "DatasetRepository",
    uploads: "UploadRepository | None",
    uploaded_dataset_ids: list[str] | None,
    candidates: list["DatasetMetadata"],
    error: str | None = None,
) -> AIRoutingResult:
    """Fallback to select_tool_async when LLM fails."""

    from ai_webgis_agent.lib.selection import select_tool_async, ToolSelection

    try:
        selection = await select_tool_async(
            message=message,
            dataset_repo=dataset_repo,
            uploaded_dataset_ids=uploaded_dataset_ids,
            uploads=uploads,
        )

        action = convert_selection_to_action(selection)

        return AIRoutingResult(
            action=action,
            confidence="fallback",
            candidates=candidates,
            error=error,
        )

    except Exception as e:
        logger.error(f"Fallback routing also failed: {e}")
        return AIRoutingResult(
            action=ChatAIAction(
                type="chat",
                response="路由决策失败，请稍后重试。",
                reason=f"Both AI and fallback failed: {e}",
            ),
            confidence="fallback",
            candidates=candidates,
            error=f"{error}; fallback: {e}",
        )


def convert_selection_to_action(selection: "ToolSelection") -> AIAction:
    """Convert ToolSelection to AIAction for fallback."""
    if selection.kind == "load_dataset":
        return LoadDatasetAIAction(
            type="load_dataset",
            dataset_id=selection.dataset_id or "",
            reason=selection.reason,
        )
    elif selection.kind == "buffer_dataset":
        return BufferAnalysisAIAction(
            type="buffer_analysis",
            dataset_id=selection.dataset_id or "",
            distance_meters=selection.distance_meters or 1000,
            reason=selection.reason,
        )
    elif selection.kind == "chat":
        return ChatAIAction(
            type="chat",
            response="",  # Will be filled by chat_node
            reason=selection.reason,
        )
    else:  # unsupported
        return UnsupportedAIAction(
            type="unsupported",
            reason=selection.reason,
            fallback_message="暂不支持此操作",
        )