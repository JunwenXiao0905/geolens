"""Code execution tools for CoderAgent."""

from pathlib import Path

from langchain_core.tools import tool

from geolens.lib.guardrails import (
    GuardrailFailure,
    ensure_path_allowed,
    resolve_guarded_path,
    trusted_read_roots,
    trusted_write_roots,
)

from .runner import run_generated_script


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
    """执行 Python 脚本（加固容器优先，subprocess 兜底）.

    Args:
        script_path: 脚本路径（相对于工作目录）
        working_dir: 工作目录，可选
        timeout: 执行超时时间（秒），默认60

    Returns:
        执行结果，包含 stdout, stderr, success
    """
    cwd = Path(working_dir).resolve() if working_dir else None
    try:
        return run_generated_script(cwd, script_path, timeout)
    except GuardrailFailure:
        # @tool contract: timeout returns a dict rather than raising.
        return {
            "success": False,
            "error": f"Execution timeout after {timeout} seconds",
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
