"""LLM JSON 输出解析。

Interaction 需求理解 LLM 与 Manager 规划 LLM 共用同一份"从 LLM 回复里抠 JSON"逻辑,
避免两处各写一套解析、行为漂移。
"""

from __future__ import annotations

import json
import logging

logger = logging.getLogger("ai_webgis_agent.llm_json")


def parse_llm_json(content: str) -> dict | None:
    """从 LLM 回复中提取首个 JSON 对象。

    容忍 ```json 围栏以及回复前后的说明文字:取最外层 ``{ ... }`` 片段再 json.loads。
    解析失败返回 None(不抛),由调用方决定降级策略。
    """
    try:
        text = content.strip()
        if text.startswith("```"):
            text = text.strip("`")
            if text.startswith("json"):
                text = text[4:].strip()
        start = text.find("{")
        end = text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start : end + 1])
    except Exception:
        logger.warning("[llm_json] failed to parse JSON from LLM response", exc_info=True)
    return None
