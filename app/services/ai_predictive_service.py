"""Integration service bridging MySQL property history with Propverse AI Predictive Maintenance Agent."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
import logging
import os
from threading import Lock
import time
from typing import Any, Mapping, Optional

from langchain_openai import ChatOpenAI
from sqlalchemy.orm import Session

from app.models import MaintenanceRequest, Property
from app.pro_models import JobExtra
from app.services.ai_technician_service import load_triage_inputs_for_booking
from app.services.ai_triage_service import (
    _ensure_propverse_ai_on_path,
    _sanitize_error_message,
)

_ensure_propverse_ai_on_path()

import agents.predictive_agent as predictive_agent  # noqa: E402
from agents.llm_config import create_groq_llm  # noqa: E402
from agents.predictive_agent import (  # noqa: E402
    PredictiveConfigurationError,
    PredictiveHistoryRecord,
    PredictiveMaintenanceAnalysisError,
    PredictiveMaintenanceDataError,
    PredictiveMaintenanceError,
    PredictiveMaintenanceReport,
    analyze_predictive_history,
)
from schemas.workflow_schema import PropertyIsolationError  # noqa: E402

logger = logging.getLogger(__name__)

MIN_HISTORY_LIMIT = 1
MAX_HISTORY_LIMIT = 200
DEFAULT_HISTORY_LIMIT = 50
DEFAULT_GROQ_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_CONCURRENT_CALLS = 8
DEFAULT_RATE_LIMIT_MAX_REQUESTS = 10
DEFAULT_RATE_LIMIT_WINDOW_SECONDS = 60.0
DEFAULT_RATE_LIMIT_MAX_KEYS = 2000
_RATE_SWEEP_INTERVAL = 64

_VALID_TIERS = frozenset(
    {"Tier 1 - Critical", "Tier 2 - Urgent", "Tier 3 - Routine"}
)
_VALID_SEVERITIES = frozenset({"routine", "urgent", "critical"})

# Process-local rate-limiter state (NOT shared across multiple Uvicorn/OS workers).
_RATE_LOCK = Lock()
_RATE_BUCKETS: dict[tuple[int, int], deque[float]] = {}
_RATE_CALL_COUNT = 0

# Process-local in-flight execution cap to prevent thread/socket exhaustion under Groq stalls.
_CONCURRENCY_LOCK = Lock()
_IN_FLIGHT_CALLS = 0

# Capture original AI Engine entry points so monkeypatches in tests are always respected.
_ORIG_PREDICTIVE_CREATE_GROQ_LLM = predictive_agent._create_groq_llm
_ORIG_ANALYZE_PREDICTIVE_HISTORY = analyze_predictive_history
_CHAT_OPENAI_CLS = ChatOpenAI

# Single bounded fallback executor used ONLY for injected non-ChatOpenAI test doubles/callables
# that do not implement httpx socket timeouts. Normal ChatOpenAI calls run natively with
# request_timeout + max_retries=0 on the request thread without spawning extra threads.
_SHARED_FALLBACK_EXECUTOR = ThreadPoolExecutor(
    max_workers=DEFAULT_MAX_CONCURRENT_CALLS,
    thread_name_prefix="predictive-fallback",
)


class PredictiveServiceError(Exception):
    """Sanitized service-layer error raised when predictive execution fails."""


class PredictiveRateLimitError(PredictiveServiceError):
    """Raised when a caller exceeds the per-process predictive analysis rate limit."""


class PredictiveOverloadError(PredictiveServiceError):
    """Raised when concurrent predictive analyses reach the process concurrency cap (HTTP 503)."""


@dataclass(frozen=True)
class PropertyHistorySnapshot:
    """Materialized, validated property maintenance history ready for AI evaluation."""

    property_id: int
    records: list[PredictiveHistoryRecord]
    excluded_cancelled_count: int
    fallback_record_count: int
    truncated_by_limit: bool
    max_records_applied: int


@dataclass(frozen=True)
class PredictiveServiceResult:
    """Validated service output combining DB history metadata and AI report."""

    property_id: int
    history_status: str  # "empty_history" | "analyzed"
    analyzed_record_count: int
    excluded_cancelled_count: int
    fallback_record_count: int
    max_records_applied: int
    truncated_by_limit: bool
    report: PredictiveMaintenanceReport


def reset_predictive_rate_limiter() -> None:
    """Clear process-local sliding-window buckets and concurrency counters (for isolated tests)."""
    global _RATE_CALL_COUNT, _IN_FLIGHT_CALLS
    with _RATE_LOCK:
        _RATE_BUCKETS.clear()
        _RATE_CALL_COUNT = 0
    with _CONCURRENCY_LOCK:
        _IN_FLIGHT_CALLS = 0


def _resolve_timeout_seconds(override: Optional[float] = None) -> float:
    if override is not None:
        return max(0.05, float(override))
    raw = os.getenv("PREDICTIVE_GROQ_TIMEOUT_SECONDS", "").strip()
    if raw:
        try:
            parsed = float(raw)
            if parsed > 0:
                return parsed
        except ValueError:
            logger.warning("Invalid PREDICTIVE_GROQ_TIMEOUT_SECONDS=%r; using default.", raw)
    return DEFAULT_GROQ_TIMEOUT_SECONDS


def _resolve_max_concurrent_calls() -> int:
    raw = os.getenv("PREDICTIVE_MAX_CONCURRENT_CALLS", "").strip()
    if raw:
        try:
            parsed = int(raw)
            if parsed > 0:
                return parsed
        except ValueError:
            logger.warning("Invalid PREDICTIVE_MAX_CONCURRENT_CALLS=%r; using default.", raw)
    return DEFAULT_MAX_CONCURRENT_CALLS


def _resolve_rate_limit_max_keys() -> int:
    raw = os.getenv("PREDICTIVE_RATE_LIMIT_MAX_KEYS", "").strip()
    if raw:
        try:
            parsed = int(raw)
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    return DEFAULT_RATE_LIMIT_MAX_KEYS


def _prune_stale_buckets_locked(cutoff: float, max_keys: int) -> None:
    """Remove all empty/fully expired buckets and bound total retained keys under _RATE_LOCK."""
    stale_keys = [
        k
        for k, dq in _RATE_BUCKETS.items()
        if not dq or dq[-1] <= cutoff
    ]
    for stale_key in stale_keys:
        _RATE_BUCKETS.pop(stale_key, None)

    if len(_RATE_BUCKETS) > max_keys:
        # Evict keys whose oldest remaining activity is earliest to bound memory strictly.
        by_oldest_recent = sorted(
            _RATE_BUCKETS.items(),
            key=lambda item: item[1][-1] if item[1] else float("-inf"),
        )
        excess = len(_RATE_BUCKETS) - max_keys
        for evict_key, _ in by_oldest_recent[:excess]:
            _RATE_BUCKETS.pop(evict_key, None)


def enforce_predictive_rate_limit(
    user_id: int,
    property_id: int,
    *,
    max_requests: Optional[int] = None,
    window_seconds: Optional[float] = None,
) -> None:
    """Bound repeated predictive requests per `(user_id, property_id)` within this worker process.

    Note: State is strictly process-local (`_RATE_BUCKETS` + `_RATE_LOCK`) and is NOT shared
    across multiple Uvicorn/OS workers. Multiple workers enforce this limit independently.
    """
    global _RATE_CALL_COUNT

    limit = max_requests
    if limit is None:
        raw_limit = os.getenv("PREDICTIVE_RATE_LIMIT_MAX_REQUESTS", "").strip()
        try:
            limit = int(raw_limit) if raw_limit else DEFAULT_RATE_LIMIT_MAX_REQUESTS
        except ValueError:
            limit = DEFAULT_RATE_LIMIT_MAX_REQUESTS
    if limit <= 0:
        return

    window = window_seconds
    if window is None:
        raw_win = os.getenv("PREDICTIVE_RATE_LIMIT_WINDOW_SECONDS", "").strip()
        try:
            window = float(raw_win) if raw_win else DEFAULT_RATE_LIMIT_WINDOW_SECONDS
        except ValueError:
            window = DEFAULT_RATE_LIMIT_WINDOW_SECONDS
    if window <= 0:
        return

    max_keys = _resolve_rate_limit_max_keys()
    now = time.monotonic()
    cutoff = now - window
    key = (int(user_id), int(property_id))

    with _RATE_LOCK:
        _RATE_CALL_COUNT += 1
        bucket = _RATE_BUCKETS.get(key)
        if bucket is not None:
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if not bucket:
                _RATE_BUCKETS.pop(key, None)
                bucket = None

        if _RATE_CALL_COUNT % _RATE_SWEEP_INTERVAL == 0 or len(_RATE_BUCKETS) >= max_keys:
            _prune_stale_buckets_locked(cutoff, max_keys)
            bucket = _RATE_BUCKETS.get(key)

        if bucket is not None and len(bucket) >= limit:
            raise PredictiveRateLimitError(
                "Too many predictive maintenance requests for this property; please try again shortly."
            )

        if bucket is None:
            if len(_RATE_BUCKETS) >= max_keys:
                _prune_stale_buckets_locked(cutoff, max_keys - 1)
            bucket = deque()
            _RATE_BUCKETS[key] = bucket
        bucket.append(now)


def _derive_severity_for_history(
    analysis_severity: str,
    assessment_severity: Optional[str],
    tier: Optional[str],
    extra_data: Mapping[str, Any],
) -> str:
    """Select grounded SeverityLevel consistent with stored triage/tier without inventing severity."""
    ai_triage = extra_data.get("ai_triage")
    if isinstance(ai_triage, Mapping):
        maint_urg = ai_triage.get("maintenance_urgency")
        if isinstance(maint_urg, str) and maint_urg in _VALID_SEVERITIES:
            return maint_urg
    if assessment_severity in _VALID_SEVERITIES and tier == "Tier 1 - Critical":
        return "critical"
    if analysis_severity in _VALID_SEVERITIES:
        return analysis_severity
    if assessment_severity in _VALID_SEVERITIES:
        return assessment_severity
    if tier == "Tier 1 - Critical":
        return "critical"
    if tier == "Tier 2 - Urgent":
        return "urgent"
    return "routine"


def _build_record_from_booking(
    booking: MaintenanceRequest,
    extra_row: Optional[JobExtra],
    *,
    expected_property_id: int,
) -> tuple[PredictiveHistoryRecord, bool]:
    """Convert one MaintenanceRequest (+ optional JobExtra) into a validated PredictiveHistoryRecord."""
    if booking.property_id is None or int(booking.property_id) != expected_property_id:
        raise PropertyIsolationError(
            f"Property isolation violation for booking #{booking.id}: "
            f"property_id={booking.property_id!r}, expected={expected_property_id}"
        )

    extra_data: Mapping[str, Any] = (
        extra_row.data
        if extra_row is not None and isinstance(extra_row.data, Mapping)
        else {}
    )
    analysis, assessment, tier, triage_source = load_triage_inputs_for_booking(booking, extra_row)
    used_fallback = triage_source != "ai_triage"

    # Preserve degraded Tier 1 classification when complaint_analysis was unavailable.
    if used_fallback:
        ai_triage = extra_data.get("ai_triage")
        wf_data = extra_data.get("workflow")
        stored_tier = None
        if isinstance(ai_triage, Mapping) and ai_triage.get("tier") in _VALID_TIERS:
            stored_tier = str(ai_triage["tier"])
        elif isinstance(wf_data, Mapping) and wf_data.get("tier") in _VALID_TIERS:
            stored_tier = str(wf_data["tier"])
        if stored_tier is not None:
            tier = stored_tier

    resolved_tier = tier if tier in _VALID_TIERS else "Tier 3 - Routine"
    resolved_severity = _derive_severity_for_history(
        analysis.severity,
        assessment.severity if assessment is not None else None,
        resolved_tier,
        extra_data,
    )
    resolved_skill = (analysis.required_skill or "").strip() or "general_maintenance"
    raw_status = (booking.status or "").strip()
    repair_job_status = raw_status if raw_status else None

    # Do not fabricate verification_status from booking completion or ratings.
    record = PredictiveHistoryRecord.model_validate(
        {
            "complaint_id": str(booking.id),
            "property_id": str(expected_property_id),
            "issue_type": analysis.issue_type,
            "severity": resolved_severity,
            "tier": resolved_tier,
            "required_skill": resolved_skill,
            "repair_job_status": repair_job_status,
            "verification_status": None,
        }
    )
    return record, used_fallback


def collect_property_maintenance_history(
    db: Session,
    property_obj: Property,
    *,
    max_records: int = DEFAULT_HISTORY_LIMIT,
    include_cancelled: bool = False,
) -> PropertyHistorySnapshot:
    """Read-only retrieval and validation of strictly one property's maintenance history."""
    if not (MIN_HISTORY_LIMIT <= max_records <= MAX_HISTORY_LIMIT):
        raise ValueError(
            f"max_records must be between {MIN_HISTORY_LIMIT} and {MAX_HISTORY_LIMIT}."
        )

    rows = (
        db.query(MaintenanceRequest, JobExtra)
        .outerjoin(JobExtra, JobExtra.booking_id == MaintenanceRequest.id)
        .filter(
            MaintenanceRequest.property_id == property_obj.id,
            MaintenanceRequest.property_id.isnot(None),
        )
        .order_by(MaintenanceRequest.created_at.desc(), MaintenanceRequest.id.desc())
        .all()
    )

    excluded_cancelled_count = 0
    eligible_pairs: list[tuple[MaintenanceRequest, Optional[JobExtra]]] = []
    for booking, extra_row in rows:
        if booking.property_id is None or int(booking.property_id) != int(property_obj.id):
            continue
        if not include_cancelled and (booking.status or "").strip().lower() == "cancelled":
            excluded_cancelled_count += 1
            continue
        eligible_pairs.append((booking, extra_row))

    truncated_by_limit = len(eligible_pairs) > max_records
    # Select the most recent `max_records`, then restore chronological order for analysis.
    selected_pairs = list(reversed(eligible_pairs[:max_records]))

    records: list[PredictiveHistoryRecord] = []
    fallback_count = 0
    for booking, extra_row in selected_pairs:
        rec, used_fallback = _build_record_from_booking(
            booking,
            extra_row,
            expected_property_id=int(property_obj.id),
        )
        if used_fallback:
            fallback_count += 1
        records.append(rec)

    return PropertyHistorySnapshot(
        property_id=int(property_obj.id),
        records=records,
        excluded_cancelled_count=excluded_cancelled_count,
        fallback_record_count=fallback_count,
        truncated_by_limit=truncated_by_limit,
        max_records_applied=max_records,
    )


