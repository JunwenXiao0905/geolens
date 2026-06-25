# Backward compatibility - imports from lib/selection
from ai_webgis_agent.lib.selection import (
    SelectionKind,
    SelectionConfidence,
    ToolSelection,
    DEFAULT_BUFFER_DISTANCE_METERS,
    MAX_BUFFER_DISTANCE_METERS,
    select_tool,
    get_selected_dataset,
    parse_buffer_distance,
)

__all__ = [
    "SelectionKind",
    "SelectionConfidence",
    "ToolSelection",
    "DEFAULT_BUFFER_DISTANCE_METERS",
    "MAX_BUFFER_DISTANCE_METERS",
    "select_tool",
    "get_selected_dataset",
    "parse_buffer_distance",
]