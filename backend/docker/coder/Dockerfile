# geolens-coder:cpu — hardened runtime for CoderAgent's LLM-generated Python.
#
# CPU-only GIS stack (no torch). rasterio / fiona manylinux wheels bundle GDAL,
# so no system GDAL install is needed. Designed to be run via `docker run` from
# the agent with hardening flags (--network none / --read-only / --cap-drop ALL
# / non-root); see docs/security.md.
#
# Build:
#   docker build -t geolens-coder:cpu -f backend/docker/coder/Dockerfile backend/docker/coder
# Smoke:
#   docker run --rm geolens-coder:cpu python -c "import geopandas,rasterio,shapely;print('ok')"

FROM python:3.11-slim

# System libs the manylinux GIS wheels need at runtime that -slim omits
# (libexpat for GDAL's XML parsing; without it rasterio import fails).
RUN apt-get update && apt-get install -y --no-install-recommends libexpat1 \
    && rm -rf /var/lib/apt/lists/*

# CPU GIS stack the generated scripts may import (matches coder prompt recommendations).
RUN pip install --no-cache-dir \
    "shapely>=2" "pyproj>=3.6" geopandas rasterio pyogrio fiona numpy

# Non-root user. uid 1001 matches the backend image so bind-mounted files keep
# consistent ownership when the agent (also non-root in prod) shares work dirs.
RUN useradd -m -u 1001 coder
USER 1001
WORKDIR /work
# No CMD — the entrypoint (python /work/<script>) is supplied by `docker run`.
