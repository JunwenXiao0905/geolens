"""Reviewer tools for result validation."""

from pathlib import Path

from langchain_core.tools import tool


@tool
def check_file_exists(path: str, working_dir: str | None = None) -> bool:
    """检查文件是否存在.

    Args:
        path: 文件路径
        working_dir: 工作目录，可选

    Returns:
        文件是否存在
    """
    if working_dir:
        full_path = Path(working_dir) / path
    else:
        full_path = Path(path)

    return full_path.exists()


@tool
def check_geojson_valid(path: str, working_dir: str | None = None) -> dict:
    """检查 GeoJSON 文件是否有效.

    Args:
        path: 文件路径
        working_dir: 工作目录，可选

    Returns:
        检查结果，包含 valid, feature_count, error
    """
    import json

    if working_dir:
        full_path = Path(working_dir) / path
    else:
        full_path = Path(path)

    if not full_path.exists():
        return {"valid": False, "error": "File not found"}

    try:
        data = json.loads(full_path.read_text())

        if data.get("type") not in ["FeatureCollection", "Feature", "GeometryCollection"]:
            return {"valid": False, "error": "Not a valid GeoJSON type"}

        features = data.get("features", [])
        return {"valid": True, "feature_count": len(features)}

    except json.JSONDecodeError as e:
        return {"valid": False, "error": f"JSON decode error: {e}"}
    except Exception as e:
        return {"valid": False, "error": str(e)}


@tool
def list_output_files(working_dir: str) -> list[str]:
    """列出输出目录中的所有文件.

    Args:
        working_dir: 工作目录

    Returns:
        输出文件列表
    """
    output_dir = Path(working_dir) / "output"

    if not output_dir.exists():
        return []

    return [str(f.name) for f in output_dir.iterdir() if f.is_file()]


@tool
def validate_result_format(result: dict) -> dict:
    """验证 Agent 结果格式是否正确.

    Args:
        result: Agent 返回的结果字典

    Returns:
        验证结果，包含 valid, issues
    """
    issues = []

    # Check type field
    if "type" not in result:
        issues.append("Missing 'type' field")

    result_type = result.get("type")

    # Type-specific validation
    if result_type == "poi_search":
        if "pois" not in result:
            issues.append("POI search missing 'pois' field")
        if "total_count" not in result:
            issues.append("POI search missing 'total_count' field")

    elif result_type == "route":
        if "polyline" not in result:
            issues.append("Route missing 'polyline' field")
        if "distance" not in result:
            issues.append("Route missing 'distance' field")
        if "duration" not in result:
            issues.append("Route missing 'duration' field")

    elif result_type == "geocode":
        if "location" not in result:
            issues.append("Geocode missing 'location' field")

    elif result_type == "coder":
        if "output_files" not in result:
            issues.append("Coder result missing 'output_files' field")
        if "success" not in result:
            issues.append("Coder result missing 'success' field")

    return {
        "valid": len(issues) == 0,
        "issues": issues,
    }


# Tool list for agent creation
REVIEWER_TOOLS = [
    check_file_exists,
    check_geojson_valid,
    list_output_files,
    validate_result_format,
]