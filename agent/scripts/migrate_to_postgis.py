"""Migration script to initialize PostGIS database for AI WebGIS Agent.

Usage:
    uv run python scripts/migrate_to_postgis.py

This script:
1. Executes the SQL schema (migrations/001_init_postgis.sql)
2. Seeds static dataset metadata into static_datasets table
3. Imports static dataset features into dataset_features table

Environment variables (optional, defaults for local development):
    POSTGRES_HOST - Database host (default: localhost)
    POSTGRES_PORT - Database port (default: 55432)
    POSTGRES_USER - Database user (default: postgres)
    POSTGRES_PASSWORD - Database password (required if not default)
    POSTGRES_DATABASE - Database name (default: ai_webgis)
"""

import asyncio
import json
import os
import sys
from pathlib import Path

import psycopg
from shapely.geometry import shape

# Repository root detection
if Path("/app/ai_webgis_agent").exists():
    REPO_ROOT = Path("/app")
else:
    REPO_ROOT = Path(__file__).resolve().parents[2]


def get_conninfo() -> str:
    """Build connection string from environment variables."""
    host = os.environ.get("POSTGRES_HOST", "localhost")
    port = os.environ.get("POSTGRES_PORT", "55432")
    user = os.environ.get("POSTGRES_USER", "postgres")
    password = os.environ.get("POSTGRES_PASSWORD", "")
    database = os.environ.get("POSTGRES_DATABASE", "ai_webgis")

    if not password:
        print("Warning: POSTGRES_PASSWORD not set, using empty password.")
        print("Set POSTGRES_PASSWORD environment variable for production.")

    return f"host={host} port={port} user={user} password={password} dbname={database}"


async def migrate() -> None:
    """Run the full migration."""
    conninfo = get_conninfo()

    print("Connecting to database...")
    conn = await psycopg.AsyncConnection.connect(conninfo)

    try:
        async with conn.cursor() as cur:
            # 1. Execute schema
            print("Executing schema migration...")
            schema_path = REPO_ROOT / "migrations" / "001_init_postgis.sql"
            if schema_path.exists():
                schema_sql = schema_path.read_text()
                await cur.execute(schema_sql)
                print("Schema created/updated.")
            else:
                print("Schema file not found, assuming tables exist.")

            # 2. Seed static dataset metadata
            print("Seeding static dataset metadata...")
            static_datasets = [
                {
                    "dataset_id": "haidian_boundary",
                    "layer_id": "haidian-boundary",
                    "name": "北京市海淀区边界",
                    "description": "北京市海淀区行政边界示例 GeoJSON。",
                    "geometry_type": "polygon",
                    "source_url": "/data/ai-webgis-agent/haidian-boundary.geojson",
                    "file_path": str(REPO_ROOT / "public" / "data" / "ai-webgis-agent" / "haidian-boundary.geojson"),
                    "bounds": "BOX(116.0498046875 39.88671875,116.3955078125 40.1611328125)",
                    "style": json.dumps({
                        "strokeColor": "#EF4444",
                        "fillColor": "#F97316",
                        "strokeWidth": 5,
                        "fillOpacity": 0.35,
                    }),
                    "aliases": json.dumps(["加载海淀区边界", "海淀区边界", "haidian boundary"]),
                },
                {
                    "dataset_id": "haidian_school_poi",
                    "layer_id": "haidian-school-poi",
                    "name": "北京市海淀区学校 POI",
                    "description": "北京市海淀区学校点位示例 GeoJSON，来源于本地准备的 AMap POI 数据。",
                    "geometry_type": "point",
                    "source_url": "/data/ai-webgis-agent/haidian-schools-amap.geojson",
                    "file_path": str(REPO_ROOT / "public" / "data" / "ai-webgis-agent" / "haidian-schools-amap.geojson"),
                    "bounds": "BOX(116.10745 39.895786,116.379128 40.13581)",
                    "style": json.dumps({
                        "strokeColor": "#2563EB",
                        "fillColor": "#F59E0B",
                        "strokeWidth": 2,
                        "fillOpacity": 0.9,
                    }),
                    "aliases": json.dumps([
                        "海淀学校", "海淀区学校", "海淀学校点位", "学校 POI",
                        "haidian school poi", "haidian schools",
                    ]),
                },
            ]

            for ds in static_datasets:
                await cur.execute("""
                    INSERT INTO static_datasets
                    (dataset_id, layer_id, name, description, geometry_type,
                     source_url, file_path, bounds, style, aliases)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (dataset_id) DO UPDATE SET
                    name = EXCLUDED.name,
                    description = EXCLUDED.description,
                    bounds = EXCLUDED.bounds,
                    style = EXCLUDED.style
                """, [
                    ds["dataset_id"],
                    ds["layer_id"],
                    ds["name"],
                    ds["description"],
                    ds["geometry_type"],
                    ds["source_url"],
                    ds["file_path"],
                    ds["bounds"],
                    ds["style"],
                    ds["aliases"],
                ])
                print(f"  Seeded: {ds['dataset_id']}")

            # 3. Import features
            print("Importing static dataset features...")
            feature_files = [
                ("haidian_boundary", REPO_ROOT / "public" / "data" / "ai-webgis-agent" / "haidian-boundary.geojson"),
                ("haidian_school_poi", REPO_ROOT / "public" / "data" / "ai-webgis-agent" / "haidian-schools-amap.geojson"),
            ]

            for dataset_id, file_path in feature_files:
                if not file_path.exists():
                    print(f"  Warning: {file_path} not found, skipping.")
                    continue

                geojson = json.loads(file_path.read_text(encoding="utf-8-sig"))
                features = geojson.get("features", [])

                # Clear existing features for this dataset
                await cur.execute(
                    "DELETE FROM dataset_features WHERE dataset_id = %s",
                    [dataset_id]
                )

                # Insert features
                count = 0
                for feature in features:
                    geom = shape(feature["geometry"])
                    props = json.dumps(feature.get("properties", {}))
                    await cur.execute("""
                        INSERT INTO dataset_features (dataset_id, properties, geom)
                        VALUES (%s, %s, ST_GeomFromText(%s, 4326))
                    """, [dataset_id, props, geom.wkt])
                    count += 1

                print(f"  Imported {count} features for {dataset_id}")

        await conn.commit()
        print("\nMigration complete!")

    except Exception as e:
        print(f"\nMigration failed: {e}")
        await conn.rollback()
        raise
    finally:
        await conn.close()


if __name__ == "__main__":
    asyncio.run(migrate())