"""Module-level dataset access helpers: catalog + get_dataset + validate_dataset_file.

Backs the static dataset catalog (StaticDatasetRepository) with an inventory
fallback for generated/uploaded datasets. Relocated from the package-root
datasets.py shim.
"""

from geolens.implementations import (
    DatasetInventoryError,
    JsonDatasetInventoryRepository,
    StaticDatasetRepository,
    DatasetCatalogError,
    DatasetValidationError,
)
from geolens.repositories import DatasetMetadata

from geolens.lib.paths import backend_root

REPO_ROOT = backend_root()

_repo = StaticDatasetRepository()
DATASET_CATALOG = _repo.catalog


def get_dataset(dataset_id: str) -> DatasetMetadata:
    try:
        return _repo.get(dataset_id)
    except DatasetCatalogError:
        inventory = JsonDatasetInventoryRepository(REPO_ROOT)
        try:
            return inventory.get_dataset_metadata(dataset_id)
        except DatasetInventoryError as exc:
            raise DatasetCatalogError(f"未知数据集：{dataset_id}") from exc


def validate_dataset_file(dataset: DatasetMetadata) -> None:
    _repo.validate_file(dataset)
