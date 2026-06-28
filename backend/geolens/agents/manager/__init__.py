"""ManagerAgent package: agent + prompts (co-located)."""

from .agent import (
    manager_node,
    manager_router,
    build_executor_input,
    ManagerRouteOutput,
    MAX_REVISIONS,
)

__all__ = [
    "manager_node",
    "manager_router",
    "build_executor_input",
    "ManagerRouteOutput",
    "MAX_REVISIONS",
]
