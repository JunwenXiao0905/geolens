#!/usr/bin/env bash
# Provision isolated model runtimes under .venvs/{gpu,vlm}/ from LOCKED requirements.
# Run from anywhere: `bash backend/scripts/setup-runtimes.sh [runtime...]`.
#
# Runtimes are grouped by profile (not by model):
#   gpu — geoai building extraction + SAM water segmentation. One shared cu124
#         torch venv (verified conflict-free on Python 3.12). Ampere (sm86, e.g.
#         RTX 3060) is sufficient. moondream3 is NOT here (needs sm89+ → cloud).
#   vlm — Moondream, CLOUD-only (AI_WEBGIS_MOONDREAM_LOCAL=0). No torch/kestrel.
#
# Reproducibility: each runtime has a compiled runtimes/<name>/requirements.lock
# (produced by `uv pip compile`). We `uv pip sync` the lock so the venv matches it
# exactly. The cu124 index for the gpu runtime is supplied HERE (not baked into the
# lock, since the index URL is an install-time concern) — see requirements.txt.
set -euo pipefail

BACKEND_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$BACKEND_ROOT"

TARGETS="${1:-gpu vlm}"
for rt in $TARGETS; do
  case "$rt" in
    gpu) pyver="3.12"; index="https://download.pytorch.org/whl/cu124" ;;
    vlm) pyver="3.12"; index="" ;;
    *) echo "unknown runtime: $rt (expected: gpu, vlm)"; exit 1 ;;
  esac
  echo "=== Provisioning .venvs/$rt  (python $pyver) ==="
  uv venv --python "$pyver" ".venvs/$rt"
  # Windows venvs put python under Scripts/; Unix under bin/.
  if [ -f ".venvs/$rt/Scripts/python.exe" ]; then
    PYEXE=".venvs/$rt/Scripts/python.exe"
  else
    PYEXE=".venvs/$rt/bin/python"
  fi
  if [ -n "$index" ]; then
    # --index-strategy unsafe-best-match: the cu124 index also mirrors some PyPI
    # packages (e.g. requests==2.28.1). uv's default first-index policy would then
    # block geoai-py (needs requests>=2.32.2 via datasets). unsafe-best-match lets
    # non-torch deps resolve from PyPI while torch/torchvision come from cu124.
    uv pip sync --python "$PYEXE" --extra-index-url "$index" \
      --index-strategy unsafe-best-match "runtimes/$rt/requirements.lock"
  else
    uv pip sync --python "$PYEXE" "runtimes/$rt/requirements.lock"
  fi
  echo "  -> $rt ready ($PYEXE)"
done

echo ""
echo "Done. Runtimes:"
ls -1 .venvs
