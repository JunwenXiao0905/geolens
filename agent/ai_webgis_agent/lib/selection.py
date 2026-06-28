import asyncio
from dataclasses import dataclass
import re
from typing import Literal, TYPE_CHECKING

if TYPE_CHECKING:
    from ai_webgis_agent.repositories import UploadedDatasetMetadata, UploadRepository, DatasetRepository, DatasetMetadata
    from ai_webgis_agent.implementations import UploadValidationError

SelectionKind = Literal["load_dataset", "buffer_dataset", "chat", "unsupported"]
SelectionConfidence = Literal["deterministic", "model"]

DEFAULT_BUFFER_DISTANCE_METERS = 1000
MAX_BUFFER_DISTANCE_METERS = 10_000


@dataclass(frozen=True)
class ToolSelection:
    kind: SelectionKind
    reason: str
    confidence: SelectionConfidence = "deterministic"
    dataset_id: str | None = None
    distance_meters: float | None = None


_DATASET_REQUEST_KEYWORDS = (
    "加载",
    "显示",
    "查看",
    "打开",
    "渲染",
    "图层",
    "边界",
    "学校",
    "poi",
    "school",
    "load",
    "show",
    "display",
    "view",
    "render",
)

_BUFFER_KEYWORDS = (
    "缓冲",
    "缓冲区",
    "buffer",
)
_UPLOADED_DATASET_KEYWORDS = (
    "上传数据",
    "上传的图层",
    "上传图层",
    "uploadeddata",
    "uploadedgeojson",
    "uploadedlayer",
)

_DISTANCE_PATTERN = re.compile(r"(?<![-\d.])(\d+(?:\.\d+)?)\s*(公里|千米|km|米|m)", re.IGNORECASE)


def normalize_text(text: str) -> str:
    return re.sub(r"[\s\W_]+", "", text.lower())


def _dataset_aliases(dataset: "DatasetMetadata") -> tuple[str, ...]:
    aliases = {normalize_text(dataset.id), normalize_text(dataset.name)}
    aliases.update(normalize_text(alias) for alias in dataset.aliases)
    return tuple(alias for alias in aliases if alias)


def _matches_dataset(normalized_message: str, dataset: "DatasetMetadata") -> bool:
    aliases = sorted(_dataset_aliases(dataset), key=len, reverse=True)
    return any(alias and alias in normalized_message for alias in aliases)


def _looks_like_dataset_request(normalized_message: str) -> bool:
    return any(keyword in normalized_message for keyword in _DATASET_REQUEST_KEYWORDS)


def _looks_like_buffer_request(normalized_message: str) -> bool:
    return any(keyword in normalized_message for keyword in _BUFFER_KEYWORDS)


def _looks_like_uploaded_dataset_reference(normalized_message: str) -> bool:
    return any(keyword in normalized_message for keyword in _UPLOADED_DATASET_KEYWORDS)


def parse_buffer_distance(message: str) -> float:
    if re.search(r"(?<!\d)-\s*\d", message):
        raise ValueError("缓冲距离不能为负数")

    matches = list(_DISTANCE_PATTERN.finditer(message))
    if not matches:
        if re.search(r"(?:\d|[一二两三四五六七八九十百千万]+)\s*(?:米|公里|千米|km|m)", message, re.IGNORECASE):
            raise ValueError("仅支持阿拉伯数字形式的缓冲距离")
        return DEFAULT_BUFFER_DISTANCE_METERS

    value = float(matches[0].group(1))
    unit = matches[0].group(2).lower()
    if unit in ("公里", "千米", "km"):
        value *= 1000

    if value <= 0:
        raise ValueError("缓冲距离必须大于 0 米")
    if value > MAX_BUFFER_DISTANCE_METERS:
        raise ValueError(f"缓冲距离不能超过 {MAX_BUFFER_DISTANCE_METERS:g} 米")
    return value


