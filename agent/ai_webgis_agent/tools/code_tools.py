"""Code execution tools for CoderAgent."""

import subprocess
import sys
from pathlib import Path

from langchain_core.tools import tool

from ai_webgis_agent.runtime_guardrails import (
    ensure_command_allowed,
    ensure_path_allowed,
    resolve_guarded_path,
    trusted_read_roots,
    trusted_write_roots,
)


@tool
def write_file(path: str, content: str, working_dir: str | None = None) -> str:
    """写入文件.

    Args:
        path: 文件路径（相对于工作目录）
        content: 文件内容
        working_dir: 工作目录，可选

    Returns:
        写入的文件路径
    """
    full_path = resolve_guarded_path(working_dir, path)
    ensure_path_allowed(full_path, trusted_write_roots(working_dir=working_dir), operation="write")

    full_path.parent.mkdir(parents=True, exist_ok=True)
    full_path.write_text(content)

    return str(full_path)


@tool
def read_file(path: str, working_dir: str | None = None) -> str:
    """读取文件内容.

    Args:
        path: 文件路径（相对于工作目录）
        working_dir: 工作目录，可选

    Returns:
        文件内容
    """
    full_path = resolve_guarded_path(working_dir, path)
    ensure_path_allowed(full_path, trusted_read_roots(working_dir=working_dir), operation="read")

    if not full_path.exists():
        return f"Error: File not found: {path}"

    return full_path.read_text()


@tool
def execute_python(script_path: str, working_dir: str | None = None, timeout: int = 60) -> dict:
    """执行 Python 脚本.

    Args:
        script_path: 脚本路径（相对于工作目录）
        working_dir: 工作目录，可选
        timeout: 执行超时时间（秒），默认60

    Returns:
        执行结果，包含 stdout, stderr, success
    """
    full_path = resolve_guarded_path(working_dir, script_path)
    cwd = Path(working_dir).resolve() if working_dir else full_path.parent
    ensure_path_allowed(full_path, trusted_read_roots(working_dir=working_dir), operation="read")
    ensure_command_allowed([sys.executable, str(full_path)])

    if not full_path.exists():
        return {
            "success": False,
            "error": f"Script not found: {script_path}",
            "stdout": "",
            "stderr": "",
        }

    try:
        result = subprocess.run(
            [sys.executable, str(full_path)],
            cwd=str(cwd),
            capture_output=True,
            text=True,
            timeout=timeout,
        )

        return {
            "success": result.returncode == 0,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "return_code": result.returncode,
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "error": f"Execution timeout after {timeout} seconds",
            "stdout": "",
            "stderr": "",
        }
    except Exception as e:
        return {
            "success": False,
            "error": str(e),
            "stdout": "",
            "stderr": "",
        }


@tool
def glob_files(pattern: str, working_dir: str | None = None) -> list[str]:
    """搜索匹配模式的文件.

    Args:
        pattern: glob 模式，如 "*.geojson", "output/*.csv"
        working_dir: 工作目录，可选

    Returns:
        匹配的文件路径列表
    """
    base_path = Path(working_dir).resolve() if working_dir else Path.cwd().resolve()
    ensure_path_allowed(base_path, trusted_read_roots(working_dir=working_dir), operation="read")

    files = list(base_path.glob(pattern))
    return [str(f.relative_to(base_path)) for f in files]


@tool
def create_output_dir(working_dir: str) -> str:
    """创建输出目录.

    Args:
        working_dir: 工作目录

    Returns:
        输出目录路径
    """
    output_dir = resolve_guarded_path(working_dir, "output")
    ensure_path_allowed(output_dir, trusted_write_roots(working_dir=working_dir), operation="write")
    output_dir.mkdir(parents=True, exist_ok=True)
    return str(output_dir)


@tool
def check_file_exists(path: str, working_dir: str | None = None) -> bool:
    """检查文件是否存在.

    Args:
        path: 文件路径（相对于工作目录）
        working_dir: 工作目录，可选

    Returns:
        文件是否存在
    """
    full_path = resolve_guarded_path(working_dir, path)
    try:
        ensure_path_allowed(full_path, trusted_read_roots(working_dir=working_dir), operation="read")
    except Exception:
        return False

    return full_path.exists()


# Tool list for agent creation
CODE_TOOLS = [
    write_file,
    read_file,
    execute_python,
    glob_files,
    create_output_dir,
    check_file_exists,
]
