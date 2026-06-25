import asyncio
import uuid
from collections.abc import AsyncIterator

from ai_webgis_agent.repositories import PendingClarification, RunRecord, RunRepository
from ai_webgis_agent.schemas import ClarificationOption, RuntimeEvent
from ai_webgis_agent.lib.selection import ToolSelection


TERMINAL_EVENT_TYPES = {"done", "error"}


class InMemoryRunRepository(RunRepository):
    """In-memory implementation of RunRepository."""

    def __init__(self) -> None:
        self._runs: dict[str, RunRecord] = {}

    def create(
        self, message: str, uploaded_dataset_ids: list[str] | None = None
    ) -> RunRecord:
        run_id = uuid.uuid4().hex
        record = RunRecord(
            run_id=run_id,
            message=message,
            uploaded_dataset_ids=list(uploaded_dataset_ids or []),
        )
        self._runs[run_id] = record
        return record

    def get(self, run_id: str) -> RunRecord | None:
        return self._runs.get(run_id)

    async def append_event(self, run_id: str, event: RuntimeEvent) -> None:
        import time
        timestamp = time.strftime("%H:%M:%S")
        print(f"[{timestamp}] APPEND_EVENT: run_id={run_id[:8]}, event_type={event.type}")
        record = self._runs[run_id]
        async with record.condition:
            record.events.append(event)
            if event.type in TERMINAL_EVENT_TYPES:
                record.complete = True
            record.condition.notify_all()
            print(f"[{timestamp}] APPEND_EVENT: notified all, total_events={len(record.events)}")

    def append_event_sync(self, run_id: str, event: RuntimeEvent) -> None:
        """Synchronously append event (for streaming callbacks in async context)."""
        record = self._runs[run_id]
        record.events.append(event)
        if event.type in TERMINAL_EVENT_TYPES:
            record.complete = True

    def set_pending_clarification(
        self,
        run_id: str,
        question: str,
        options: list[ClarificationOption],
        selections: dict[str, ToolSelection],
    ) -> str:
        record = self._runs[run_id]
        clarification_id = uuid.uuid4().hex
        record.pending_clarification = PendingClarification(
            clarification_id=clarification_id,
            question=question,
            options=options,
            selections=selections,
        )
        return clarification_id

    def consume_clarification(
        self, run_id: str, clarification_id: str, option_id: str
    ) -> ToolSelection:
        record = self._runs[run_id]
        pending = record.pending_clarification
        if pending is None:
            raise ValueError("没有待回答的澄清问题")
        if pending.consumed or pending.clarification_id != clarification_id:
            raise ValueError("澄清问题已过期")
        try:
            selection = pending.selections[option_id]
        except KeyError as exc:
            raise ValueError("澄清选项无效") from exc

        pending.consumed = True
        record.pending_clarification = None
        return selection

    async def stream_events(
        self, run_id: str, after: int = 0
    ) -> AsyncIterator[RuntimeEvent]:
        import time
        timestamp = time.strftime("%H:%M:%S")
        print(f"[{timestamp}] STREAM: stream_events started, run_id={run_id[:8]}, after={after}")

        record = self._runs[run_id]
        index = max(after, 0)

        while True:
            # Check for new events without blocking first
            if index < len(record.events):
                next_events = record.events[index:]
                index = len(record.events)
                print(f"[{timestamp}] STREAM: yielding {len(next_events)} events, index now={index}")

                for event in next_events:
                    yield event

                # Check if complete after yielding all events
                if record.complete and index >= len(record.events):
                    print(f"[{timestamp}] STREAM: complete, breaking")
                    break
                continue

            # No new events - wait with timeout to allow periodic checks
            async with record.condition:
                try:
                    await asyncio.wait_for(record.condition.wait(), timeout=0.1)
                except asyncio.TimeoutError:
                    # Timeout - check again without notification
                    pass

                # Check again after potential notification or timeout
                if index < len(record.events):
                    continue

                # Check if workflow is complete
                if record.complete and index >= len(record.events):
                    print(f"[{timestamp}] STREAM: complete after wait, breaking")
                    break

    def set_last_loaded_dataset(self, run_id: str, dataset_id: str) -> None:
        """Set the last loaded dataset ID."""
        record = self._runs[run_id]
        record.last_loaded_dataset_id = dataset_id