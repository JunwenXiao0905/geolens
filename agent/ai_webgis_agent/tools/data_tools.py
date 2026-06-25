"""Data query tools for LangChain agents."""

from langchain_core.tools import tool

from ai_webgis_agent.repositories import DatasetRepository, UploadRepository
from ai_webgis_agent.dependencies import (
    get_dataset_inventory_repository,
    get_dataset_repository,
    get_upload_repository,
)


def _sync_inventory():
    dataset_repo = get_dataset_repository()
    upload_repo = get_upload_repository()
    inventory = get_dataset_inventory_repository()
    inventory.ensure_layout()
    inventory.upsert_static_datasets(dataset_repo.list())
    inventory.upsert_uploaded_datasets(upload_repo.list())
    return inventory


def _entry_to_tool_dict(entry) -> dict:
    result = {
        "id": entry.id,
        "layer_id": entry.layer_id,
        "name": entry.name,
        "description": entry.description,
        "geometry_type": entry.geometry_type,
        "source_url": entry.source_url,
        "source_type": entry.source_type,
        "type": entry.source_type,
        "aliases": list(entry.aliases),
    }
    if entry.bounds:
        result["bounds"] = entry.bounds.model_dump()
    if entry.style:
        result["style"] = entry.style.model_dump()
    if entry.feature_count is not None:
        result["feature_count"] = entry.feature_count
    if entry.provenance:
        result["provenance"] = entry.provenance
    return result


@tool
def search_datasets(query: str) -> list[dict]:
    """搜索数据集，返回匹配的数据集列表.

    Args:
        query: 搜索关键词，可以是数据集名称或别名

    Returns:
        数据集列表，每个包含 id, name, geometry_type, source_url
    """
    inventory = _sync_inventory()
    return [_entry_to_tool_dict(entry) for entry in inventory.search(query)]


@tool
def get_dataset(dataset_id: str) -> dict | None:
    """获取数据集详情.

    Args:
        dataset_id: 数据集ID，如 "haidian_boundary" 或 "uploaded_xxx"

    Returns:
        数据集详情，包含 id, name, geometry_type, bounds, fields 等
    """
    inventory = _sync_inventory()
    try:
        return _entry_to_tool_dict(inventory.get(dataset_id))
    except ValueError:
        return None


@tool
def get_uploaded_datasets() -> list[dict]:
    """获取用户上传的数据集列表.

    Returns:
        上传数据集列表，每个包含 id, name, feature_count
    """
    upload_repo = get_upload_repository()

    datasets = upload_repo.list()
    return [
        {
            "id": ds.dataset_id,
            "name": ds.name,
            "geometry_type": ds.geometry_type,
            "feature_count": ds.feature_count,
            "uploaded_at": ds.uploaded_at,
        }
        for ds in datasets
    ]


@tool
def get_all_datasets() -> list[dict]:
    """获取所有可用数据集（预置 + 用户上传）.

    Returns:
        所有数据集列表
    """
    inventory = _sync_inventory()
    return [_entry_to_tool_dict(entry) for entry in inventory.list()]


# Tool list for agent creation
DATA_TOOLS = [search_datasets, get_dataset, get_uploaded_datasets, get_all_datasets]
