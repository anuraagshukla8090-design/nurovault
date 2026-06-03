"""
NeuronVault — Chat Use Cases
=============================
Application-layer coordinator for workspace conversational retrieval.

Orchestrates:
    1. Session management (create or resume via ChatSessionStore)
    2. Delegates to ConversationalRetrievalEngine
    3. Persists each turn to SQLite
    4. Returns a fully typed ChatResponse schema

Design rules:
    - This use case never calls write/mutation APIs directly.
    - All action previews pass through — the frontend calls existing APIs.
    - The session store handles persistence transparently.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from neuronvault.core.logging import get_logger
from neuronvault.infrastructure.intelligence.conversational_engine import (
    ChatEngineResult,
    ConversationalRetrievalEngine,
)
from neuronvault.infrastructure.intelligence.chat_session_store import ChatSessionStore
from neuronvault.schemas.api.chat import (
    ChatActionPreview,
    ChatFileResult,
    ChatHistoryResponse,
    ChatResponse,
    ChatTurnSchema,
    ParsedIntentSchema,
    RetrievalDiagnosticsSchema,
    WorkflowHint,
)

logger = get_logger(__name__)


class WorkspaceChatUseCase:
    """Process a single user message in the context of a workspace.

    Usage (per-request):
        use_case = WorkspaceChatUseCase(engine, session_store, db_session)
        response = await use_case.execute(workspace_id, message, session_id)
    """

    def __init__(
        self,
        engine: ConversationalRetrievalEngine,
        session_store: ChatSessionStore,
        db_session: AsyncSession,
    ) -> None:
        self._engine = engine
        self._store = session_store
        self._db = db_session

    async def execute(
        self,
        workspace_id: str,
        message: str,
        session_id: str | None = None,
        context: dict[str, Any] | None = None,
    ) -> ChatResponse:
        """Process a user message and return a structured ChatResponse."""

        # Resolve or create session
        sid = session_id or self._store.new_session_id()

        logger.info(
            "chat.processing",
            workspace_id=workspace_id,
            session_id=sid,
            message_len=len(message),
        )

        # Delegate to the engine
        engine_result: ChatEngineResult = await self._engine.process(
            workspace_id=workspace_id,
            message=message,
            context=context,
        )

        # Map engine result → API schema
        files = [
            ChatFileResult(
                file_id=f.file_id,
                file_name=f.file_name,
                file_path=f.file_path,
                snippet=f.snippet,
                score=f.score,
                retrieval_source=f.retrieval_source,
            )
            for f in engine_result.files
        ]

        action_preview = None
        if engine_result.action_preview is not None:
            ap = engine_result.action_preview
            action_preview = ChatActionPreview(
                action_type=ap.action_type,
                title=ap.title,
                description=ap.description,
                affected_file_ids=ap.affected_file_ids,
                affected_file_names=ap.affected_file_names,
                estimated_file_count=len(ap.affected_file_ids),
                requires_confirmation=True,
                reversible=ap.reversible,
                workflow_hint=WorkflowHint(**ap.workflow_hint),
                confidence=ap.confidence,
            )

        # Re-parse intent for the schema (engine stores it internally)
        from neuronvault.infrastructure.intelligence.intent_parser import IntentParser
        parsed = IntentParser().parse(message)
        intent_schema = ParsedIntentSchema(
            intent_type=parsed.intent_type,
            query=parsed.query,
            confidence=parsed.confidence,
            filters=parsed.filters,
        )

        diag = RetrievalDiagnosticsSchema(
            effective_mode=engine_result.effective_mode,
            semantic_available=engine_result.semantic_available,
            total_hits=len(files),
            retrieval_time_ms=engine_result.retrieval_time_ms,
        )

        response = ChatResponse(
            session_id=sid,
            turn_id=str(uuid.uuid4()),
            message=engine_result.message,
            result_type=engine_result.result_type,
            files=files,
            action_preview=action_preview,
            confidence=engine_result.confidence,
            query_echo=message,
            intent=intent_schema,
            retrieval_diagnostics=diag,
            llm_enhanced=engine_result.llm_enhanced,
        )

        # Persist turn to SQLite
        await self._store.append_turn(
            self._db,
            session_id=sid,
            workspace_id=workspace_id,
            user_message=message,
            assistant_message=engine_result.message,
            result_type=engine_result.result_type,
            file_count=len(files),
            has_action_preview=action_preview is not None,
        )

        return response


class GetChatHistoryUseCase:
    """Retrieve stored chat turns for a session."""

    def __init__(
        self,
        session_store: ChatSessionStore,
        db_session: AsyncSession,
    ) -> None:
        self._store = session_store
        self._db = db_session

    async def execute(
        self,
        workspace_id: str,
        session_id: str,
        limit: int = 50,
    ) -> ChatHistoryResponse:
        turns = await self._store.get_session_history(
            self._db,
            session_id=session_id,
            workspace_id=workspace_id,
            limit=limit,
        )
        turn_schemas = [
            ChatTurnSchema(
                turn_id=t.turn_id,
                session_id=t.session_id,
                workspace_id=t.workspace_id,
                user_message=t.user_message,
                assistant_message=t.assistant_message,
                result_type=t.result_type,
                file_count=t.file_count,
                has_action_preview=t.has_action_preview,
                created_at=t.created_at.isoformat(),
            )
            for t in turns
        ]
        return ChatHistoryResponse(
            session_id=session_id,
            workspace_id=workspace_id,
            turns=turn_schemas,
            total_turns=len(turn_schemas),
        )
