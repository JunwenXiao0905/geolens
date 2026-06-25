"""Library utilities for AI WebGIS Agent.

Note: ai_routing is not imported here to avoid circular imports.
Import directly from ai_webgis_agent.lib.ai_routing if needed.
"""

from .geometry_utils import (
    GeometryValidationError,
    UploadedGeometryType,
    compute_feature_bounds,
    detect_geometry_category,
)
from .selection import (
    DEFAULT_BUFFER_DISTANCE_METERS,
    MAX_BUFFER_DISTANCE_METERS,
    SelectionConfidence,
    SelectionKind,
    ToolSelection,
    get_selected_dataset,
    get_selected_dataset_async,
    parse_buffer_distance,
    select_tool,
    select_tool_async,
)
from .sse_format import event_to_dict, event_to_sse

__all__ = [
    # sse
    "event_to_dict",
    "event_to_sse",
    # geometry
    "UploadedGeometryType",
    "GeometryValidationError",
    "detect_geometry_category",
    "compute_feature_bounds",
    # selection
    "SelectionKind",
    "SelectionConfidence",
    "ToolSelection",
    "DEFAULT_BUFFER_DISTANCE_METERS",
    "MAX_BUFFER_DISTANCE_METERS",
    "select_tool",
    "select_tool_async",
    "get_selected_dataset",
    "get_selected_dataset_async",
    "parse_buffer_distance",
]