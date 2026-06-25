"""Dataset module: Dataset search and metadata API."""

from fastapi import APIRouter, Query

from ai_webgis_agent.dependencies import DatasetRepoDep
from ai_webgis_agent.repositories import DatasetRepository
from ai_webgis_agent.schemas import MapBounds
from ai_webgis_agent.schemas.response import DatasetSearchResponse, DatasetMetadataResponse

router = APIRouter(prefix="/datasets", tags=["datasets"])


@router.get("/search", response_model=DatasetSearchResponse)
async def search_datasets(
    query: str | None = Query(None, description="Search by name"),
    west: float | None = Query(None, description="West bound"),
    south: float | None = Query(None, description="South bound"),
    east: float | None = Query(None, description="East bound"),
    north: float | None = Query(None, description="North bound"),
    dataset_repo: DatasetRepository = DatasetRepoDep,
) -> DatasetSearchResponse:
    """Search datasets by name or spatial bounds.

    If both query and bounds are provided, returns datasets matching either.
    """
    results = []

    if query:
        results.extend(dataset_repo.search(query))

    if west and south and east and north:
        bounds = MapBounds(west=west, south=south, east=east, north=north)
        # Get datasets that intersect the bounds
        all_datasets = dataset_repo.list()
        for ds in all_datasets:
            if ds.bounds and _bounds_intersect(ds.bounds, bounds):
                if ds not in results:
                    results.append(ds)

    if not query and not (west and south and east and north):
        # Return all datasets if no filters
        results = dataset_repo.list()

    return DatasetSearchResponse(
        datasets=[
            DatasetMetadataResponse(
                id=ds.id,
                layer_id=ds.layer_id,
                name=ds.name,
                description=ds.description,
                geometry_type=ds.geometry_type,
                source_url=ds.source_url,
                bounds=ds.bounds,
                style=ds.style,
                aliases=list(ds.aliases),
            )
            for ds in results
        ],
        total=len(results),
    )


def _bounds_intersect(a: MapBounds, b: MapBounds) -> bool:
    """Check if two bounds intersect."""
    return not (a.east < b.west or a.west > b.east or a.north < b.south or a.south > b.north)