"""Hardened Python execution for CoderAgent.

Runs LLM-generated scripts in a locked-down Docker container when the docker CLI
and the ``geolens-coder`` image are available; otherwise falls back to a host
subprocess with an **env whitelist** (no host-secret leak — the old path inherited
the full os.environ including DEEPSEEK_API_KEY / GAODE / *_PASSWORD / LANGFUSE_*).

The return contract — ``{success, stdout, stderr, return_code}``, timeout →
``GuardrailFailure(TIMEOUT, "coder_command_timeout")`` — matches the original
``execute_python_script`` so the self-repair loop and graph timeout handling are
unchanged.

See ``docs/security.md`` for the threat model and the production
(agent-in-container → docker socket) follow-up.
"""

from __future__ import annotations

import logging
import os
import subprocess
import sys
import uuid
from pathlib import Path

from geolens.core import get_settings
from geolens.lib import paths
from geolens.lib.guardrails import (
    GuardrailFailure,
    GuardrailFailureKind,
    ensure_path_allowed,
    resolve_guarded_path,
    trusted_read_roots,
)

logger = logging.getLogger("geolens.coder")

# Only these host env vars are forwarded to the subprocess fallback. The
# container path uses --env flags and never sees the host env at all. Secrets
# (DEEPSEEK_API_KEY / GAODE / *_PASSWORD / LANGFUSE_*) are deliberately excluded.
_SAFE_HOST_ENV = {
    "PATH",
    "PYTHONUNBUFFERED",
    "MPLBACKEND",
    "LC_ALL",
    "LANG",
    "GDAL_DATA",
    "PROJ_LIB",
    "PROJ_DATA",
    "GEOS_DATA",
}


def _sandbox_env() -> dict[str, str]:
    env = {key: value for key, value in os.environ.items() if key in _SAFE_HOST_ENV}
    env["PYTHONUNBUFFERED"] = "1"
    env["MPLBACKEND"] = "Agg"
    return env


def _docker_image_present(image: str) -> bool:
    try:
        probe = subprocess.run(
            ["docker", "image", "inspect", image],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except Exception:
        return False
    return probe.returncode == 0


def _docker_kill(container: str) -> None:
    try:
        subprocess.run(["docker", "kill", container], capture_output=True, timeout=10)
    except Exception:
        pass


def _timeout_failure(timeout: int, *, container: str | None = None) -> GuardrailFailure:
    detail: dict[str, object] = {"operation": "coder_command", "timeout_seconds": timeout}
    if container:
        detail["container"] = container
    return GuardrailFailure(
        kind=GuardrailFailureKind.TIMEOUT,
        code="coder_command_timeout",
        message="CoderAgent 命令执行超时，已停止当前步骤",
        detail=detail,
    )


def _run_in_subprocess(working_dir: Path, full_path: Path, timeout: int) -> dict:
    try:
        result = subprocess.run(
            [sys.executable, str(full_path)],
            cwd=str(working_dir),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=_sandbox_env(),
        )
    except subprocess.TimeoutExpired as exc:
        raise _timeout_failure(timeout) from exc
    except Exception as exc:
        return {"success": False, "error": str(exc), "stdout": "", "stderr": ""}
    return {
        "success": result.returncode == 0,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "return_code": result.returncode,
    }


def _run_in_container(working_dir: Path, script_rel: str, timeout: int, image: str) -> dict:
    container = f"coder-{uuid.uuid4().hex[:12]}"
    # as_posix() avoids Windows backslash issues in the bind-mount spec
    # (Docker Desktop accepts "D:/path:/work" but stumbles on "D:\\path:/work").
    cmd = [
        "docker", "run", "--rm",
        "--name", container,
        "--workdir", "/work",
        "--user", "1001:1001",
        "--network", "none",
        "--cap-drop", "ALL",
        "--security-opt", "no-new-privileges",
        "--read-only",
        "--tmpfs", "/tmp:rw,size=64m",
        "--memory", "1g", "--cpus", "1", "--pids-limit", "64",
        "-v", f"{working_dir.as_posix()}:/work:rw",
        "-v", f"{paths.data_root().as_posix()}:/data:ro",
        "--env", "PYTHONUNBUFFERED=1",
        "--env", "MPLBACKEND=Agg",
        "--env", "PYTHONIOENCODING=utf-8",
        image,
        "python", f"/work/{script_rel}",
    ]
    logger.info("[coder] executing in container %s (image=%s)", container, image)
    try:
        result = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8",
            errors="replace", timeout=timeout + 10,
        )
    except subprocess.TimeoutExpired as exc:
        _docker_kill(container)
        raise _timeout_failure(timeout, container=container) from exc
    except Exception as exc:
        _docker_kill(container)
        return {"success": False, "error": str(exc), "stdout": "", "stderr": ""}
    return {
        "success": result.returncode == 0,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "return_code": result.returncode,
    }


def run_generated_script(working_dir: Path | None, script_path: str, timeout: int = 60) -> dict:
    """Execute a generated Python script, hardened-container first.

    Returns ``{success, stdout, stderr, return_code}``; raises ``GuardrailFailure``
    on timeout; returns ``{success: False, error: ...}`` on other errors or when
    the script is missing. Path resolution + host-side ``ensure_path_allowed``
    still run before any execution (the script must live under trusted roots).
    """
    full_path = resolve_guarded_path(working_dir, script_path)
    ensure_path_allowed(full_path, trusted_read_roots(working_dir=working_dir), operation="read")

    if not full_path.exists():
        return {"success": False, "error": f"Script not found: {script_path}", "stdout": "", "stderr": ""}

    effective_workdir = Path(working_dir) if working_dir else full_path.parent

    settings = get_settings()
    use_docker = bool(getattr(settings, "ai_webgis_coder_use_docker", True))
    image = getattr(settings, "ai_webgis_coder_image", "geolens-coder:cpu") or "geolens-coder:cpu"

    if use_docker and _docker_image_present(image):
        return _run_in_container(effective_workdir, script_path, timeout, image)

    if use_docker:
        logger.warning("[coder] docker or image %s unavailable → subprocess fallback", image)
    return _run_in_subprocess(effective_workdir, full_path, timeout)
