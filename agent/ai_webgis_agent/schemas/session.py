"""Session and history message schemas for conversation tracking."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from pydantic import BaseModel


@dataclass
class HistoryMessage:
    """A single message in conversation history."""
    role: Literal["user", "assistant"]
    content: str
    tool_calls_summary: str | None = None  # e.g., "loaded: haidian_boundary"
    timestamp: datetime = field(default_factory=lambda: datetime.utcnow())


@dataclass
class SessionRecord:
    """Record of a conversation session."""
    session_id: str
    messages: list[HistoryMessage] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.utcnow())
    last_activity_at: datetime = field(default_factory=lambda: datetime.utcnow())


# Pydantic models for API responses
class HistoryMessageResponse(BaseModel):
    """API response model for a history message."""
    role: Literal["user", "assistant"]
    content: str
    tool_calls_summary: str | None = None
    timestamp: datetime


class SessionState(BaseModel):
    """API response model for session state."""
    session_id: str
    messages: list[HistoryMessageResponse]
    created_at: datetime | None = None
    last_activity_at: datetime | None = None


# Configuration constants
MAX_HISTORY_TURNS = 10  # Each turn = 1 user + 1 assistant
SESSION_TTL_SECONDS = 24 * 60 * 60  # 24 hours