def _create_timed_predictive_llm(timeout_seconds: float) -> tuple[Any, bool]:
    """Build Groq ChatOpenAI client with native request_timeout + max_retries=0 via AI Engine factory.

    Respects any monkeypatch installed on `agents.predictive_agent._create_groq_llm`.
    Returns `(llm_instance, owns_client)` so created HTTP clients can be closed deterministically.
    """
    if predictive_agent._create_groq_llm is not _ORIG_PREDICTIVE_CREATE_GROQ_LLM:
        client = predictive_agent._create_groq_llm()
        return client, False

    def _timed_chat_openai(**kwargs: Any) -> ChatOpenAI:
        return ChatOpenAI(
            **{
                **kwargs,
                "request_timeout": timeout_seconds,
                "max_retries": 0,
            }
        )

    client = create_groq_llm(
        error_cls=PredictiveConfigurationError,
        dotenv_loader=predictive_agent.load_dotenv,
        chat_openai_cls=_timed_chat_openai,
    )
    return client, isinstance(client, _CHAT_OPENAI_CLS)


def _close_owned_client(client: Any) -> None:
    """Best-effort close of owned httpx/OpenAI root_client after completion or timeout."""
    root_client = getattr(client, "root_client", None)
    close_fn = getattr(root_client, "close", None)
    if callable(close_fn):
        try:
            close_fn()
        except Exception:
            pass