def select_tool(
    message: str,
    uploaded_dataset_ids: list[str] | None = None,
    uploads: "UploadRepository | None" = None,
) -> ToolSelection:
    """Synchronous tool selection using static catalog (backward compatible)."""
    # Lazy import to avoid circular dependency
    from ai_webgis_agent.implementations.dataset_access import DATASET_CATALOG

    normalized_message = normalize_text(message)
    is_buffer_request = _looks_like_buffer_request(normalized_message)
    candidates = [dataset for dataset in DATASET_CATALOG.values() if _matches_dataset(normalized_message, dataset)]
    uploaded_dataset_ids = uploaded_dataset_ids or []

    if len(candidates) == 1:
        dataset = candidates[0]
        if is_buffer_request:
            if dataset.id != "haidian_school_poi":
                return ToolSelection(
                    kind="unsupported",
                    dataset_id=dataset.id,
                    reason=f"dataset does not support buffer analysis: {dataset.id}",
                )
            try:
                distance_meters = parse_buffer_distance(message)
            except ValueError as exc:
                return ToolSelection(
                    kind="unsupported",
                    dataset_id=dataset.id,
                    reason=f"unsupported buffer distance: {exc}",
                )
            return ToolSelection(
                kind="buffer_dataset",
                dataset_id=dataset.id,
                distance_meters=distance_meters,
                reason=f"matched buffer request for {dataset.id}",
            )
        return ToolSelection(
            kind="load_dataset",
            dataset_id=dataset.id,
            reason=f"matched catalog alias for {dataset.id}",
        )

    if _looks_like_uploaded_dataset_reference(normalized_message) and uploads:
        if len(uploaded_dataset_ids) == 1:
            dataset_id = uploaded_dataset_ids[0]
            if is_buffer_request:
                try:
                    distance_meters = parse_buffer_distance(message)
                except ValueError as exc:
                    return ToolSelection(
                        kind="unsupported",
                        dataset_id=dataset_id,
                        reason=f"unsupported buffer distance: {exc}",
                    )
                return ToolSelection(
                    kind="buffer_dataset",
                    dataset_id=dataset_id,
                    distance_meters=distance_meters,
                    reason=f"matched uploaded dataset buffer request for {dataset_id}",
                )
            return ToolSelection(
                kind="load_dataset",
                dataset_id=dataset_id,
                reason=f"matched uploaded dataset request for {dataset_id}",
            )
        if len(uploaded_dataset_ids) > 1:
            return ToolSelection(
                kind="unsupported",
                reason="ambiguous uploaded dataset request matched multiple active uploads",
            )

    if len(candidates) > 1:
        matched_ids = ", ".join(dataset.id for dataset in candidates)
        return ToolSelection(
            kind="unsupported",
            reason=f"ambiguous catalog request matched multiple datasets: {matched_ids}",
        )

    if is_buffer_request:
        return ToolSelection(
            kind="unsupported",
            reason="buffer request did not match any supported trusted catalog dataset",
        )

    if _looks_like_dataset_request(normalized_message):
        return ToolSelection(
            kind="unsupported",
            reason="dataset-related request did not match any trusted catalog entry",
        )

    return ToolSelection(kind="chat", reason="no dataset selection requested")


