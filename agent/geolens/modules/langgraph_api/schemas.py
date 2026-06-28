"""LangGraph API request/response schemas."""

from pydantic import BaseModel
from typing import Any


class ResumeCommand(BaseModel):
    """Resume command for continuing an interrupted graph."""

    resume: Any  # String or dict — the value to resume with


class RunRequest(BaseModel):
    """创建 run 的请求."""

    input: dict[str, Any]
    command: ResumeCommand | None = None
    # Frontend-generated id for the user's message in this run. Stored on the
    # user timeline entry so the optimistic bubble and the echoed entry share
    # an id (no duplicate on live; correct ordering on reload).
    message_id: str | None = None


class HistoryRequest(BaseModel):
    """获取历史的请求."""

    limit: int = 10
    before: str | None = None


class ThreadStateResponse(BaseModel):
    """Thread state 响应."""

    values: dict[str, Any]
    next: list[str]
    created_at: str | None = None


class ThreadCreateResponse(BaseModel):
    """Thread 创建响应."""

    thread_id: str
    created_at: str