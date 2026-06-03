"""
Unit tests for scheduler domain models.

Tests:
    - ScheduleSpec serialization/deserialization
    - ScheduledJob lifecycle (create, pause, resume, cancel, complete)
    - JobRun state transitions (complete, fail, skip, cancel)
    - MonitoringRule record_check
    - ProactiveSuggestion accept/dismiss
    - is_active property
"""

import json
import pytest
from datetime import datetime, timezone

from neuronvault.domain.models.scheduler import (
    JobRun,
    JobStatus,
    MonitoringRule,
    ProactiveSuggestion,
    RunStatus,
    ScheduleSpec,
    ScheduledJob,
    ScheduleType,
)


def utcnow():
    return datetime.now(tz=timezone.utc)


class TestScheduleSpec:
    def test_cron_spec_roundtrip(self):
        spec = ScheduleSpec.cron_spec("0 9 * * 0")
        d = spec.to_dict()
        restored = ScheduleSpec.from_dict(d)
        assert restored.schedule_type == ScheduleType.CRON
        assert restored.cron == "0 9 * * 0"

    def test_interval_spec_roundtrip(self):
        spec = ScheduleSpec.interval_spec(3600)
        d = spec.to_dict()
        restored = ScheduleSpec.from_dict(d)
        assert restored.schedule_type == ScheduleType.INTERVAL
        assert restored.interval_seconds == 3600

    def test_event_spec_roundtrip(self):
        spec = ScheduleSpec.event_spec("file.created", "*.pdf")
        d = spec.to_dict()
        restored = ScheduleSpec.from_dict(d)
        assert restored.schedule_type == ScheduleType.EVENT_DRIVEN
        assert restored.trigger_event == "file.created"
        assert restored.file_pattern == "*.pdf"

    def test_once_spec(self):
        spec = ScheduleSpec.once_spec()
        assert spec.schedule_type == ScheduleType.ONCE
        assert spec.cron is None
        assert spec.interval_seconds is None

    def test_default_cooldown(self):
        spec = ScheduleSpec.event_spec("file.created")
        assert spec.cooldown_seconds == 300


class TestScheduledJob:
    def make_job(self, **kwargs):
        defaults = dict(
            workspace_id="ws-123",
            name="Test Job",
            goal="do something",
            schedule=ScheduleSpec.cron_spec("0 9 * * 0"),
        )
        defaults.update(kwargs)
        return ScheduledJob.create(**defaults)

    def test_create_defaults(self):
        job = self.make_job()
        assert job.auto_execute is False
        assert job.enabled is True
        assert job.status == JobStatus.ACTIVE
        assert job.run_count == 0
        assert job.job_id is not None
        assert len(job.job_id) > 0

    def test_is_active_true(self):
        job = self.make_job()
        assert job.is_active is True

    def test_pause(self):
        job = self.make_job()
        job.pause()
        assert job.enabled is False
        assert job.status == JobStatus.PAUSED
        assert job.next_run_at is None
        assert job.is_active is False

    def test_resume_after_pause(self):
        job = self.make_job()
        job.pause()
        job.resume()
        assert job.enabled is True
        assert job.status == JobStatus.ACTIVE
        assert job.is_active is True

    def test_cancel(self):
        job = self.make_job()
        job.cancel()
        assert job.status == JobStatus.CANCELLED
        assert job.enabled is False
        assert job.is_active is False

    def test_complete(self):
        job = self.make_job()
        job.complete()
        assert job.status == JobStatus.COMPLETED
        assert job.enabled is False

    def test_record_run_increments_count(self):
        job = self.make_job()
        assert job.run_count == 0
        job.record_run("plan-1", RunStatus.COMPLETED)
        assert job.run_count == 1
        assert job.last_plan_id == "plan-1"
        assert job.last_run_status == RunStatus.COMPLETED
        assert job.last_run_at is not None

    def test_schedule_to_json_parseable(self):
        job = self.make_job()
        json_str = job.schedule_to_json()
        parsed = json.loads(json_str)
        assert parsed["schedule_type"] == "cron"
        assert parsed["cron"] == "0 9 * * 0"

    def test_auto_execute_false_by_default(self):
        """Safety invariant: auto_execute must default to False."""
        job = self.make_job()
        assert job.auto_execute is False

    def test_created_by_default(self):
        job = self.make_job()
        assert job.created_by == "user"


