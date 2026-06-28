"""LangChain tools for different agents."""

from .data_tools import (
    search_datasets,
    get_dataset,
    get_uploaded_datasets,
    get_all_datasets,
    DATA_TOOLS,
)
# Backward compat: re-export workflow action builders
from ai_webgis_agent.modules.workflow.tools import (
    create_load_dataset_action,
    create_fit_dataset_bounds_action,
    create_load_buffer_result_action,
    create_fit_buffer_bounds_action,
    create_buffer_summary_action,
)

# All tools combined
ALL_TOOLS = DATA_TOOLS

__all__ = [
    # Data tools
    "search_datasets",
    "get_dataset",
    "get_uploaded_datasets",
    "get_all_datasets",
    "DATA_TOOLS",
    # Combined
    "ALL_TOOLS",
    # Backward compat: workflow action builders
    "create_load_dataset_action",
    "create_fit_dataset_bounds_action",
    "create_load_buffer_result_action",
    "create_fit_buffer_bounds_action",
    "create_buffer_summary_action",
]
