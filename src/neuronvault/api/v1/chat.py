"""
NeuronVault — Chat API Router
==============================
REST endpoints for the conversational retrieval layer.

Endpoints:
    POST /api/v1/workspaces/{workspace_id}/chat
        → Process a user message, return ChatResponse
    GET  /api/v1/workspaces/{workspace_id}/chat/history
        → List stored chat turns for a session

Design rules (same as all NeuronVault routes):
    - Zero intelligence logic — all delegated to use cases.
    - No direct infrastructure imports.
    - Use cases injected via FastAPI Depends.
    - All responses validated by Pydantic schemas.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.application.use_cases.chat_use_cases import (
    GetChatHistoryUseCase,
    WorkspaceChatUseCase,
)
from neuronvault.infrastructure.database.engine import get_db_session
from neuronvault.schemas.api.chat import (
    ChatHistoryResponse,
    ChatMessageRequest,
    ChatResponse,
)

router = APIRouter(prefix="/workspaces/{workspace_id}/chat", tags=["chat"])


# ── Dependency factories ──────────────────────────────────────────────────────


def _get_chat_use_case(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> WorkspaceChatUseCase:
    container = request.app.state.container
    return container.chat_use_case(session)


def _get_history_use_case(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> GetChatHistoryUseCase:
    container = request.app.state.container
    return container.get_chat_history_use_case(session)


# ── Routes ────────────────────────────────────────────────────────────────────


@router.post(
    "",
    response_model=ChatResponse,
    summary="Send a chat message",
    description=(
        "Process a natural-language message and return a retrieval-grounded response. "
        "Supports search, duplicate detection, organize previews, and rename previews. "
        "All action previews require explicit user confirmation before any workflow is triggered. "
        "Session ID is returned in the response and should be passed back for follow-up messages."
    ),
)
async def send_chat_message(
    workspace_id: str,
    body: ChatMessageRequest,
    use_case: WorkspaceChatUseCase = Depends(_get_chat_use_case),
) -> ChatResponse:
    return await use_case.execute(
        workspace_id=workspace_id,
        message=body.message,
        session_id=body.session_id,
        context=body.context,
    )


@router.get(
    "/history",
    response_model=ChatHistoryResponse,
    summary="Get chat history",
    description=(
        "Retrieve stored conversation turns for a given session. "
        "History is persisted to SQLite and survives server restarts."
    ),
)
async def get_chat_history(
    workspace_id: str,
    session_id: str = Query(..., description="Session ID to retrieve history for"),
    limit: int = Query(default=50, ge=1, le=200, description="Maximum turns to return"),
    use_case: GetChatHistoryUseCase = Depends(_get_history_use_case),
) -> ChatHistoryResponse:
    return await use_case.execute(
        workspace_id=workspace_id,
        session_id=session_id,
        limit=limit,
    )
