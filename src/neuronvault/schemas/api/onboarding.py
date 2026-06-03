"""
NeuronVault — Onboarding API Schemas
======================================
Pydantic v2 schemas for the first-run onboarding REST API.
"""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class OnboardingStateResponse(BaseModel):
    """GET /api/v1/onboarding/status response."""
    model_config = ConfigDict(from_attributes=True)

    completed: bool
    current_step: int  # 1–6
    workspace_id: str | None = None
    workspace_name: str | None = None
    skipped: bool = False
    created_at: str | None = None
    completed_at: str | None = None


class OnboardingCompleteRequest(BaseModel):
    """POST /api/v1/onboarding/complete request."""
    workspace_id: str | None = Field(
        default=None,
        description="The workspace the user set up during onboarding.",
    )
    skipped: bool = Field(
        default=False,
        description="True if the user clicked Skip instead of completing all steps.",
    )


class OnboardingCompleteResponse(BaseModel):
    """POST /api/v1/onboarding/complete response."""
    ok: bool = True
    workspace_id: str | None = None
    redirect_to: str  # e.g. "/workspace/{id}/dashboard" or "/"


class OnboardingStepRequest(BaseModel):
    """POST /api/v1/onboarding/step — update current step."""
    step: int = Field(ge=1, le=6)


class DemoWorkspaceResponse(BaseModel):
    """GET /api/v1/onboarding/demo-workspace response."""
    suggested_path: str        # e.g. C:\Users\alice\Downloads
    exists: bool
    estimated_file_count: int | None = None
    display_name: str          # e.g. "Downloads"
