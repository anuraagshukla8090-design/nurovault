"""
NeuronVault — Chat API Schemas
================================
Pydantic v2 request/response schemas for the conversational retrieval layer.

Design:
- ChatMessageRequest: what the user sends
- ChatResponse: structured response with message + optional results + optional action preview
- All action previews carry a `workflow_hint` that tells the frontend exactly
  which existing API to call if the user confirms — no new mutation endpoints.
"""

from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


# ── Request schemas ───────────────────────────────────────────────────────────


class ChatMessageRequest(BaseModel):
    """POST /workspaces/{id}/chat request body."""

    message: Annotated[
        str,
        Field(
            min_length=1,
            max_length=2000,
            description="The user's natural language message.",
            examples=[
                "find auth-related files",
                "show duplicate screenshots",
                "organize bank statements",
            ],
        ),
    ]
    session_id: Annotated[
        str | None,
        Field(
            default=None,
            description="Existing session ID to continue a conversation. Omit to start a new session.",
        ),
    ] = None
    context: Annotated[
        dict[str, Any] | None,
        Field(
            default=None,
            description="Optional caller context (e.g. currently viewed file_id).",
        ),
    ] = None


# ── Sub-schemas ───────────────────────────────────────────────────────────────


class ChatFileResult(BaseModel):
    """A single file result surfaced by the retrieval engine."""
    model_config = ConfigDict(from_attributes=True)

    file_id: str
    file_name: str
    file_path: str
    snippet: str  # Relevant text excerpt
    score: float
    retrieval_source: str  # "keyword" | "semantic" | "hybrid" | "metadata"


class WorkflowHint(BaseModel):
    """Tells the frontend exactly which existing API to call on confirmation."""

    api: str  # "rename" | "organization" | "search"
    action: str  # e.g. "createSession", "analyze"
    params: dict[str, Any] = Field(default_factory=dict)  # Params to pass to the API call
    description: str  # Human-readable explanation for the audit trail


class ChatActionPreview(BaseModel):
    """A workspace action surfaced by intent detection.

    The engine never executes this action — it only constructs the preview.
    The frontend shows a confirmation card; on confirm, calls the workflow_hint API.
    """

    action_type: str  # "rename_files" | "organize_folder" | "find_duplicates" | "group_files"
    title: str
    description: str
    affected_file_ids: list[str]
    affected_file_names: list[str]
    estimated_file_count: int
    requires_confirmation: bool = True
    reversible: bool = True  # Always True — all writes go through undo-capable workflow
    workflow_hint: WorkflowHint
    confidence: float = Field(ge=0.0, le=1.0)


class ParsedIntentSchema(BaseModel):
    """Diagnostic: what the intent parser extracted from the message."""

    intent_type: str
    query: str
    confidence: float
    filters: dict[str, Any] = Field(default_factory=dict)


class RetrievalDiagnosticsSchema(BaseModel):
    """Diagnostic: what retrieval pipeline was used."""

    effective_mode: str
    semantic_available: bool
    total_hits: int
    retrieval_time_ms: float


# ── Response schemas ──────────────────────────────────────────────────────────


class ChatResponse(BaseModel):
    """POST /workspaces/{id}/chat response."""

    session_id: str
    turn_id: str
    message: str  # Natural language assistant message
    result_type: str  # "search_results" | "action_preview" | "info" | "error"
    files: list[ChatFileResult] = Field(default_factory=list)
    action_preview: ChatActionPreview | None = None
    confidence: float = Field(ge=0.0, le=1.0)
    query_echo: str  # The user's original message, echoed for context
    intent: ParsedIntentSchema
    retrieval_diagnostics: RetrievalDiagnosticsSchema | None = None
    llm_enhanced: bool = False  # True when LLM enriched the message text


class ChatTurnSchema(BaseModel):
    """A single stored conversation turn."""
    model_config = ConfigDict(from_attributes=True)

    turn_id: str
    session_id: str
    workspace_id: str
    user_message: str
    assistant_message: str
    result_type: str
    file_count: int
    has_action_preview: bool
    created_at: str


class ChatHistoryResponse(BaseModel):
    """GET /workspaces/{id}/chat/history response."""

    session_id: str
    workspace_id: str
    turns: list[ChatTurnSchema]
    total_turns: int
