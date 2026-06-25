"""Session module: Conversation history management API."""

from fastapi import APIRouter, HTTPException, status

from ai_webgis_agent.dependencies import SessionRepoDep
from ai_webgis_agent.repositories import SessionRepository
from ai_webgis_agent.schemas.session import SessionState, HistoryMessageResponse

router = APIRouter(prefix="/session", tags=["session"])


@router.get("/{session_id}", response_model=SessionState)
async def get_session(
    session_id: str,
    session_repo: SessionRepository = SessionRepoDep,
) -> SessionState:
    """Get session conversation history."""
    record = session_repo.get(session_id)
    if not record:
        # Return empty session
        return SessionState(
            session_id=session_id,
            messages=[],
            created_at=None,
            last_activity_at=None,
        )

    return SessionState(
        session_id=record.session_id,
        messages=[
            HistoryMessageResponse(
                role=msg.role,
                content=msg.content,
                tool_calls_summary=msg.tool_calls_summary,
                timestamp=msg.timestamp,
            )
            for msg in record.messages
        ],
        created_at=record.created_at,
        last_activity_at=record.last_activity_at,
    )


@router.delete("/{session_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_session(
    session_id: str,
    session_repo: SessionRepository = SessionRepoDep,
) -> None:
    """Clear session conversation history."""
    session_repo.clear(session_id)