class TestJobRun:
    def make_run(self):
        return JobRun.create(
            job_id="job-1",
            workspace_id="ws-1",
            trigger_type="schedule",
            trigger_detail="cron:0 9 * * 0",
        )

    def test_initial_status(self):
        run = self.make_run()
        assert run.status == RunStatus.PENDING_APPROVAL
        assert run.plan_id is None
        assert run.undo_ids == []
        assert run.affected_file_count == 0

    def test_complete(self):
        run = self.make_run()
        run.complete(undo_ids=["u1", "u2"], affected_file_count=5)
        assert run.status == RunStatus.COMPLETED
        assert run.undo_ids == ["u1", "u2"]
        assert run.affected_file_count == 5
        assert run.completed_at is not None

    def test_fail(self):
        run = self.make_run()
        run.fail("some error")
        assert run.status == RunStatus.FAILED
        assert run.error == "some error"
        assert run.completed_at is not None

    def test_skip(self):
        run = self.make_run()
        run.skip("no files matched")
        assert run.status == RunStatus.SKIPPED
        assert run.error == "no files matched"

    def test_cancel(self):
        run = self.make_run()
        run.cancel()
        assert run.status == RunStatus.CANCELLED
        assert run.completed_at is not None

    def test_undo_ids_json(self):
        run = self.make_run()
        run.complete(undo_ids=["id1", "id2"], affected_file_count=2)
        parsed = json.loads(run.undo_ids_json())
        assert parsed == ["id1", "id2"]

    def test_empty_undo_ids_json(self):
        run = self.make_run()
        parsed = json.loads(run.undo_ids_json())
        assert parsed == []


class TestMonitoringRule:
    def test_create(self):
        rule = MonitoringRule.create(
            workspace_id="ws-1",
            name="High duplicates",
            condition_type="duplicate_count",
            condition_params={"threshold": 10},
            action="notify",
        )
        assert rule.enabled is True
        assert rule.trigger_count == 0
        assert rule.last_triggered_at is None

    def test_record_check_no_trigger(self):
        rule = MonitoringRule.create(
            workspace_id="ws-1",
            name="Test",
            condition_type="duplicate_count",
            condition_params={},
            action="notify",
        )
        rule.record_check(triggered=False)
        assert rule.last_checked_at is not None
        assert rule.last_triggered_at is None
        assert rule.trigger_count == 0

    def test_record_check_triggered(self):
        rule = MonitoringRule.create(
            workspace_id="ws-1",
            name="Test",
            condition_type="duplicate_count",
            condition_params={},
            action="notify",
        )
        rule.record_check(triggered=True)
        assert rule.last_triggered_at is not None
        assert rule.trigger_count == 1


class TestProactiveSuggestion:
    def make_suggestion(self):
        return ProactiveSuggestion.create(
            workspace_id="ws-1",
            title="Archive old files",
            description="47 files older than 90 days",
            goal="Archive files older than 90 days",
            suggestion_type="archive_old",
            confidence=0.8,
            evidence_file_count=47,
        )

    def test_create(self):
        s = self.make_suggestion()
        assert s.dismissed is False
        assert s.accepted is False
        assert s.confidence == 0.8
        assert s.evidence_file_count == 47
        assert s.suggestion_id is not None

    def test_dismiss(self):
        s = self.make_suggestion()
        s.dismiss()
        assert s.dismissed is True

    def test_accept(self):
        s = self.make_suggestion()
        s.accept()
        assert s.accepted is True

    def test_dismiss_and_accept_independent(self):
        s = self.make_suggestion()
        s.dismiss()
        assert s.dismissed is True
        assert s.accepted is False
