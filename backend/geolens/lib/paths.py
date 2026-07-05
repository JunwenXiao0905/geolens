"""Centralized filesystem path resolution for the agent backend.

Every repo/backend-root computation resolves through :func:`backend_root` so the
on-disk layout can change (monorepo ``agents/ai-webgis-agent`` → ``backend/``)
without editing each call site's ``parents[N]`` arithmetic.

Override with the ``AI_WEBGIS_BACKEND_ROOT`` env var. The Docker image layout
(``/app/geolens``) is detected automatically, matching the previous
``PYTHONUNBUFFERED + /app`` heuristic.
"""
import os
from pathlib import Path


def backend_root() -> Path:
    """The agent backend root.

    Contains ``pyproject.toml``, ``geolens/``, ``data/`` (imagery/models),
    ``.venvs/`` (model venvs), and ``data/ai-webgis-agent/`` (static demo
    GeoJSON + generated/upload runtime artifacts).
    """
    env = os.environ.get("AI_WEBGIS_BACKEND_ROOT")
    if env:
        return Path(env)
    if Path("/app/geolens").exists():  # Docker image layout
        return Path("/app")
    # This file lives at <backend_root>/geolens/lib/paths.py
    return Path(__file__).resolve().parents[2]


# --- Data layout under <backend_root>/data/ai-webgis-agent/ ---
# URL prefixes are layout constants (not env-tunable); the on-disk dirs derive
# from backend_root() so they track AI_WEBGIS_BACKEND_ROOT / Docker automatically.
DATA_URL_PREFIX = "/data/ai-webgis-agent"
GENERATED_DATA_URL_PREFIX = f"{DATA_URL_PREFIX}/generated"
UPLOADS_DATA_URL_PREFIX = f"{DATA_URL_PREFIX}/uploads"


def data_root() -> Path:
    """Static + generated + uploads data root: <backend_root>/data/ai-webgis-agent."""
    return backend_root() / "data" / "ai-webgis-agent"


def generated_data_dir() -> Path:
    """Where generated GeoJSON (buffer/POI/target-recognition) is written."""
    return data_root() / "generated"


def uploads_data_dir() -> Path:
    """Where user-uploaded GeoJSON is written."""
    return data_root() / "uploads"


def to_container_data_path(host_path: str | Path) -> str:
    """Map a host path under data_root() to its container path (/data/...).

    The runner mounts ``data_root()`` read-only at ``/data`` inside the Docker
    container. Generated code needs container paths (``/data/generated/xxx.geojson``)
    not host paths (``D:\\...\\data\\ai-webgis-agent\\generated\\xxx.geojson``).
    """
    try:
        resolved = Path(host_path).resolve()
        rel = resolved.relative_to(data_root().resolve())
    except (ValueError, OSError):
        return str(host_path)  # not under data_root — return as-is
    return "/data/" + rel.as_posix().lstrip("/")


def venv_python_exe(venv_dir: Path) -> Path:
    """Resolve a virtualenv's Python executable across platforms.

    Prefers the Windows layout (``Scripts/python.exe``) when present, then the
    POSIX layout (``bin/python``), so the same call site works on a Windows dev
    box and a Linux Docker/CI box without per-site branching. If the venv does
    not exist, falls back to the current OS's native layout so the resulting
    ``FileNotFoundError`` points at a plausible path.
    """
    windows = venv_dir / "Scripts" / "python.exe"
    posix = venv_dir / "bin" / "python"
    if windows.exists():
        return windows
    if posix.exists():
        return posix
    return windows if os.name == "nt" else posix
