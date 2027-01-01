"""Durable Outbox Worker for Broker Automation Events (MySQL 8 SKIP LOCKED + SQLite safe)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import logging
from threading import Event, RLock
import time
from typing import Callable, Optional
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.owner_manager_models import BrokerAutomationEvent, BrokerAutomationRun, utc_now
from app.services.broker_auth import BrokerAuthorizationError, is_broker_actively_assigned
from app.services.broker_events import (
    BrokerEventHandlerRegistry,
    BrokerHandlerResult,
    broker_handler_registry,
    sanitize_broker_error_message,
)
from app.services.marketplace_actor import resolve_marketplace_handler

logger = logging.getLogger(__name__)

# Coordinates simulated multi-worker concurrency safely on single-process SQLite tests.
_SQLITE_CLAIM_LOCK = RLock()


class NonRetryableBrokerEventError(RuntimeError):
    """Raised by a handler when retrying the event cannot succeed."""


@dataclass(frozen=True)
class BrokerWorkerConfig:
    worker_id: str = ""
    poll_seconds: float = settings.BROKER_WORKER_POLL_SECONDS
    lease_seconds: int = settings.BROKER_WORKER_LEASE_SECONDS
    batch_size: int = 10
    base_backoff_seconds: int = settings.BROKER_WORKER_BASE_BACKOFF_SECONDS
    max_backoff_seconds: int = settings.BROKER_WORKER_MAX_BACKOFF_SECONDS
    enable_scheduled_automation: bool = True


@dataclass(frozen=True)
class WorkerCycleStats:
    claimed: int = 0
    completed: int = 0
    retry_scheduled: int = 0
    dead_lettered: int = 0
    failed: int = 0
    expired_reclaimed: int = 0


def compute_backoff_seconds(
    attempt_number: int,
    *,
    base_seconds: int = settings.BROKER_WORKER_BASE_BACKOFF_SECONDS,
    max_seconds: int = settings.BROKER_WORKER_MAX_BACKOFF_SECONDS,
) -> int:
    """Compute bounded exponential backoff in seconds (attempt 1 -> base, 2 -> 2*base, ...)."""
    exponent = max(int(attempt_number) - 1, 0)
    delay = max(1, int(base_seconds)) * (2**exponent)
    return min(int(delay), max(1, int(max_seconds)))


class BrokerAutomationWorker:
    """Claims due `broker_automation_events`, runs registered handlers safely, and tracks runs."""

    def __init__(
        self,
        *,
        session_factory: Callable[[], Session] = SessionLocal,
        registry: Optional[BrokerEventHandlerRegistry] = None,
        config: Optional[BrokerWorkerConfig] = None,
    ) -> None:
        self._session_factory = session_factory
        self._registry = registry or broker_handler_registry
        cfg = config or BrokerWorkerConfig()
        self.worker_id = cfg.worker_id.strip() or f"broker-worker-{uuid.uuid4().hex[:12]}"
        self.poll_seconds = max(0.05, float(cfg.poll_seconds))
        self.lease_seconds = max(5, int(cfg.lease_seconds))
        self.batch_size = max(1, min(int(cfg.batch_size), 100))
        self.base_backoff_seconds = max(1, int(cfg.base_backoff_seconds))
        self.max_backoff_seconds = max(self.base_backoff_seconds, int(cfg.max_backoff_seconds))
        self._enable_scheduled_automation = bool(cfg.enable_scheduled_automation)
        self._last_scan_monotonic = 0.0
        self._stop_event = Event()
        # Ensure built-in Phase 5, Phase 6 & Unified Marketplace AI handlers are registered when worker initializes.
        import app.services.viewing_scheduler  # noqa: F401
        import app.services.followup_manager  # noqa: F401
        import app.services.marketplace_ai_service  # noqa: F401

    def request_shutdown(self) -> None:
        """Signal the worker loop to exit cleanly after finishing the active cycle."""
        self._stop_event.set()

    def is_stopping(self) -> bool:
        return self._stop_event.is_set()

    def run_scheduled_housekeeping(self, *, force_scan: bool = True) -> dict[str, Any]:
        """Process durable viewing/follow-up reminders and scan overdue activities."""
        from app.services.followup_manager import (
            process_due_followup_reminders,
            scan_pending_and_overdue_activities,
        )
        from app.services.transaction_upi_service import process_due_payment_reminders
        from app.services.viewing_scheduler import process_due_viewing_reminders

        db = self._session_factory()
        try:
            vr = process_due_viewing_reminders(db)
            fr = process_due_followup_reminders(db)
            pr = process_due_payment_reminders(db)
            now_mono = time.monotonic()
            scan_res: dict[str, int] = {"created_tasks": 0, "marked_overdue": 0}
            if force_scan or (
                now_mono - self._last_scan_monotonic >= max(5, int(settings.FOLLOWUP_SCAN_INTERVAL_SECONDS))
            ):
                scan_res = scan_pending_and_overdue_activities(db)
                self._last_scan_monotonic = now_mono
            return {"viewing_reminders": vr, "followup_reminders": fr, "payment_reminders": pr, "scan": scan_res}
        finally:
            db.close()

    def run_once(self) -> WorkerCycleStats:
        """Claim one batch of due/expired events and process each sequentially inside transactions."""
        claimed_ids, expired_reclaimed = self._claim_batch()
        stats = {
            "claimed": len(claimed_ids),
            "completed": 0,
            "retry_scheduled": 0,
            "dead_lettered": 0,
            "failed": 0,
            "expired_reclaimed": expired_reclaimed,
        }
        for event_id in claimed_ids:
            outcome = self._process_single_event(event_id)
            if outcome == "completed":
                stats["completed"] += 1
            elif outcome == "retry_scheduled":
                stats["retry_scheduled"] += 1
            elif outcome == "dead_letter":
                stats["dead_lettered"] += 1
            elif outcome == "failed":
                stats["failed"] += 1

        if self._enable_scheduled_automation:
            try:
                self.run_scheduled_housekeeping(force_scan=(self._last_scan_monotonic == 0.0))
            except Exception as exc:
                logger.warning(
                    "Worker scheduled housekeeping error id=%s err=%s",
                    self.worker_id,
                    sanitize_broker_error_message(exc),
                )

        return WorkerCycleStats(**stats)

    def run_forever(self, *, max_cycles: Optional[int] = None) -> int:
        """Poll continuously until `request_shutdown()` is called or `max_cycles` finishes."""
        cycles = 0
        logger.info("Starting BrokerAutomationWorker id=%s", self.worker_id)
        while not self._stop_event.is_set():
            cycles += 1
            try:
                cycle_stats = self.run_once()
                if cycle_stats.claimed == 0 and (max_cycles is None or cycles < max_cycles):
                    self._stop_event.wait(timeout=self.poll_seconds)
            except Exception as exc:  # pragma: no cover - defensive outer loop guard
                logger.warning(
                    "Worker cycle error id=%s err=%s",
                    self.worker_id,
                    sanitize_broker_error_message(exc),
                )
                self._stop_event.wait(timeout=self.poll_seconds)
            if max_cycles is not None and cycles >= max_cycles:
                break
        logger.info("Stopped BrokerAutomationWorker id=%s cycles=%s", self.worker_id, cycles)
        return cycles

    def _claim_batch(self) -> tuple[list[int], int]:
        db = self._session_factory()
        try:
            dialect = db.bind.dialect.name if db.bind is not None else "sqlite"
            now = utc_now()
            lease_until = now + timedelta(seconds=self.lease_seconds)

            if dialect == "sqlite":
                with _SQLITE_CLAIM_LOCK:
                    return self._claim_sqlite(db, now, lease_until)
            return self._claim_row_locked(db, now, lease_until)
        finally:
            db.close()

    def _claim_row_locked(
        self,
        db: Session,
        now: datetime,
        lease_until: datetime,
    ) -> tuple[list[int], int]:
        due_rows = (
            db.query(BrokerAutomationEvent)
            .filter(
                (
                    BrokerAutomationEvent.status.in_(("pending", "retry_scheduled"))
                    & (
                        BrokerAutomationEvent.next_attempt_at.is_(None)
                        | (BrokerAutomationEvent.next_attempt_at <= now)
                    )
                )
                | (
                    (BrokerAutomationEvent.status == "processing")
                    & BrokerAutomationEvent.lease_expires_at.is_not(None)
                    & (BrokerAutomationEvent.lease_expires_at <= now)
                )
            )
            .order_by(BrokerAutomationEvent.id.asc())
            .limit(self.batch_size)
            .with_for_update(skip_locked=True)
            .all()
        )
        claimed_ids: list[int] = []
        expired_reclaimed = 0
        for row in due_rows:
            was_expired = row.status == "processing"
            if row.attempts >= row.max_attempts:
                row.status = "dead_letter"
                row.locked_by = None
                row.locked_at = None
                row.lease_expires_at = None
                row.last_error = sanitize_broker_error_message(
                    row.last_error or "Lease expired after exhausting max_attempts."
                )
                row.updated_at = now
                continue
            row.status = "processing"
            row.locked_by = self.worker_id
            row.locked_at = now
            row.lease_expires_at = lease_until
            row.attempts = int(row.attempts or 0) + 1
            row.updated_at = now
            claimed_ids.append(int(row.id))
            if was_expired:
                expired_reclaimed += 1
        db.commit()
        return claimed_ids, expired_reclaimed

    def _claim_sqlite(
        self,
        db: Session,
        now: datetime,
        lease_until: datetime,
    ) -> tuple[list[int], int]:
        candidate_rows = (
            db.query(BrokerAutomationEvent)
            .filter(
                (
                    BrokerAutomationEvent.status.in_(("pending", "retry_scheduled"))
                    & (
                        BrokerAutomationEvent.next_attempt_at.is_(None)
                        | (BrokerAutomationEvent.next_attempt_at <= now)
                    )
                )
                | (
                    (BrokerAutomationEvent.status == "processing")
                    & BrokerAutomationEvent.lease_expires_at.is_not(None)
                    & (BrokerAutomationEvent.lease_expires_at <= now)
                )
            )
            .order_by(BrokerAutomationEvent.id.asc())
            .limit(self.batch_size)
            .all()
        )
        claimed_ids: list[int] = []
        expired_reclaimed = 0
        for row in candidate_rows:
            was_expired = row.status == "processing"
            if row.attempts >= row.max_attempts:
                res = db.execute(
                    text(
                        "UPDATE broker_automation_events "
                        "SET status = 'dead_letter', locked_by = NULL, locked_at = NULL, "
                        "lease_expires_at = NULL, updated_at = :now "
                        "WHERE id = :eid AND status = :cur_status AND attempts >= max_attempts"
                    ),
                    {"eid": row.id, "cur_status": row.status, "now": now},
                )
                if res.rowcount:
                    row.last_error = sanitize_broker_error_message(
                        row.last_error or "Lease expired after exhausting max_attempts."
                    )
                continue

            res = db.execute(
                text(
                    "UPDATE broker_automation_events "
                    "SET status = 'processing', locked_by = :wid, locked_at = :now, "
                    "lease_expires_at = :lease_until, attempts = attempts + 1, updated_at = :now "
                    "WHERE id = :eid AND attempts < max_attempts AND ("
                    "(status IN ('pending', 'retry_scheduled') AND (next_attempt_at IS NULL OR next_attempt_at <= :now)) "
                    "OR (status = 'processing' AND lease_expires_at IS NOT NULL AND lease_expires_at <= :now)"
                    ")"
                ),
                {
                    "eid": row.id,
                    "wid": self.worker_id,
                    "now": now,
                    "lease_until": lease_until,
                },
            )
            if res.rowcount == 1:
                claimed_ids.append(int(row.id))
                if was_expired:
                    expired_reclaimed += 1
        db.commit()
        return claimed_ids, expired_reclaimed

    def _process_single_event(self, event_id: int) -> str:
        db = self._session_factory()
        try:
            event = db.get(BrokerAutomationEvent, event_id)
            if event is None or event.locked_by != self.worker_id or event.status != "processing":
                return "skipped"

            now = utc_now()
            # Reap any stale `processing` runs left behind if an earlier worker crashed mid-handler
            stale_runs = (
                db.query(BrokerAutomationRun)
                .filter(
                    BrokerAutomationRun.event_id == event.id,
                    BrokerAutomationRun.status == "processing",
                )
                .all()
            )
            for stale in stale_runs:
                stale.status = "failed"
                stale.completed_at = now
                stale.error_code = "WORKER_LEASE_EXPIRED"
                stale.error_message = "Previous worker lease expired before run completion."
                stale.updated_at = now

            event_role = event.handler_role or ("broker" if event.broker_id is not None else "owner")


            # Re-verify current marketplace handler authority at execution time
            if event.property_id is not None:
                ctx = resolve_marketplace_handler(db, event.property_id, raise_http_on_missing=False)
                auth_fail_code: Optional[str] = None
                auth_fail_msg: Optional[str] = None
                if ctx is None:
                    auth_fail_code = "PROPERTY_NOT_FOUND"
                    auth_fail_msg = "Referenced property no longer exists."
                elif event.broker_id is not None:
                    if ctx.handler_role != "broker" or ctx.broker_id != event.broker_id:
                        auth_fail_code = "BROKER_AUTHORIZATION_REVOKED"
                        auth_fail_msg = "Active broker assignment is no longer valid for this property."
                elif event_role == "owner":
                    if event.owner_id is not None and ctx.owner_id != event.owner_id:
                        auth_fail_code = "OWNER_AUTHORIZATION_MISMATCH"
                        auth_fail_msg = "Property owner changed before automation execution."
                    elif ctx.handler_role != "owner" and event.event_type not in {
                        "broker_assignment.activated",
                        "legal_verification.updated",
                        "property_listing.updated",
                    }:
                        auth_fail_code = "OWNER_HANDLING_SUPERSEDED"
                        auth_fail_msg = "Active broker now holds operational authority for this property."

                if auth_fail_code is not None:
                    run = BrokerAutomationRun(
                        event_id=event.id,
                        broker_id=event.broker_id,
                        owner_id=event.owner_id,
                        handler_role=event_role,
                        property_id=event.property_id,
                        handler_name="foundation.authorization_guard",
                        attempt_number=event.attempts,
                        status="failed",
                        idempotency_key=f"{event.idempotency_key}:auth_guard:a{event.attempts}",
                        worker_id=self.worker_id,
                        started_at=now,
                        completed_at=now,
                        error_code=auth_fail_code,
                        error_message=auth_fail_msg,
                        execution_metadata_json={"event_type": event.event_type},
                    )
                    db.add(run)
                    event.status = "failed"
                    event.last_error = auth_fail_msg
                    event.locked_by = None
                    event.locked_at = None
                    event.lease_expires_at = None
                    event.updated_at = now
                    db.commit()
                    return "failed"

            handlers = self._registry.get_handlers(event.event_type)
            for spec in handlers:
                # Per-handler idempotency guard: do not re-execute handlers already completed for this event
                already_done = (
                    db.query(BrokerAutomationRun.id)
                    .filter(
                        BrokerAutomationRun.event_id == event.id,
                        BrokerAutomationRun.handler_name == spec.handler_name,
                        BrokerAutomationRun.status == "completed",
                    )
                    .first()
                )
                if already_done is not None:
                    continue

                run_started = utc_now()
                run_key = f"{event.idempotency_key}:{spec.handler_name}:a{event.attempts}"
                run = BrokerAutomationRun(
                    event_id=event.id,
                    broker_id=event.broker_id,
                    owner_id=event.owner_id,
                    handler_role=event_role,
                    property_id=event.property_id,
                    handler_name=spec.handler_name,
                    attempt_number=event.attempts,
                    status="processing",
                    idempotency_key=run_key,
                    worker_id=self.worker_id,
                    started_at=run_started,
                )
                db.add(run)
                db.flush()

                try:
                    raw_result = spec.handler_fn(db, event)
                    meta: dict = {}
                    if isinstance(raw_result, BrokerHandlerResult):
                        meta = dict(raw_result.metadata or {})
                    elif isinstance(raw_result, dict):
                        meta = dict(raw_result)

                    run_done = utc_now()
                    run.status = "completed"
                    run.completed_at = run_done
                    run.execution_metadata_json = meta
                    run.updated_at = run_done
                    # Commit per-handler completion so a subsequent handler failure does not wipe
                    # already-completed handler telemetry or trigger duplicate re-execution on retry.
                    db.commit()
                except (BrokerAuthorizationError, NonRetryableBrokerEventError) as exc:
                    db.rollback()
                    return self._record_failure(
                        db,
                        event_id=event_id,
                        handler_name=spec.handler_name,
                        attempt_number=event.attempts,
                        run_key=run_key,
                        run_started=run_started,
                        error_code=type(exc).__name__[:64],
                        error_message=sanitize_broker_error_message(exc),
                        retryable=False,
                    )
                except Exception as exc:
                    db.rollback()
                    return self._record_failure(
                        db,
                        event_id=event_id,
                        handler_name=spec.handler_name,
                        attempt_number=event.attempts,
                        run_key=run_key,
                        run_started=run_started,
                        error_code=type(exc).__name__[:64],
                        error_message=sanitize_broker_error_message(exc),
                        retryable=True,
                    )

            done_at = utc_now()
            event.status = "completed"
            event.processed_at = done_at
            event.last_error = None
            event.locked_by = None
            event.locked_at = None
            event.lease_expires_at = None
            event.updated_at = done_at
            db.commit()
            return "completed"
        finally:
            db.close()

    def _record_failure(
        self,
        db: Session,
        *,
        event_id: int,
        handler_name: str,
        attempt_number: int,
        run_key: str,
        run_started: datetime,
        error_code: str,
        error_message: str,
        retryable: bool,
    ) -> str:
        now = utc_now()
        event = db.get(BrokerAutomationEvent, event_id)
        if event is None:
            return "failed"

        if not retryable:
            next_event_status = "failed"
            run_status = "failed"
            event.next_attempt_at = None
        elif attempt_number >= event.max_attempts:
            next_event_status = "dead_letter"
            run_status = "dead_letter"
            event.next_attempt_at = None
        else:
            backoff_sec = compute_backoff_seconds(
                attempt_number,
                base_seconds=self.base_backoff_seconds,
                max_seconds=self.max_backoff_seconds,
            )
            next_event_status = "retry_scheduled"
            run_status = "failed"
            event.next_attempt_at = now + timedelta(seconds=backoff_sec)

        existing_run = (
            db.query(BrokerAutomationRun)
            .filter(BrokerAutomationRun.idempotency_key == run_key)
            .first()
        )
        if existing_run is None:
            existing_run = BrokerAutomationRun(
                event_id=event.id,
                broker_id=event.broker_id,
                owner_id=event.owner_id,
                handler_role=event.handler_role or ("broker" if event.broker_id is not None else "owner"),
                property_id=event.property_id,
                handler_name=handler_name,
                attempt_number=attempt_number,
                status=run_status,
                idempotency_key=run_key,
                worker_id=self.worker_id,
                started_at=run_started,
                completed_at=now,
                error_code=error_code,
                error_message=error_message,
                execution_metadata_json={"retryable": retryable},
            )
            db.add(existing_run)
        else:
            existing_run.status = run_status
            existing_run.completed_at = now
            existing_run.error_code = error_code
            existing_run.error_message = error_message
            existing_run.updated_at = now

        event.status = next_event_status
        event.last_error = error_message
        event.locked_by = None
        event.locked_at = None
        event.lease_expires_at = None
        event.updated_at = now
        db.commit()
        return next_event_status
