# Backward compatibility - imports from implementations/in_memory_upload_repository
import os
from pathlib import Path

from ai_webgis_agent.repositories import UploadedDatasetMetadata
from ai_webgis_agent.implementations import InMemoryUploadRepository, UploadValidationError

from ai_webgis_agent.lib.paths import backend_root

_REPO_ROOT = backend_root()


class UploadedDatasetRegistry(InMemoryUploadRepository):
    """Backward compatibility wrapper that auto-detects repo_root."""

    def __init__(self, repo_root: Path | None = None) -> None:
        super().__init__(repo_root or _REPO_ROOT)


__all__ = ["UploadedDatasetRegistry", "UploadedDatasetMetadata", "UploadValidationError", "InMemoryUploadRepository"]