"""
NeuronVault — Onboarding REST API
===================================
Manages first-run onboarding state.

The onboarding state is stored in a single-row `onboarding_state` table.
One row per installation — no workspace scoping.

Endpoints:
  GET  /onboarding/status          → current step, completed flag
  POST /onboarding/step            → update current step (frontend calls as user navigates)
  POST /onboarding/complete        → mark onboarding finished
  POST /onboarding/reset           → reset to step 1 (Settings UI: "Reset onboarding")
  GET  /onboarding/demo-workspace  → suggest the user's Downloads folder as demo

Design: fully local, no LLM, no external network calls.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException, status
from sqlalchemy import text

from neuronvault.core.logging import get_logger
from neuronvault.infrastructure.database.engine import get_session
from neuronvault.schemas.api.onboarding import (
    DemoWorkspaceResponse,
    OnboardingCompleteRequest,
    OnboardingCompleteResponse,
    OnboardingStateResponse,
    OnboardingStepRequest,
)

logger = get_logger(__name__)

router = APIRouter(prefix="/onboarding", tags=["Onboarding"])


# ── DB helpers ────────────────────────────────────────────────────────────────


async def _get_or_create_state(session) -> dict:
    """Return the onboarding state row, creating defaults if absent."""
    result = await session.execute(
        text("SELECT * FROM onboarding_state LIMIT 1")
    )
    row = result.mappings().first()
    if row:
        return dict(row)

    # First-ever launch — create defaults
    from datetime import datetime, timezone
    now = datetime.now(tz=timezone.utc).isoformat()
    await session.execute(
        text(
            "INSERT INTO onboarding_state (completed, current_step, skipped, created_at) "
            "VALUES (0, 1, 0, :now)"
        ),
        {"now": now},
    )
    await session.commit()
    return {"completed": 0, "current_step": 1, "skipped": 0,
            "workspace_id": None, "workspace_name": None,
            "created_at": now, "completed_at": None}


# ── Routes ────────────────────────────────────────────────────────────────────


@router.get(
    "/status",
    response_model=OnboardingStateResponse,
    summary="Get onboarding status",
)
async def get_onboarding_status() -> OnboardingStateResponse:
    """Return the current onboarding state (step number, completed flag)."""
    async with get_session() as session:
        state = await _get_or_create_state(session)

    return OnboardingStateResponse(
        completed=bool(state["completed"]),
        current_step=state["current_step"],
        workspace_id=state.get("workspace_id"),
        workspace_name=state.get("workspace_name"),
        skipped=bool(state.get("skipped", 0)),
        created_at=state.get("created_at"),
        completed_at=state.get("completed_at"),
    )


@router.post(
    "/step",
    response_model=OnboardingStateResponse,
    summary="Update current onboarding step",
)
async def update_onboarding_step(body: OnboardingStepRequest) -> OnboardingStateResponse:
    """Called by the frontend as the user navigates between onboarding steps."""
    async with get_session() as session:
        await session.execute(
            text("UPDATE onboarding_state SET current_step = :step"),
            {"step": body.step},
        )
        await session.commit()
        state = await _get_or_create_state(session)

    return OnboardingStateResponse(
        completed=bool(state["completed"]),
        current_step=state["current_step"],
        workspace_id=state.get("workspace_id"),
        workspace_name=state.get("workspace_name"),
        skipped=bool(state.get("skipped", 0)),
    )


@router.post(
    "/complete",
    response_model=OnboardingCompleteResponse,
    summary="Mark onboarding as completed",
)
async def complete_onboarding(body: OnboardingCompleteRequest) -> OnboardingCompleteResponse:
    """Mark onboarding done. Called on the final step or when user skips."""
    from datetime import datetime, timezone
    now = datetime.now(tz=timezone.utc).isoformat()

    async with get_session() as session:
        # Fetch workspace name if workspace_id provided
        workspace_name: str | None = None
        if body.workspace_id:
            res = await session.execute(
                text("SELECT name FROM workspaces WHERE id = :wid LIMIT 1"),
                {"wid": body.workspace_id},
            )
            row = res.fetchone()
            if row:
                workspace_name = row[0]

        await session.execute(
            text(
                "UPDATE onboarding_state SET "
                "completed = 1, skipped = :skipped, "
                "workspace_id = :wid, workspace_name = :wname, "
                "completed_at = :now, current_step = 6"
            ),
            {
                "skipped": int(body.skipped),
                "wid": body.workspace_id,
                "wname": workspace_name,
                "now": now,
            },
        )
        await session.commit()

    redirect = (
        f"/workspace/{body.workspace_id}/dashboard"
        if body.workspace_id
        else "/"
    )

    logger.info(
        "onboarding.completed",
        workspace_id=body.workspace_id,
        skipped=body.skipped,
    )

    return OnboardingCompleteResponse(
        ok=True,
        workspace_id=body.workspace_id,
        redirect_to=redirect,
    )


@router.post(
    "/reset",
    response_model=OnboardingStateResponse,
    summary="Reset onboarding to step 1",
)
async def reset_onboarding() -> OnboardingStateResponse:
    """Reset onboarding state — used from Settings > General > Reset onboarding."""
    async with get_session() as session:
        await session.execute(
            text(
                "UPDATE onboarding_state SET "
                "completed = 0, skipped = 0, current_step = 1, "
                "workspace_id = NULL, workspace_name = NULL, completed_at = NULL"
            )
        )
        await session.commit()
        state = await _get_or_create_state(session)

    logger.info("onboarding.reset")

    return OnboardingStateResponse(
        completed=bool(state["completed"]),
        current_step=state["current_step"],
        workspace_id=None,
        workspace_name=None,
        skipped=False,
    )


@router.get(
    "/demo-workspace",
    response_model=DemoWorkspaceResponse,
    summary="Suggest a demo workspace path (Downloads folder)",
)
async def get_demo_workspace() -> DemoWorkspaceResponse:
    """Return the user's Downloads folder as the recommended demo workspace.

    Falls back to Documents, then Desktop if Downloads doesn't exist.
    """
    # Standard downloads paths per platform
    if sys.platform == "win32":
        candidates = [
            Path.home() / "Downloads",
            Path.home() / "Documents",
            Path.home() / "Desktop",
        ]
    elif sys.platform == "darwin":
        candidates = [
            Path.home() / "Downloads",
            Path.home() / "Documents",
            Path.home() / "Desktop",
        ]
    else:
        candidates = [
            Path.home() / "Downloads",
            Path.home() / "Documents",
        ]

    for candidate in candidates:
        if candidate.exists():
            # Estimate file count (non-recursive, fast)
            try:
                file_count = sum(1 for _ in candidate.iterdir() if _.is_file())
            except PermissionError:
                file_count = None

            return DemoWorkspaceResponse(
                suggested_path=str(candidate),
                exists=True,
                estimated_file_count=file_count,
                display_name=candidate.name,
            )

    # Fallback — home directory
    return DemoWorkspaceResponse(
        suggested_path=str(Path.home()),
        exists=True,
        estimated_file_count=None,
        display_name="Home",
    )
