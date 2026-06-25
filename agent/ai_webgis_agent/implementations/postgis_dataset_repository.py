"""PostGIS implementation of DatasetRepository."""

import json
import re
from pathlib import Path

from psycopg_pool import AsyncConnectionPool

from ai_webgis_agent.repositories import DatasetMetadata, DatasetRepository
from ai_webgis_agent.schemas import GeoJsonLayerStyle, MapBounds
from ai_webgis_agent.lib.geometry_utils import UploadedGeometryType


class DatasetCatalogError(ValueError):
    pass


class DatasetValidationError(ValueError):
    pass


def _row_to_dataset_metadata(row: tuple, is_static: bool = False) -> DatasetMetadata:
    """Convert database row to DatasetMetadata."""
    # Row structure differs between static_datasets and uploaded_datasets
    if is_static:
        # static_datasets: (dataset_id, layer_id, name, description, geometry_type,
        #                   source_url, file_path, bounds, style, aliases)
        dataset_id, layer_id, name, description, geometry_type, source_url, file_path, bounds, style, aliases = row
    else:
        # uploaded_datasets: (upload_id, dataset_id, layer_id, name, description, geometry_type,
        #                     original_filename, source_url, feature_count, bounds, style, created_at, updated_at)
        upload_id, dataset_id, layer_id, name, description, geometry_type, original_filename, source_url, feature_count, bounds, style, created_at, updated_at = row
        file_path = ""  # uploaded datasets don't have physical file path

    # Parse bounds from BOX2D string
    bounds_obj = None
    if bounds:
        match = re.match(r"BOX\(([\d.]+) ([\d.]+),([\d.]+) ([\d.]+)\)", str(bounds))
        if match:
            bounds_obj = MapBounds(
                west=float(match.group(1)),
                south=float(match.group(2)),
                east=float(match.group(3)),
                north=float(match.group(4)),
            )

    # Parse style
    style_obj = None
    if style:
        if isinstance(style, str):
            style_dict = json.loads(style)
        else:
            style_dict = style
        style_obj = GeoJsonLayerStyle(**style_dict)

    # Parse aliases (only for static datasets)
    aliases_tuple = ()
    if is_static and aliases:
        if isinstance(aliases, str):
            aliases_list = json.loads(aliases)
        else:
            aliases_list = aliases
        aliases_tuple = tuple(aliases_list) if isinstance(aliases_list, list) else ()

    # For uploaded datasets, file_path should be empty (data is in database)
    file_path_obj = Path(file_path) if file_path else Path("")

    return DatasetMetadata(
        id=dataset_id,
        layer_id=layer_id,
        name=name,
        description=description or "",
        geometry_type=geometry_type,
        source_url=source_url or "",
        file_path=file_path_obj,
        style=style_obj or GeoJsonLayerStyle(
            strokeColor="#0F766E",
            fillColor="#14B8A6",
            strokeWidth=2,
            fillOpacity=0.32,
        ),
        bounds=bounds_obj,
        aliases=aliases_tuple,
    )


class PostGISDatasetRepository(DatasetRepository):
    """PostGIS implementation of DatasetRepository.

    Queries both static datasets (pre-loaded) and uploaded datasets from database.
    """

    def __init__(self, db_pool: AsyncConnectionPool) -> None:
        self._pool = db_pool

    async def get(self, dataset_id: str) -> DatasetMetadata:
        """Get a dataset by ID from static or uploaded datasets."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                # First check static datasets
                await cur.execute(
                    "SELECT * FROM static_datasets WHERE dataset_id = %s",
                    [dataset_id]
                )
                row = await cur.fetchone()
                if row:
                    return _row_to_dataset_metadata(row, is_static=True)

                # Then check uploaded datasets
                await cur.execute(
                    "SELECT * FROM uploaded_datasets WHERE dataset_id = %s",
                    [dataset_id]
                )
                row = await cur.fetchone()
                if row:
                    return _row_to_dataset_metadata(row, is_static=False)

                raise DatasetCatalogError(f"未知数据集：{dataset_id}")

    async def list(self) -> list[DatasetMetadata]:
        """List all datasets (static + uploaded)."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("SELECT * FROM static_datasets")
                static_rows = await cur.fetchall()
                await cur.execute("SELECT * FROM uploaded_datasets ORDER BY created_at DESC")
                uploaded_rows = await cur.fetchall()

                datasets = []
                for row in static_rows:
                    datasets.append(_row_to_dataset_metadata(row, is_static=True))
                for row in uploaded_rows:
                    datasets.append(_row_to_dataset_metadata(row, is_static=False))
                return datasets

    async def search(self, query: str) -> list[DatasetMetadata]:
        """Search datasets by name or aliases."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                # Search static datasets (name and aliases)
                await cur.execute("""
                    SELECT * FROM static_datasets
                    WHERE name ILIKE %s OR aliases::text ILIKE %s
                """, [f"%{query}%", f"%{query}%"])
                static_rows = await cur.fetchall()

                # Search uploaded datasets (name only)
                await cur.execute("""
                    SELECT * FROM uploaded_datasets WHERE name ILIKE %s
                """, [f"%{query}%"])
                uploaded_rows = await cur.fetchall()

                datasets = []
                for row in static_rows:
                    datasets.append(_row_to_dataset_metadata(row, is_static=True))
                for row in uploaded_rows:
                    datasets.append(_row_to_dataset_metadata(row, is_static=False))
                return datasets

    async def validate_file(self, dataset: DatasetMetadata) -> None:
        """Validate dataset has features available.

        For database-backed datasets, checks feature count in dataset_features.
        For file-backed datasets, checks file exists.
        """
        # Check if dataset has features in database
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT COUNT(*) FROM dataset_features WHERE dataset_id = %s",
                    [dataset.id]
                )
                result = await cur.fetchone()
                feature_count = result[0] if result else 0

                if feature_count > 0:
                    return  # Dataset has features in database

        # Fall back to file validation for static datasets
        if dataset.file_path and str(dataset.file_path):
            if not dataset.file_path.exists():
                raise DatasetValidationError(f"数据集文件不存在：{dataset.file_path}")
            if dataset.file_path.stat().st_size == 0:
                raise DatasetValidationError(f"数据集文件为空：{dataset.file_path}")
        else:
            raise DatasetValidationError(f"数据集无可用数据：{dataset.id}")

    async def get_features(self, dataset_id: str) -> list[dict]:
        """Get all features for a dataset from database.

        Returns GeoJSON features array.
        """
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("""
                    SELECT properties, ST_AsGeoJSON(geom) as geom_json
                    FROM dataset_features WHERE dataset_id = %s
                """, [dataset_id])
                rows = await cur.fetchall()

                features = []
                for row in rows:
                    props, geom_json = row
                    props_dict = json.loads(props) if isinstance(props, str) else props
                    geom_dict = json.loads(geom_json)
                    features.append({
                        "type": "Feature",
                        "properties": props_dict,
                        "geometry": geom_dict,
                    })
                return features

    async def get_features_as_geojson(self, dataset_id: str) -> dict:
        """Get dataset features as complete GeoJSON FeatureCollection."""
        features = await self.get_features(dataset_id)
        return {
            "type": "FeatureCollection",
            "features": features,
        }