def _is_timeout_exception(exc: Exception) -> bool:
    """Detect native httpx/OpenAI timeout exceptions even when wrapped in PredictiveMaintenanceAnalysisError."""
    cur: Optional[BaseException] = exc
    seen: set[int] = set()
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        cls_name = type(cur).__name__.lower()
        msg = str(cur).lower()
        if isinstance(cur, TimeoutError) or "timeout" in cls_name or "timed out" in msg:
            return True
        cur = cur.__cause__ or cur.__context__
    return False


def _invoke_predictive_bounded(
    property_id: str,
    records: list[PredictiveHistoryRecord],
    *,
    llm: Optional[Any],
    timeout_seconds: float,
) -> PredictiveMaintenanceReport:
    """Execute predictive analysis with native HTTP timeout and bounded concurrency guard.

    For native `ChatOpenAI` clients, `request_timeout` + `max_retries=0` enforces HTTP socket
    cancellation directly inside `httpx` without spawning extra threads. For custom non-HTTP
    injected callables/mocks, a single shared bounded executor enforces the wait timeout while
    acknowledging that cancelling a Future does not terminate an arbitrary blocking Python function.
    """
    global _IN_FLIGHT_CALLS

    if not records:
        return analyze_predictive_history(property_id, records, llm=llm)

    max_concurrent = _resolve_max_concurrent_calls()
    with _CONCURRENCY_LOCK:
        if _IN_FLIGHT_CALLS >= max_concurrent:
            raise PredictiveOverloadError(
                "Predictive maintenance service is temporarily overloaded; please try again shortly."
            )
        _IN_FLIGHT_CALLS += 1

    owned_client: Any = None
    try:
        effective_llm = llm
        if effective_llm is None and analyze_predictive_history is _ORIG_ANALYZE_PREDICTIVE_HISTORY:
            effective_llm, is_owned = _create_timed_predictive_llm(timeout_seconds)
            if is_owned:
                owned_client = effective_llm

        if effective_llm is None or isinstance(effective_llm, _CHAT_OPENAI_CLS):
            return analyze_predictive_history(property_id, records, llm=effective_llm)

        future = _SHARED_FALLBACK_EXECUTOR.submit(
            analyze_predictive_history, property_id, records, llm=effective_llm
        )
        return future.result(timeout=timeout_seconds)
    finally:
        if owned_client is not None:
            _close_owned_client(owned_client)
        with _CONCURRENCY_LOCK:
            _IN_FLIGHT_CALLS = max(0, _IN_FLIGHT_CALLS - 1)


