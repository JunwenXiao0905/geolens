from ai_webgis_agent.schemas import (
    AnalysisMetric,
    FitBoundsAction,
    GeoJsonLayerSource,
    GeoJsonLayerStyle,
    LoadGeoJsonLayerAction,
    ShowAnalysisSummaryAction,
)
from ai_webgis_agent.repositories import DatasetMetadata, UploadedDatasetMetadata
from ai_webgis_agent.modules.analysis.service import BufferAnalysisResult
from ai_webgis_agent.implementations.dataset_access import get_dataset, validate_dataset_file


def _with_coverage_metadata(metadata: dict, target_dataset: DatasetMetadata | UploadedDatasetMetadata) -> dict:
    provenance = getattr(target_dataset, "provenance", None) or {}
    if provenance.get("result_kind") != "imagery_coverage":
        return metadata

    metadata["resultKind"] = "imagery_coverage"
    imagery_id = provenance.get("imagery_id")
    if imagery_id:
        metadata["imageryId"] = imagery_id
    supported_tasks = provenance.get("supported_tasks")
    if isinstance(supported_tasks, (list, tuple)) and supported_tasks:
        metadata["supportedTasks"] = list(supported_tasks)
    return metadata


def create_load_dataset_action(dataset_id: str, uploaded_dataset: UploadedDatasetMetadata | None = None, dataset: DatasetMetadata | UploadedDatasetMetadata | None = None) -> LoadGeoJsonLayerAction:
    # Use provided dataset object if available, otherwise fetch
    if dataset is not None:
        target_dataset = dataset
    elif uploaded_dataset is not None:
        target_dataset = uploaded_dataset
    else:
        target_dataset = get_dataset(dataset_id)
        validate_dataset_file(target_dataset)

    metadata = {
        "datasetId": target_dataset.id if hasattr(target_dataset, "id") else target_dataset.dataset_id,
        "resultKind": "static_dataset",
    }
    # Check if it's an uploaded dataset by ID prefix or upload_id attribute
    is_uploaded = dataset_id.startswith("uploaded_") or uploaded_dataset is not None or hasattr(target_dataset, "upload_id")
    if is_uploaded:
        metadata["resultKind"] = "uploaded_dataset"
    elif getattr(target_dataset, "source_type", "static") == "generated":
        metadata["resultKind"] = "generated_analysis"
        metadata["generated"] = True
    else:
        metadata = _with_coverage_metadata(metadata, target_dataset)

    return LoadGeoJsonLayerAction(
        type="load_geojson_layer",
        layerId=target_dataset.layer_id,
        layerName=target_dataset.name,
        source=GeoJsonLayerSource(
            kind="url",
            url=target_dataset.source_url,
            metadata=metadata,
        ),
        style=target_dataset.style,
        bounds=target_dataset.bounds,
    )


def create_fit_dataset_bounds_action(dataset_id: str, uploaded_dataset: UploadedDatasetMetadata | None = None, dataset: DatasetMetadata | UploadedDatasetMetadata | None = None) -> FitBoundsAction:
    # Use provided dataset object if available, otherwise fetch
    if dataset is not None:
        target_dataset = dataset
    elif uploaded_dataset is not None:
        target_dataset = uploaded_dataset
    else:
        target_dataset = get_dataset(dataset_id)
        validate_dataset_file(target_dataset)
    if target_dataset.bounds is None:
        raise ValueError(f"数据集没有可用于缩放的范围：{dataset_id}")
    return FitBoundsAction(
        type="fit_bounds",
        bounds=target_dataset.bounds,
        padding=24,
    )


def create_load_buffer_result_action(result: BufferAnalysisResult) -> LoadGeoJsonLayerAction:
    return LoadGeoJsonLayerAction(
        type="load_geojson_layer",
        layerId=result.layer_id,
        layerName=result.layer_name,
        source=GeoJsonLayerSource(
            kind="url",
            url=result.source_url,
            metadata={
                "resultKind": "generated_analysis",
                "generated": True,
            },
        ),
        style=GeoJsonLayerStyle(
            strokeColor="#DC2626",
            fillColor="#F97316",
            strokeWidth=2,
            fillOpacity=0.32,
        ),
        bounds=result.bounds,
    )


def create_fit_buffer_bounds_action(result: BufferAnalysisResult) -> FitBoundsAction:
    return FitBoundsAction(type="fit_bounds", bounds=result.bounds, padding=32)


def create_buffer_summary_action(result: BufferAnalysisResult) -> ShowAnalysisSummaryAction:
    return ShowAnalysisSummaryAction(
        type="show_analysis_summary",
        title="缓冲区分析完成",
        summary=f"已基于 {result.input_feature_count} 个点位生成 {result.distance_meters:g} 米缓冲区。",
        metrics=[
            AnalysisMetric(label="输入要素", value=str(result.input_feature_count)),
            AnalysisMetric(label="输出要素", value=str(result.output_feature_count)),
            AnalysisMetric(label="缓冲距离", value=f"{result.distance_meters:g} 米"),
        ],
    )
