#!/usr/bin/env bash
# Create per-model venvs under .venvs/{geoai,sam,moondream}/.
# Run from anywhere: `bash agents/ai-webgis-agent/scripts/setup-model-venvs.sh`.
# Each model gets an isolated venv so heavy torch/CUDA deps do not pollute the
# main service .venv (see CLAUDE.md venv strategy).
set -euo pipefail

BACKEND_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$BACKEND_ROOT"

MODELS="${1:-geoai sam moondream}"

for model in $MODELS; do
  echo "=== Creating .venvs/$model ==="
  # sam/moondream need GPU torch (cu124), which has no cp314 wheels → use 3.12.
  # geoai keeps the default (its venv may be pre-existing/3.11).
  case "$model" in
    sam|moondream) pyver="--python 3.12"; gpu=1 ;;
    *) pyver=""; gpu=0 ;;
  esac
  uv venv $pyver ".venvs/$model"
  # Windows venvs put python under Scripts/; Unix under bin/. Detect.
  if [ -f ".venvs/$model/Scripts/python.exe" ]; then
    PYTHON=".venvs/$model/Scripts/python.exe"
  else
    PYTHON=".venvs/$model/bin/python"
  fi
  # GPU models: install torch (+torchvision for sam) from cu124 index first.
  if [ "$gpu" = 1 ]; then
    pkgs="torch"
    [ "$model" = "sam" ] && pkgs="torch torchvision"
    uv pip install --python "$PYTHON" $pkgs --index-url https://download.pytorch.org/whl/cu124
  fi
  uv pip install --python "$PYTHON" -r "requirements-models/$model.txt"
  echo "  -> $model ready ($PYTHON)"
done

echo ""
echo "Done. Model venvs:"
ls -1 .venvs