def run_predictive_maintenance_for_property(
    db: Session,
    property_obj: Property,
    *,
    max_records: int = DEFAULT_HISTORY_LIMIT,
    include_cancelled: bool = False,
    llm: Optional[Any] = None,
    timeout_seconds: Optional[float] = None,
) -> PredictiveServiceResult:
    """Collect isolated property history, close read snapshot, and run advisory predictive analysis."""
    snapshot = collect_property_maintenance_history(
        db,
        property_obj,
        max_records=max_records,
        include_cancelled=include_cancelled,
    )

    # Mandatory transaction discipline: release any clean read-only snapshot before external Groq I/O.
    if not db.new and not db.dirty and not db.deleted:
        db.rollback()

    target_prop_id = str(snapshot.property_id)
    effective_timeout = _resolve_timeout_seconds(timeout_seconds)

    try:
        report = _invoke_predictive_bounded(
            target_prop_id,
            snapshot.records,
            llm=llm,
            timeout_seconds=effective_timeout,
        )
    except PredictiveOverloadError:
        raise
    except TimeoutError as exc:
        logger.warning(
            "Predictive maintenance timed out for property %s after %.1fs",
            snapshot.property_id,
            effective_timeout,
        )
        raise PredictiveServiceError(
            "TimeoutError: Predictive maintenance analysis exceeded the request timeout."
        ) from exc
    except (
        PredictiveMaintenanceError,
        PredictiveConfigurationError,
        PredictiveMaintenanceAnalysisError,
        PredictiveMaintenanceDataError,
        PropertyIsolationError,
        ValueError,
    ) as exc:
        if _is_timeout_exception(exc):
            logger.warning(
                "Predictive maintenance HTTP timeout for property %s after %.1fs",
                snapshot.property_id,
                effective_timeout,
            )
            raise PredictiveServiceError(
                "TimeoutError: Predictive maintenance analysis exceeded the request timeout."
            ) from exc
        safe_msg = _sanitize_error_message(exc)
        logger.warning(
            "Predictive maintenance failed for property %s: %s",
            snapshot.property_id,
            safe_msg,
        )
        raise PredictiveServiceError(safe_msg) from exc
    except Exception as exc:
        safe_msg = _sanitize_error_message(exc)
        logger.warning(
            "Unexpected predictive maintenance failure for property %s: %s",
            snapshot.property_id,
            safe_msg,
        )
        raise PredictiveServiceError(safe_msg) from exc

    # Verify strict report invariants and property isolation on returned output.
    if report.property_id != target_prop_id:
        raise PredictiveServiceError("PropertyIsolationError: AI report property_id mismatch.")

    history_status = "empty_history" if snapshot.records == [] else "analyzed"
    return PredictiveServiceResult(
        property_id=snapshot.property_id,
        history_status=history_status,
        analyzed_record_count=report.analyzed_record_count,
        excluded_cancelled_count=snapshot.excluded_cancelled_count,
        fallback_record_count=snapshot.fallback_record_count,
        max_records_applied=snapshot.max_records_applied,
        truncated_by_limit=snapshot.truncated_by_limit,
        report=report,
    )


__all__ = [
    "DEFAULT_GROQ_TIMEOUT_SECONDS",
    "DEFAULT_HISTORY_LIMIT",
    "DEFAULT_MAX_CONCURRENT_CALLS",
    "DEFAULT_RATE_LIMIT_MAX_KEYS",
    "MAX_HISTORY_LIMIT",
    "MIN_HISTORY_LIMIT",
    "PredictiveOverloadError",
    "PredictiveRateLimitError",
    "PredictiveServiceError",
    "PredictiveServiceResult",
    "PropertyHistorySnapshot",
    "collect_property_maintenance_history",
    "enforce_predictive_rate_limit",
    "reset_predictive_rate_limiter",
    "run_predictive_maintenance_for_property",
]
