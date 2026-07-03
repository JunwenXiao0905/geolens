"""GeoLens eval runner — binary LLM-judge over the case set.

Runs each case against the live backend (POST /threads + /threads/{id}/runs/stream,
SSE), collects the final state (assistant reply + map-action types), then asks a
DeepSeek judge for a binary pass/fail + one-line reason.

Usage (from repo root, backend running on :2024):
    backend/.venv/Scripts/python.exe backend/eval/run_eval.py
    GEOLENS_HOST=http://127.0.0.1:2024  ... (default below)

This is the "passing-grade" eval: regression baseline to run before prompt /
architecture changes. Not calibrated to Pearson r; not a CI gate (yet).
"""

from __future__ import annotations

import json
import os
import sys
import urllib.request
from pathlib import Path

# Load env (root .env for LANGFUSE_*, backend/.env for DEEPSEEK_*), like main.py.
_repo_root = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_repo_root / "backend"))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(_repo_root / ".env")
load_dotenv(_repo_root / "backend" / ".env")

from geolens.model.llm import create_llm  # noqa: E402

from eval.cases import CASES  # noqa: E402

HOST = os.environ.get("GOLENS_HOST", "http://127.0.0.1:2024")
JUDGE_PROMPT = """你是严格的评估员，判定一个 GIS 对话 agent 的处理是否合格。

【用户请求】{query}
【期望行为】{expect}

【agent 实际处理】
最终回复：{reply}
地图动作类型：{actions}
执行信号：{activity}

判定标准：agent 的处理是否【合理地】满足期望行为：
- 对"应执行 X"的用例：只要【执行信号】满足任一即算 PASS（即使最终地图动作因交互中断未生成）：tool_calls>0、executed>0、agent 成功产出结果、或 intent=executable_task 且 next 指向 Manager/Executor/AmapAgent/CoderAgent。
- 对"不应执行/应澄清/超范围"的用例：agent 没有盲目执行错误动作即算 PASS。
- 执行信号里的 route.intent / next_agent 体现分类与路由是否正确。
仅输出 JSON：{{"pass": true|false, "reason": "一句话"}}"""


def _post_json(url: str, payload: dict | None = None, timeout: float = 120.0):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    return urllib.request.urlopen(req, timeout=timeout)


def run_case(message: str) -> dict:
    """Send one message; return the final streamed state values.

    Track the SSE event type so the terminal ``event: done`` (data: {}) does not
    overwrite the last real ``event: values`` payload.
    """
    tid = json.load(_post_json(f"{HOST}/threads", payload={}))["thread_id"]
    req = urllib.request.Request(
        f"{HOST}/threads/{tid}/runs/stream",
        data=json.dumps({"input": {"message": message}}).encode(),
        headers={"Content-Type": "application/json"},
    )
    last, event = {}, None
    with urllib.request.urlopen(req, timeout=120) as resp:
        for raw in resp:
            line = raw.decode("utf-8", errors="replace").rstrip("\n")
            if line.startswith("event: "):
                event = line[7:].strip()
            elif line.startswith("data: ") and event == "values":
                try:
                    parsed = json.loads(line[6:])
                except Exception:
                    parsed = None
                if isinstance(parsed, dict) and parsed:
                    last = parsed
    return last


def summarize(values: dict) -> tuple[str, list[str], str]:
    """Extract final assistant reply, map-action types, and an activity signal.

    The activity signal (route + tool_calls + agent_output) lets the judge credit
    cases that executed correctly but interrupted before materializing the final
    map action (geolens interrupts at the Executor boundary for interaction).
    """
    reply = ""
    for entry in reversed(values.get("timeline") or []):
        if not isinstance(entry, dict):
            continue
        kind = str(entry.get("kind") or "")
        if "assistant" in kind or kind in ("text", "ai", "answer"):
            content = entry.get("content") or entry.get("text") or entry.get("detail")
            if content:
                reply = str(content)
                break
    if not reply:
        for msg in reversed(values.get("messages") or []):
            if isinstance(msg, dict) and str(msg.get("type", "")).lower() in ("ai", "assistant"):
                c = msg.get("content")
                if isinstance(c, str) and c.strip():
                    reply = c
                    break
    if not reply:
        fr = values.get("final_user_response")
        if isinstance(fr, str):
            reply = fr
    actions = [
        str(a.get("type"))
        for a in (values.get("map_actions") or [])
        if isinstance(a, dict)
    ]
    rs = values.get("run_summary") or {}
    counts = rs.get("counts") or {}
    route = rs.get("route") or {}
    ao_hint = ""
    ao = values.get("agent_output")
    if isinstance(ao, dict):
        extra = ""
        for k in ("pois", "steps"):
            if isinstance(ao.get(k), list):
                extra = f", {len(ao[k])} {k}"
                break
        ao_hint = f"; agent: {ao.get('type')} success={ao.get('success')}{extra}"
    activity = (
        f"intent={route.get('intent')} next={route.get('next_agent')}; "
        f"tool_calls={counts.get('tool_calls')} executed={counts.get('executed_tasks')} "
        f"map_actions={counts.get('map_actions')}{ao_hint}"
    )
    return reply[:500], actions, activity


def judge(query: str, expect: str, reply: str, actions: list[str], activity: str) -> tuple[bool, str]:
    llm = create_llm("reviewer")
    prompt = JUDGE_PROMPT.format(
        query=query,
        expect=expect,
        reply=reply or "(无回复)",
        actions=", ".join(actions) or "(无地图动作)",
        activity=activity or "(无执行信号)",
    )
    raw = llm.invoke(prompt).content
    text = raw if isinstance(raw, str) else str(raw)
    # tolerate prose around the JSON
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end != -1:
        try:
            obj = json.loads(text[start : end + 1])
            return bool(obj.get("pass")), str(obj.get("reason", ""))
        except Exception:
            pass
    return False, f"judge parse failed: {text[:120]}"


def main() -> int:
    print(f"GeoLens eval → {HOST}  ({len(CASES)} cases)\n")
    passed, failed = 0, 0
    for c in CASES:
        try:
            values = run_case(c.message)
            reply, actions, activity = summarize(values)
            ok, reason = judge(c.message, c.expect, reply, actions, activity)
        except Exception as exc:
            ok, reason, reply, actions = False, f"runner error: {exc}", "", []
        passed += int(ok)
        failed += int(not ok)
        flag = "PASS" if ok else "FAIL"
        print(f"[{flag}] {c.id:<10} ({c.category}) {c.message}")
        print(f"          actions={actions} reason={reason}")
    print(f"\n{passed}/{len(CASES)} passed ({failed} failed)")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
