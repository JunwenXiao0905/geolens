from abc import ABC, abstractmethod
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
import asyncio
from typing import TYPE_CHECKING

from ai_webgis_agent.schemas import ClarificationOption, RuntimeEvent

if TYPE_CHECKING:
    from ai_webgis_agent.lib.selection import ToolSelection


@dataclass
class PendingClarification:
    clarification_id: str
    question: str
    options: list[ClarificationOption]
    selections: dict[str, "ToolSelection"]
    consumed: bool = False


@dataclass
class RunRecord:
    run_id: str
    message: str
    uploaded_dataset_ids: list[str] = field(default_factory=list)
    last_loaded_dataset_id: str | None = None  # 最近加载的数据集 ID
    events: list[RuntimeEvent] = field(default_factory=list)
    complete: bool = False
    pending_clarification: PendingClarification | None = None
    condition: asyncio.Condition = field(default_factory=asyncio.Condition)


class RunRepository(ABC):
    """Abstract repository for run state management."""

    @abstractmethod
    def create(self, message: str, uploaded_dataset_ids: list[str] | None = None) -> RunRecord:
        """Create a new run record."""
        ...

    @abstractmethod
    def get(self, run_id: str) -> RunRecord | None:
        """Get a run record by ID."""
        ...

    @abstractmethod
    async def append_event(self, run_id: str, event: RuntimeEvent) -> None:
        """Append an event to a run record."""
        ...

    @abstractmethod
    def append_event_sync(self, run_id: str, event: RuntimeEvent) -> None:
        """Synchronously append an event to a run record (for streaming callbacks)."""
        ...

    @abstractmethod
    def set_pending_clarification(
        self,
        run_id: str,
        question: str,
        options: list[ClarificationOption],
        selections: dict[str, "ToolSelection"],
    ) -> str:
        """Set pending clarification for a run."""
        ...

    @abstractmethod
    def consume_clarification(
        self, run_id: str, clarification_id: str, option_id: str
    ) -> "ToolSelection":
        """Consume and return the selected clarification option."""
        ...

    @abstractmethod
    async def stream_events(
        self, run_id: str, after: int = 0
    ) -> AsyncIterator[RuntimeEvent]:
        """Stream events from a run record."""
        ...

    @abstractmethod
    def set_last_loaded_dataset(self, run_id: str, dataset_id: str) -> None:
        """Set the last loaded dataset ID for context tracking."""
        ...