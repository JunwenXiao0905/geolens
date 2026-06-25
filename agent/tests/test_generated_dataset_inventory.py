import json
import shutil
from pathlib import Path
from typing import Any

from ai_webgis_agent.implementations import JsonDatasetInventoryRepository
from ai_webgis_agent.datasets import get_dataset
from ai_webgis_agent.modules import poi_materialization
from ai_webgis_agent.tools import data_tools


class EmptyDatasetRepository:
    def list(self) -> list:
        return []


class StaticDatasetRepositoryFixture:
    def __init__(self, datasets: list) -> None:
        self.datasets = datasets

    def list(self) -> list:
        return self.datasets


class EmptyUploadRepository:
    def list(self) -> list:
        return []


def _materialize_poi(tmp_path, monkeypatch) -> tuple[dict, JsonDatasetInventoryRepository]:
    generated_dir = tmp_path / "public" / "data" / "ai-webgis-agent" / "generated"
    monkeypatch.setattr(poi_materialization, "GENERATED_DATA_DIR", generated_dir)
    monkeypatch.setattr(poi_materialization, "GENERATED_DATA_URL_PREFIX", "/data/ai-webgis-agent/generated")

    materialized = poi_materialization.materialize_poi_search_result(
        {
            "query": "博物馆",
            "location": "成都",
            "pois": [
                {
                    "id": "museum-1",
                    "name": "成都博物馆",
                    "location": "104.063,30.659",
                }
            ],
        }
    )
    assert materialized is not None
    return materialized, JsonDatasetInventoryRepository(tmp_path)


def _use_inventory_repo(monkeypatch, inventory: JsonDatasetInventoryRepository) -> None:
    monkeypatch.setattr(data_tools, "get_dataset_inventory_repository", lambda: inventory)
    monkeypatch.setattr(data_tools, "get_dataset_repository", lambda: EmptyDatasetRepository())
    monkeypatch.setattr(data_tools, "get_upload_repository", lambda: EmptyUploadRepository())


def _use_static_inventory_repo(monkeypatch, inventory: JsonDatasetInventoryRepository, datasets: list) -> None:
    monkeypatch.setattr(data_tools, "get_dataset_inventory_repository", lambda: inventory)
    monkeypatch.setattr(data_tools, "get_dataset_repository", lambda: StaticDatasetRepositoryFixture(datasets))
    monkeypatch.setattr(data_tools, "get_upload_repository", lambda: EmptyUploadRepository())


def _copy_public_dataset(tmp_path: Path, source_url: str) -> None:
    public_prefix = "/data/ai-webgis-agent/"
    relative = source_url.removeprefix(public_prefix)
    source_path = Path(__file__).resolve().parents[3] / "public" / "data" / "ai-webgis-agent" / relative
    target_path = tmp_path / "public" / "data" / "ai-webgis-agent" / relative
    target_path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source_path, target_path)


def _contains_private_path(value: Any, tmp_text: str) -> bool:
    if isinstance(value, dict):
        return any(key in {"file_path", "path", "backend_path", "local_path", "absolute_path"} for key in value) or any(
            _contains_private_path(item, tmp_text) for item in value.values()
        )
    if isinstance(value, list):
        return any(_contains_private_path(item, tmp_text) for item in value)
    if not isinstance(value, str):
        return False
    return tmp_text in value or ":\\" in value or "\\\\" in value or value.startswith("file://")


def test_materialized_poi_dataset_appears_in_listing_search_and_lookup(tmp_path, monkeypatch):
    materialized, inventory = _materialize_poi(tmp_path, monkeypatch)
    _use_inventory_repo(monkeypatch, inventory)

    all_datasets = data_tools.get_all_datasets.invoke({})
    dataset_ids = {dataset["id"] for dataset in all_datasets}
    assert materialized["dataset_id"] in dataset_ids

    search_results = data_tools.search_datasets.invoke({"query": "博物馆"})
    assert any(dataset["id"] == materialized["dataset_id"] for dataset in search_results)

    resolved = data_tools.get_dataset.invoke({"dataset_id": materialized["dataset_id"]})
    assert resolved is not None
    assert resolved["source_type"] == "generated"
    assert resolved["source_url"].startswith("/data/ai-webgis-agent/generated/")
    assert resolved["feature_count"] == 1


def test_static_coverage_datasets_are_discoverable_without_private_paths(tmp_path, monkeypatch):
    datasets = [get_dataset("whu_building_coverage"), get_dataset("naip_water_coverage")]
    for dataset in datasets:
        _copy_public_dataset(tmp_path, dataset.source_url)
    inventory = JsonDatasetInventoryRepository(tmp_path)
    _use_static_inventory_repo(monkeypatch, inventory, datasets)

    all_datasets = data_tools.get_all_datasets.invoke({})
    dataset_ids = {dataset["id"] for dataset in all_datasets}
    assert {"whu_building_coverage", "naip_water_coverage"}.issubset(dataset_ids)

    whu_results = data_tools.search_datasets.invoke({"query": "WHU building coverage"})
    assert any(dataset["id"] == "whu_building_coverage" for dataset in whu_results)

    resolved = data_tools.get_dataset.invoke({"dataset_id": "naip_water_coverage"})
    assert resolved is not None
    assert resolved["provenance"]["result_kind"] == "imagery_coverage"
    assert resolved["provenance"]["imagery_id"] == "naip_water_test"
    assert "target_segment_water" in resolved["provenance"]["supported_tasks"]
    assert not _contains_private_path(resolved, str(Path(__file__).resolve().parents[3]))
    assert "raster_path" not in json.dumps(resolved, ensure_ascii=False)


def test_metadata_json_contains_only_frontend_safe_public_fields(tmp_path, monkeypatch):
    _materialize_poi(tmp_path, monkeypatch)
    metadata_path = tmp_path / "public" / "data" / "ai-webgis-agent" / "metadata.json"

    payload = json.loads(metadata_path.read_text(encoding="utf-8"))

    assert payload["datasets"]
    assert not _contains_private_path(payload, str(tmp_path))
