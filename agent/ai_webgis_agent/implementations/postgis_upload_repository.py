"""PostGIS implementation of UploadRepository."""

import json
import re
import uuid
from pathlib import Path

from psycopg_pool import AsyncConnectionPool
from shapely.geometry import shape

from ai_webgis_agent.repositories import UploadValidationError, UploadedDatasetMetadata, UploadRepository
from ai_webgis_agent.lib.geometry_utils import (
    UploadedGeometryType,
    compute_feature_bounds,
    detect_geometry_category,
    GeometryValidationError,
)
from ai_webgis_agent.schemas import GeoJsonLayerStyle, MapBounds


ALLOWED_UPLOAD_EXTENSIONS = ("geojson", "json")

UPLOAD_STYLE_BY_GEOMETRY: dict[UploadedGeometryType, GeoJsonLayerStyle] = {
    "point": GeoJsonLayerStyle(
        strokeColor="#0F766E",
        fillColor="#14B8A6",
        strokeWidth=2,
        fillOpacity=0.92,
    ),
    "line": GeoJsonLayerStyle(
        strokeColor="#0F766E",
        fillColor="#0F766E",
        strokeWidth=3,
        fillOpacity=0.18,
    ),
    "polygon": GeoJsonLayerStyle(
        strokeColor="#0F766E",
        fillColor="#14B8A6",
        strokeWidth=2,
        fillOpacity=0.28,
    ),
    "mixed": GeoJsonLayerStyle(
        strokeColor="#0F766E",
        fillColor="#14B8A6",
        strokeWidth=2,
        fillOpacity=0.32,
    ),
}


def sanitize_upload_basename(filename: str) -> str:
    stem = Path(filename).stem.strip() or "upload"
    return re.sub(r"[^a-zA-Z0-9_-]+", "-", stem).strip("-").lower() or "upload"


def _row_to_metadata(row: tuple) -> UploadedDatasetMetadata:
    """Convert database row to UploadedDatasetMetadata."""
    # Row structure from SELECT *:
    # (upload_id, dataset_id, layer_id, name, description, geometry_type,
    #  original_filename, source_url, feature_count, bounds, style, created_at, updated_at)
    upload_id, dataset_id, layer_id, name, description, geometry_type, original_filename, source_url, feature_count, bounds, style, created_at, updated_at = row

    # Parse bounds from BOX2D string: BOX(xmin ymin, xmax ymax)
    bounds_obj = None
    if bounds:
        # BOX2D format: BOX(116.049 39.886,116.395 40.161)
        import re
        match = re.match(r"BOX\(([\d.]+) ([\d.]+),([\d.]+) ([\d.]+)\)", str(bounds))
        if match:
            bounds_obj = MapBounds(
                west=float(match.group(1)),
                south=float(match.group(2)),
                east=float(match.group(3)),
                north=float(match.group(4)),
            )

    # Parse style from JSONB
    style_obj = GeoJsonLayerStyle(**style) if style else UPLOAD_STYLE_BY_GEOMETRY.get(geometry_type, UPLOAD_STYLE_BY_GEOMETRY["mixed"])

    return UploadedDatasetMetadata(
        upload_id=str(upload_id),
        dataset_id=dataset_id,
        layer_id=layer_id,
        name=name,
        description=description or "",
        geometry_type=geometry_type,
        source_url=source_url or "",
        file_path=Path(""),  # Database-backed, no physical file path needed
        style=style_obj,
        bounds=bounds_obj or MapBounds(west=0, south=0, east=0, north=0),
        feature_count=feature_count,
        original_filename=original_filename or "",
    )