async def select_tool_async(
    message: str,
    dataset_repo: "DatasetRepository",
    uploaded_dataset_ids: list[str] | None = None,
    uploads: "UploadRepository | None" = None,
) -> ToolSelection:
    """Async tool selection using database search."""
    import logging
    import psycopg

    normalized_message = normalize_text(message)
    is_buffer_request = _looks_like_buffer_request(normalized_message)
    uploaded_dataset_ids = uploaded_dataset_ids or []

    # Search database for matching datasets
    candidates = []
    try:
        # Extract potential dataset name from message
        search_query = message.replace("加载", "").replace("显示", "").replace("查看", "").replace("打开", "").strip()
        if len(search_query) >= 2:
            # Handle both sync and async search methods
            search_result = dataset_repo.search(search_query)
            if asyncio.iscoroutine(search_result):
                candidates = await search_result
            else:
                candidates = search_result
    except (psycopg.OperationalError, psycopg.ProgrammingError) as e:
        # Database connection/query error - log and fallback to static catalog
        logging.getLogger(__name__).warning(
            f"Database search failed, falling back to static catalog: {e}"
        )
        from ai_webgis_agent.implementations.dataset_access import DATASET_CATALOG
        candidates = [dataset for dataset in DATASET_CATALOG.values() if _matches_dataset(normalized_message, dataset)]
    except Exception as e:
        # Unexpected error - log and continue with empty candidates
        logging.getLogger(__name__).error(
            f"Unexpected error during dataset search: {e}"
        )

    # If database search didn't find candidates, fallback to static catalog matching
    if not candidates and is_buffer_request:
        from ai_webgis_agent.implementations.dataset_access import DATASET_CATALOG
        candidates = [dataset for dataset in DATASET_CATALOG.values() if _matches_dataset(normalized_message, dataset)]

    if len(candidates) == 1:
        dataset = candidates[0]
        if is_buffer_request:
            if dataset.geometry_type != "point":
                return ToolSelection(
                    kind="unsupported",
                    dataset_id=dataset.id,
                    reason=f"dataset does not support buffer analysis: {dataset.id}",
                )
            try:
                distance_meters = parse_buffer_distance(message)
            except ValueError as exc:
                return ToolSelection(
                    kind="unsupported",
                    dataset_id=dataset.id,
                    reason=f"unsupported buffer distance: {exc}",
                )
            return ToolSelection(
                kind="buffer_dataset",
                dataset_id=dataset.id,
                distance_meters=distance_meters,
                reason=f"matched buffer request for {dataset.id}",
            )
        return ToolSelection(
            kind="load_dataset",
            dataset_id=dataset.id,
            reason=f"matched database search for {dataset.id}",
        )

    if _looks_like_uploaded_dataset_reference(normalized_message) and uploads:
        if len(uploaded_dataset_ids) == 1:
            dataset_id = uploaded_dataset_ids[0]
            if is_buffer_request:
                try:
                    distance_meters = parse_buffer_distance(message)
                except ValueError as exc:
                    return ToolSelection(
                        kind="unsupported",
                        dataset_id=dataset_id,
                        reason=f"unsupported buffer distance: {exc}",
                    )
                return ToolSelection(
                    kind="buffer_dataset",
                    dataset_id=dataset_id,
                    distance_meters=distance_meters,
                    reason=f"matched uploaded dataset buffer request for {dataset_id}",
                )
            return ToolSelection(
                kind="load_dataset",
                dataset_id=dataset_id,
                reason=f"matched uploaded dataset request for {dataset_id}",
            )
        if len(uploaded_dataset_ids) > 1:
            return ToolSelection(
                kind="unsupported",
                reason="ambiguous uploaded dataset request matched multiple active uploads",
            )

    if len(candidates) > 1:
        matched_ids = ", ".join(dataset.id for dataset in candidates)
        return ToolSelection(
            kind="unsupported",
            reason=f"ambiguous database search matched multiple datasets: {matched_ids}",
        )

    if is_buffer_request:
        return ToolSelection(
            kind="unsupported",
            reason="buffer request did not match any supported dataset",
        )

    if _looks_like_dataset_request(normalized_message):
        return ToolSelection(
            kind="unsupported",
            reason="dataset-related request did not match any dataset",
        )

    return ToolSelection(kind="chat", reason="no dataset selection requested")


def get_selected_dataset(
    selection: ToolSelection,
    uploads: "UploadRepository | None" = None,
) -> "DatasetMetadata | UploadedDatasetMetadata":
    """Get dataset metadata from selection (synchronous, uses static catalog)."""
    # Lazy imports to avoid circular dependency
    from ai_webgis_agent.implementations.dataset_access import get_dataset
    from ai_webgis_agent.implementations import UploadValidationError

    if selection.kind not in ("load_dataset", "buffer_dataset") or not selection.dataset_id:
        raise ValueError("selection does not reference a dataset")
    try:
        return get_dataset(selection.dataset_id)
    except Exception:
        if not uploads:
            raise
        try:
            return uploads.get(selection.dataset_id)
        except UploadValidationError:
            raise


async def get_selected_dataset_async(
    selection: ToolSelection,
    dataset_repo: "DatasetRepository",
    uploads: "UploadRepository | None" = None,
) -> "DatasetMetadata | UploadedDatasetMetadata":
    """Get dataset metadata from selection (async, uses database)."""
    import asyncio
    from ai_webgis_agent.implementations import UploadValidationError, DatasetCatalogError

    if selection.kind not in ("load_dataset", "buffer_dataset") or not selection.dataset_id:
        raise ValueError("selection does not reference a dataset")

    dataset_id = selection.dataset_id

    # Try to get from database first
    try:
        # Handle both sync and async get methods
        get_result = dataset_repo.get(dataset_id)
        if asyncio.iscoroutine(get_result):
            return await get_result
        return get_result
    except DatasetCatalogError:
        pass  # Not in database, try upload repository

    # Fallback to upload repository for uploaded datasets
    if uploads:
        result = uploads.get(dataset_id)
        # Handle both sync (InMemory) and async (PostGIS) upload repositories
        if asyncio.iscoroutine(result):
            return await result
        return result

    raise ValueError(f"无法找到数据集：{dataset_id}")
