"""Agent prompts."""

from .planner import (
    PLANNER_SYSTEM_PROMPT,
)
from .manager import (
    MANAGER_SYSTEM_PROMPT,
    build_manager_input_from_plan,
)
from .amap import (
    AMAP_SYSTEM_PROMPT,
    get_amap_geocode_instruction,
    get_amap_poi_search_instruction,
    get_amap_route_instruction,
)
from .coder import (
    CODER_SYSTEM_PROMPT,
    get_coder_buffer_analysis_prompt,
    get_coder_custom_analysis_prompt,
)
from .executor import (
    EXECUTOR_SYSTEM_PROMPT,
    build_executor_message,
)
from .reviewer import (
    REVIEWER_SYSTEM_PROMPT,
    get_reviewer_amap_prompt,
    get_reviewer_coder_prompt,
    review_amap_result,
    review_coder_result,
)

__all__ = [
    "PLANNER_SYSTEM_PROMPT",
    "MANAGER_SYSTEM_PROMPT",
    "build_manager_input_from_plan",
    "AMAP_SYSTEM_PROMPT",
    "get_amap_geocode_instruction",
    "get_amap_poi_search_instruction",
    "get_amap_route_instruction",
    "CODER_SYSTEM_PROMPT",
    "get_coder_buffer_analysis_prompt",
    "get_coder_custom_analysis_prompt",
    "EXECUTOR_SYSTEM_PROMPT",
    "build_executor_message",
    "REVIEWER_SYSTEM_PROMPT",
    "get_reviewer_amap_prompt",
    "get_reviewer_coder_prompt",
    "review_amap_result",
    "review_coder_result",
]