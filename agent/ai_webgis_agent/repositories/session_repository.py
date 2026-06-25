"""Abstract SessionRepository interface for conversation history management."""

from abc import ABC, abstractmethod

from ai_webgis_agent.schemas.session import HistoryMessage, SessionRecord


class SessionRepository(ABC):
    """Abstract repository for managing conversation sessions."""

    @abstractmethod
    def create(self, session_id: str) -> SessionRecord:
        """Create a new session record."""
        pass

    @abstractmethod
    def get(self, session_id: str) -> SessionRecord | None:
        """Get session by ID, returns None if expired or not found."""
        pass

    @abstractmethod
    def append_message(self, session_id: str, message: HistoryMessage) -> None:
        """Append a message to session history."""
        pass

    @abstractmethod
    def get_history(
        self, session_id: str, max_turns: int = 10
    ) -> list[HistoryMessage]:
        """Get conversation history, truncated to max_turns."""
        pass

    @abstractmethod
    def clear(self, session_id: str) -> None:
        """Clear all messages in a session."""
        pass

    @abstractmethod
    def delete_expired(self, ttl_seconds: int = 86400) -> int:
        """Delete expired sessions, returns count of deleted."""
        pass

    @abstractmethod
    def delete(self, session_id: str) -> bool:
        """Delete a session by ID, returns True if deleted."""
        pass