class PostGISUploadRepository(UploadRepository):
    """PostGIS implementation of UploadRepository.

    Stores uploaded GeoJSON features in PostGIS database for spatial queries.
    Also writes file to disk for frontend URL serving (hybrid approach).
    """

    def __init__(self, db_pool: AsyncConnectionPool, repo_root: Path) -> None:
        self._pool = db_pool
        self._repo_root = repo_root

    async def create(
        self, filename: str, payload_bytes: bytes, settings
    ) -> UploadedDatasetMetadata:
        """Create and store an uploaded dataset in PostGIS."""
        # Validation (same as InMemoryUploadRepository)
        extension = Path(filename).suffix.lower().lstrip(".")
        if extension not in ALLOWED_UPLOAD_EXTENSIONS:
            raise UploadValidationError("仅支持 .geojson 和 .json 文件上传")
        if not payload_bytes:
            raise UploadValidationError("上传文件不能为空")
        if len(payload_bytes) > settings.ai_webgis_upload_max_bytes:
            raise UploadValidationError(
                f"上传文件不能超过 {settings.ai_webgis_upload_max_bytes} 字节"
            )

        try:
            payload_text = payload_bytes.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise UploadValidationError("上传文件必须是 UTF-8 编码的 GeoJSON") from exc

        try:
            data = json.loads(payload_text)
        except json.JSONDecodeError as exc:
            raise UploadValidationError(f"上传文件不是合法 JSON：{exc.msg}") from exc

        if not isinstance(data, dict) or data.get("type") != "FeatureCollection":
            raise UploadValidationError("上传文件必须是 GeoJSON FeatureCollection")

        features = data.get("features")
        if not isinstance(features, list):
            raise UploadValidationError("GeoJSON FeatureCollection 必须包含 features 数组")
        if not features:
            raise UploadValidationError("GeoJSON FeatureCollection 不能为空")
        if len(features) > settings.ai_webgis_upload_max_features:
            raise UploadValidationError(
                f"GeoJSON 要素数量不能超过 {settings.ai_webgis_upload_max_features}"
            )

        try:
            geometry_type = detect_geometry_category(features)
            bounds = compute_feature_bounds(features)
        except GeometryValidationError as exc:
            raise UploadValidationError(str(exc)) from exc

        # Generate IDs
        display_name = Path(filename).stem.strip() or "上传数据"
        upload_id = uuid.uuid4().hex
        safe_stem = sanitize_upload_basename(filename)
        dataset_id = f"uploaded_{upload_id[:12]}"
        layer_id = f"uploaded-{safe_stem}-{upload_id[:8]}"

        # Write file to disk (for frontend URL serving)
        upload_dir = (
            self._repo_root
            / "public"
            / "data"
            / "ai-webgis-agent"
            / settings.ai_webgis_upload_dirname
        )
        upload_dir.mkdir(parents=True, exist_ok=True)
        upload_dir.chmod(0o755)

        file_name = f"{upload_id[:8]}-{safe_stem}.geojson"
        file_path = upload_dir / file_name
        file_path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        file_path.chmod(0o644)

        source_url = f"{settings.ai_webgis_upload_url_prefix}/{file_name}"

        # Store metadata and features in PostGIS
        style_dict = UPLOAD_STYLE_BY_GEOMETRY[geometry_type].model_dump()
        bounds_str = f"BOX({bounds.west} {bounds.south},{bounds.east} {bounds.north})"

        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                # Insert metadata
                await cur.execute("""
                    INSERT INTO uploaded_datasets
                    (upload_id, dataset_id, layer_id, name, description, geometry_type,
                     original_filename, source_url, feature_count, bounds, style)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """, [
                    upload_id,
                    dataset_id,
                    layer_id,
                    display_name,
                    f"用户上传的 {display_name} GeoJSON 数据集。",
                    geometry_type,
                    filename,
                    source_url,
                    len(features),
                    bounds_str,
                    json.dumps(style_dict),
                ])

                # Insert features with geometry
                for feature in features:
                    geom = shape(feature["geometry"])
                    props = json.dumps(feature.get("properties", {}))
                    await cur.execute("""
                        INSERT INTO dataset_features (dataset_id, properties, geom)
                        VALUES (%s, %s, ST_GeomFromText(%s, 4326))
                    """, [dataset_id, props, geom.wkt])

        return UploadedDatasetMetadata(
            upload_id=upload_id,
            dataset_id=dataset_id,
            layer_id=layer_id,
            name=display_name,
            description=f"用户上传的 {display_name} GeoJSON 数据集。",
            geometry_type=geometry_type,
            source_url=source_url,
            file_path=file_path,
            style=UPLOAD_STYLE_BY_GEOMETRY[geometry_type],
            bounds=bounds,
            feature_count=len(features),
            original_filename=filename,
        )

    async def get(self, dataset_id: str) -> UploadedDatasetMetadata:
        """Get an uploaded dataset by ID from database."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT * FROM uploaded_datasets WHERE dataset_id = %s",
                    [dataset_id]
                )
                row = await cur.fetchone()
                if not row:
                    raise UploadValidationError(f"未知上传数据集：{dataset_id}")
                return _row_to_metadata(row)

    async def list(self) -> list[UploadedDatasetMetadata]:
        """List all uploaded datasets from database."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT * FROM uploaded_datasets ORDER BY created_at DESC"
                )
                rows = await cur.fetchall()
                return [_row_to_metadata(row) for row in rows]

    async def search_by_name(self, query: str) -> list[UploadedDatasetMetadata]:
        """Search datasets by name (fuzzy match)."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(
                    "SELECT * FROM uploaded_datasets WHERE name ILIKE %s",
                    [f"%{query}%"]
                )
                rows = await cur.fetchall()
                return [_row_to_metadata(row) for row in rows]

    async def search_by_bounds(self, bounds: MapBounds) -> list[UploadedDatasetMetadata]:
        """Search datasets intersecting given bounds."""
        async with self._pool.connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute("""
                    SELECT * FROM uploaded_datasets
                    WHERE bounds && ST_MakeEnvelope(%s, %s, %s, %s, 4326)
                """, [bounds.west, bounds.south, bounds.east, bounds.north])
                rows = await cur.fetchall()
                return [_row_to_metadata(row) for row in rows]
