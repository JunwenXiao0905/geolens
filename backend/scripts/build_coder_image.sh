#!/usr/bin/env bash
# Build the hardened CoderAgent runtime image (CPU GIS stack, non-root uid 1001).
# Used by geolens/agents/coder/runner.py via `docker run`. See docs/security.md.
set -euo pipefail
cd "$(dirname "$0")/.."
docker build -t geolens-coder:cpu -f docker/coder/Dockerfile docker/coder
echo "built geolens-coder:cpu"
echo "smoke: docker run --rm geolens-coder:cpu python -c 'import geopandas,rasterio,shapely;print(\"ok\")'"
