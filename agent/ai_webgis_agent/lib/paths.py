"""Centralized filesystem path resolution for the agent backend.

Every repo/backend-root computation resolves through :func:`backend_root` so the
on-disk layout can change (here: monorepo ``agents/ai-webgis-agent`` → standalone
``agent/``) without editing each call site's ``parents[N]`` arithmetic.

Override with the ``AI_WEBGIS_BACKEND_ROOT`` env var. The Docker image layout
(``/app/ai_webgis_agent``) is detected automatically, matching the previous
``PYTHONUNBUFFERED + /app`` heuristic.
"""
import os
from pathlib import Path


def backend_root() -> Path:
    """The agent backend root.

    Contains ``pyproject.toml``, ``ai_webgis_agent/``, ``data/`` (imagery/models),
    ``.venvs/`` (model venvs), and ``public/data/ai-webgis-agent/`` (static demo
    GeoJSON + generated/upload runtime artifacts).
    """
    env = os.environ.get("AI_WEBGIS_BACKEND_ROOT")
    if env:
        return Path(env)
    if Path("/app/ai_webgis_agent").exists():  # Docker image layout
        return Path("/app")
    # This file lives at <backend_root>/ai_webgis_agent/lib/paths.py
    return Path(__file__).resolve().parents[2]
