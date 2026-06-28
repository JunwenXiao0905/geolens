"""Map-action factories: build frontend map actions (load/fit) from datasets."""

from .factory import create_fit_dataset_bounds_action, create_load_dataset_action

__all__ = ["create_load_dataset_action", "create_fit_dataset_bounds_action"]
