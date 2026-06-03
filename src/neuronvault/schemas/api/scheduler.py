"""
NeuronVault — Scheduler API Schemas
=====================================
Pydantic v2 request/response schemas for the Long-Running Agent Runtime.
"""

from __future__ import annotations

from typing import Annotated, Any
from pydantic import BaseModel, ConfigDict, Field


# ── Request schemas ───────────────────────────────────────────────────────────


class ScheduleSpecRequest(BaseModel):
    schedule_type: Annotated[str, Field(description="cron | interval | once | event_driven")]
    cron: str | None = None
    interval_seconds: Annotated[int | None, Field(default=None, ge=60)] = None
    trigger_event: str | None = None
    file_pattern: str | None = None
    cooldown_seconds: Annotated[int, Field(default=300, ge=60)] = 300


class CreateJobRequest(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    goal: Annotated[str, Field(min_length=3, max_length=500)]
    schedule: ScheduleSpecRequest
    auto_execute: bool = False
    description: Annotated[str, Field(default="", max_length=500)] = ""


class UpdateJobRequest(BaseModel):
    name: Annotated[str | None, Field(default=None, max_length=200)] = None
    goal: Annotated[str | None, Field(default=None, min_length=3, max_length=500)] = None
    schedule: ScheduleSpecRequest | None = None
    auto_execute: bool | None = None
    description: Annotated[str | None, Field(default=None, max_length=500)] = None


class CreateRuleRequest(BaseModel):
    name: Annotated[str, Field(min_length=1, max_length=200)]
    condition_type: Annotated[
        str,
        Field(description="duplicate_count | file_pattern | folder_size_mb | age_threshold"),
    ]
    condition_params: Annotated[dict[str, Any], Field(default_factory=dict)]
    action: Annotated[str, Field(description="notify | suggest | create_job")]
    action_params: Annotated[dict[str, Any], Field(default_factory=dict)]


# ── Sub-schemas ───────────────────────────────────────────────────────────────


class ScheduleSpecSchema(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    schedule_type: str
    cron: str | None = None
    interval_seconds: int | None = None
    trigger_event: str | None = None
    file_pattern: str | None = None
    cooldown_seconds: int = 300


# ── Response schemas ──────────────────────────────────────────────────────────


class ScheduledJobResponse(BaseModel):
    job_id: str
    workspace_id: str
    name: str
    goal: str
    schedule: ScheduleSpecSchema
    auto_execute: bool
    enabled: bool
    status: str
    next_run_at: str | None = None
    last_run_at: str | None = None
    last_plan_id: str | None = None
    last_run_status: str | None = None
    run_count: int
    created_at: str
    created_by: str
    description: str


class ScheduledJobListResponse(BaseModel):
    workspace_id: str
    jobs: list[ScheduledJobResponse]
    total: int


class JobRunResponse(BaseModel):
    run_id: str
    job_id: str
    workspace_id: str
    trigger_type: str
    trigger_detail: str
    plan_id: str | None = None
    status: str
    started_at: str
    completed_at: str | None = None
    error: str | None = None
    undo_ids: list[str]
    affected_file_count: int


class JobRunListResponse(BaseModel):
    job_id: str
    runs: list[JobRunResponse]
    total: int


class MonitoringRuleResponse(BaseModel):
    rule_id: str
    workspace_id: str
    name: str
    condition_type: str
    condition_params: dict[str, Any]
    action: str
    action_params: dict[str, Any]
    enabled: bool
    last_checked_at: str | None = None
    last_triggered_at: str | None = None
    trigger_count: int
    created_at: str


class MonitoringRuleListResponse(BaseModel):
    rules: list[MonitoringRuleResponse]
    total: int


class ProactiveSuggestionResponse(BaseModel):
    suggestion_id: str
    workspace_id: str
    title: str
    description: str
    goal: str
    suggestion_type: str
    confidence: float
    dismissed: bool
    accepted: bool
    evidence_file_count: int
    evidence_size_mb: float
    evidence_detail: str
    created_at: str


class ProactiveSuggestionListResponse(BaseModel):
    suggestions: list[ProactiveSuggestionResponse]
    total: int


class TriggerJobResponse(BaseModel):
    job_id: str
    run_id: str
    message: str
    plan_will_be_created: bool = True
