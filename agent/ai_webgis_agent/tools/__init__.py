"""LangChain tools for different agents."""

from .amap_tools import (
    geocode,
    poi_search,
    route_planning,
    AMAP_TOOLS,
)
from .data_tools import (
    search_datasets,
    get_dataset,
    get_uploaded_datasets,
    get_all_datasets,
    DATA_TOOLS,
)
from .code_tools import (
    write_file,
    read_file,
    execute_python,
    glob_files,
    create_output_dir,
    check_file_exists,
    CODE_TOOLS,
)
from .executor_tools import (
    emit_message,
    emit_map_action,
    emit_tool_start,
    emit_tool_result,
    emit_done,
    emit_error,
    EXECUTOR_TOOLS,
)
from .reviewer_tools import (
    check_file_exists as reviewer_check_file_exists,
    check_geojson_valid,
    list_output_files,
    validate_result_format,
    REVIEWER_TOOLS,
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
ALL_TOOLS = AMAP_TOOLS + DATA_TOOLS + CODE_TOOLS + EXECUTOR_TOOLS + REVIEWER_TOOLS

__all__ = [
    # Amap tools
    "geocode",
    "poi_search",
    "route_planning",
    "AMAP_TOOLS",
    # Data tools
    "search_datasets",
    "get_dataset",
    "get_uploaded_datasets",
    "get_all_datasets",
    "DATA_TOOLS",
    # Code tools
    "write_file",
    "read_file",
    "execute_python",
    "glob_files",
    "create_output_dir",
    "check_file_exists",
    "CODE_TOOLS",
    # Executor tools
    "emit_message",
    "emit_map_action",
    "emit_tool_start",
    "emit_tool_result",
    "emit_done",
    "emit_error",
    "EXECUTOR_TOOLS",
    # Reviewer tools
    "reviewer_check_file_exists",
    "check_geojson_valid",
    "list_output_files",
    "validate_result_format",
    "REVIEWER_TOOLS",
    # Combined
    "ALL_TOOLS",
    # Backward compat: workflow action builders
    "create_load_dataset_action",
    "create_fit_dataset_bounds_action",
    "create_load_buffer_result_action",
    "create_fit_buffer_bounds_action",
    "create_buffer_summary_action",
]