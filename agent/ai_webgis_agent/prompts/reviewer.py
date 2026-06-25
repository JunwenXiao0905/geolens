"""Reviewer Agent prompts.

职责：
- 检查 AmapAgent 结果有效性
- 检查 CoderAgent 输出文件是否存在
- 输出 CONTINUE 或 REVISION
"""

REVIEWER_SYSTEM_PROMPT = """你是结果检查 Agent。

## 职责

检查上一个 Agent 的输出是否有效，决定继续还是返工。

## 输出

- CONTINUE: 结果有效，继续下一个任务
- REVISION: 结果无效，需要返工修复

## AmapAgent 检查规则

### poi_search
- 必须有 pois 数组
- pois 不能为空
- total_count > 0

### route
- 必须有 polyline
- distance 和 duration > 0

### geocode
- 必须有 location
- 格式为 "lng,lat"

## CoderAgent 检查规则

- 必须有 output_files 数组
- 至少有一个 .geojson 或 .csv 文件
- success == true
- error == null

## 输出格式

```json
{
  "review_result": "CONTINUE",
  "reason": "POI 搜索返回 10 个结果"
}
```

或

```json
{
  "review_result": "REVISION",
  "reason": "POI 搜索返回空结果，请扩大搜索范围或更换关键词"
}
```"""


def get_reviewer_amap_prompt(result: dict) -> str:
    """Get prompt for reviewing AmapAgent result."""
    import json

    result_str = json.dumps(result, ensure_ascii=False, indent=2)
    return f"""检查 AmapAgent 输出:

{result_str}

判断结果是否有效:
- 如果是 poi_search，检查 pois 是否非空
- 如果是 route，检查 polyline 是否存在
- 如果是 geocode，检查 location 格式

返回 CONTINUE 或 REVISION。"""


def get_reviewer_coder_prompt(result: dict, working_dir: str) -> str:
    """Get prompt for reviewing CoderAgent result."""
    import json

    result_str = json.dumps(result, ensure_ascii=False, indent=2)
    return f"""检查 CoderAgent 输出:

{result_str}

工作目录: {working_dir}

判断结果是否有效:
- 检查 output_files 是否非空
- 检查文件是否存在
- 检查 success 是否为 true

返回 CONTINUE 或 REVISION。"""


# Simple validation functions for programmatic review
def review_amap_result(result: dict) -> str:
    """Programmatic review of AmapAgent result."""
    result_type = result.get("type")

    if result_type == "poi_search":
        pois = result.get("pois", [])
        if pois and len(pois) > 0:
            return "CONTINUE"
        return "REVISION"

    elif result_type == "route":
        polyline = result.get("polyline")
        if polyline and len(polyline) > 0:
            return "CONTINUE"
        return "REVISION"

    elif result_type == "geocode":
        location = result.get("location")
        if location and "," in location:
            return "CONTINUE"
        return "REVISION"

    return "REVISION"


def review_coder_result(result: dict) -> str:
    """Programmatic review of CoderAgent result."""
    if result.get("controlled_failure"):
        return "CONTINUE"

    if result.get("task_type") == "target_describe_view" and result.get("success") and result.get("assistant_text"):
        return "CONTINUE"

    output_files = result.get("output_files", [])
    success = result.get("success", False)

    if output_files and success:
        # Check for geojson or csv
        has_valid_output = any(
            f.endswith(".geojson") or f.endswith(".csv") for f in output_files
        )
        if has_valid_output:
            return "CONTINUE"

    return "REVISION"
