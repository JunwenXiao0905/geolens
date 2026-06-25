import asyncio

from fastapi import APIRouter, File, HTTPException, UploadFile, status

from ai_webgis_agent.core import RuntimeSettings
from ai_webgis_agent.dependencies import SettingsDep, UploadRepoAsyncDep, UploadRepoDep
from ai_webgis_agent.implementations import UploadValidationError
from ai_webgis_agent.repositories import UploadRepository
from ai_webgis_agent.schemas.response import UploadDatasetResponse, UploadedDatasetMetadataResponse

router = APIRouter(prefix="/uploads", tags=["uploads"])


@router.post("", response_model=UploadDatasetResponse, status_code=status.HTTP_201_CREATED)
async def upload_dataset(
    file: UploadFile = File(...),
    settings: RuntimeSettings = SettingsDep,
    upload_repo: UploadRepository = UploadRepoDep,
) -> UploadDatasetResponse:
    filename = (file.filename or "").strip()
    if not filename:
        raise HTTPException(status_code=422, detail="filename must not be empty")

    payload = await file.read()
    try:
        # Support both sync and async repositories
        result = upload_repo.create(filename=filename, payload_bytes=payload, settings=settings)
        if asyncio.iscoroutine(result):
            metadata = await result
        else:
            metadata = result
    except UploadValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return UploadDatasetResponse(
        uploaded_dataset=UploadedDatasetMetadataResponse(
            upload_id=metadata.upload_id,
            dataset_id=metadata.dataset_id,
            layer_id=metadata.layer_id,
            name=metadata.name,
            description=metadata.description,
            geometry_type=metadata.geometry_type,
            source_url=metadata.source_url,
            bounds=metadata.bounds,
            feature_count=metadata.feature_count,
            original_filename=metadata.original_filename,
            style=metadata.style,
        )
    )


@router.delete("/{dataset_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_upload(
    dataset_id: str,
    upload_repo: UploadRepository = UploadRepoDep,
) -> None:
    """Delete an uploaded dataset."""
    try:
        # Support both sync and async repositories
        result = upload_repo.delete(dataset_id)
        if asyncio.iscoroutine(result):
            await result
    except UploadValidationError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc