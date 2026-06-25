"""In-memory implementation of SessionRepository."""

import asyncio
from datetime import datetime, timedelta

from ai_webgis_agent.repositories.session_repository import SessionRepository
from ai_webgis_agent.schemas.session import (
    HistoryMessage,
    SessionRecord,
    MAX_HISTORY_TURNS,
    SESSION_TTL_SECONDS,
)


class InMemorySessionRepository(SessionRepository):
    """In-memory session storage with TTL expiration."""

    def __init__(self):
        self._sessions: dict[str, SessionRecord] = {}
        self._lock = asyncio.Lock()

    def create(self, session_id: str) -> SessionRecord:
        """Create a new session record."""
        session = SessionRecord(session_id=session_id)
        self._sessions[session_id] = session
        return session

    def get(self, session_id: str) -> SessionRecord | None:
        """Get session by ID, returns None if expired or not found."""
        session = self._sessions.get(session_id)
        if not session:
            return None

        # Check TTL
        if datetime.utcnow() - session.last_activity_at > timedelta(
            seconds=SESSION_TTL_SECONDS
        ):
            # Expired - delete and return None
            del self._sessions[session_id]
            return None

        return session

    def append_message(self, session_id: str, message: HistoryMessage) -> None:
        """Append a message to session history."""
        import time
        timestamp = time.strftime("%H:%M:%S")
        session = self._sessions.get(session_id)
        if not session:
            # Auto-create if not exists
            print(f"[{timestamp}] SESSION_REPO: auto-creating session {session_id}")
            session = self.create(session_id)

        session.messages.append(message)
        session.last_activity_at = datetime.utcnow()
        print(f"[{timestamp}] SESSION_REPO: appended message to {session_id}, role={message.role}, total_messages={len(session.messages)}")

    def get_history(
        self, session_id: str, max_turns: int = MAX_HISTORY_TURNS
    ) -> list[HistoryMessage]:
        """Get conversation history, truncated to max_turns."""
        import time
        timestamp = time.strftime("%H:%M:%S")
        session = self.get(session_id)
        if not session:
            print(f"[{timestamp}] SESSION_REPO: get_history {session_id} - session not found, returning []")
            return []

        # Each turn is user + assistant, so max_turns * 2 messages
        max_messages = max_turns * 2
        history = session.messages[-max_messages:] if len(session.messages) > max_messages else session.messages
        print(f"[{timestamp}] SESSION_REPO: get_history {session_id} - returning {len(history)} messages (total={len(session.messages)})")
        return history

    def clear(self, session_id: str) -> None:
        """Clear all messages in a session."""
        session = self._sessions.get(session_id)
        if session:
            session.messages = []
            session.last_activity_at = datetime.utcnow()

    def delete_expired(self, ttl_seconds: int = SESSION_TTL_SECONDS) -> int:
        """Delete expired sessions, returns count of deleted."""
        now = datetime.utcnow()
        expired_ids = [
            sid
            for sid, session in self._sessions.items()
            if now - session.last_activity_at > timedelta(seconds=ttl_seconds)
        ]

        for sid in expired_ids:
            del self._sessions[sid]

        return len(expired_ids)

    def delete(self, session_id: str) -> bool:
        """Delete a session by ID, returns True if deleted."""
        if session_id in self._sessions:
            del self._sessions[session_id]
            return True
        return False