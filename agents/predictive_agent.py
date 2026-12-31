"""Predictive Maintenance Agent for analyzing property history and preventive risks."""

from __future__ import annotations

from collections import defaultdict
import re
from typing import TYPE_CHECKING, Any, Literal, Mapping, Optional, Sequence

from dotenv import load_dotenv
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field, field_validator

from agents.llm_config import create_groq_llm
from schemas.complaint_schema import IssueType, SeverityLevel
from schemas.workflow_schema import PropertyIsolationError

if TYPE_CHECKING:
    from workflows.property_memory_workflow import (
        PropertyMaintenanceRecord,
        PropertyPassport,
        RecurringIssueSummary,
    )

RiskLevel = Literal["low", "medium", "high"]


class PredictiveMaintenanceError(Exception):
    """Base exception for errors raised by the Predictive Maintenance Agent."""


class PredictiveMaintenanceDataError(PredictiveMaintenanceError, ValueError):
    """Raised when input PropertyPassport or property data is invalid."""


class PredictiveConfigurationError(PredictiveMaintenanceError):
    """Raised when required Groq environment configuration is missing."""


class PredictiveMaintenanceAnalysisError(PredictiveMaintenanceError):
    """Raised when LLM output fails validation or references ungrounded data."""


class PredictiveMaintenanceRecommendation(BaseModel):
    """Structured preventive maintenance recommendation grounded in property history."""

    model_config = ConfigDict(str_strip_whitespace=True)

    property_id: str = Field(..., min_length=1)
    issue_type: IssueType
    maintenance_pattern: str = Field(..., min_length=1)
    supporting_evidence: list[str] = Field(..., min_length=1)
    supporting_complaint_ids: list[str] = Field(..., min_length=1)
    risk_level: RiskLevel
    suggested_preventive_action: str = Field(..., min_length=1)
    cause_status: Literal["suspected"] = "suspected"
    is_cause_confirmed: Literal[False] = False
    is_future_failure_certain: Literal[False] = False

    @field_validator("supporting_evidence", "supporting_complaint_ids")
    @classmethod
    def validate_non_empty_entries(cls, values: list[str]) -> list[str]:
        cleaned = [item.strip() for item in values if item.strip()]
        if len(cleaned) != len(values):
            raise ValueError("List entries must be non-empty strings.")
        return cleaned


class PredictiveMaintenanceReport(BaseModel):
    """Structured output returned by the Predictive Maintenance Agent."""

    model_config = ConfigDict(str_strip_whitespace=True)

    property_id: str = Field(..., min_length=1)
    analyzed_record_count: int = Field(..., ge=0)
    recommendations: list[PredictiveMaintenanceRecommendation] = Field(default_factory=list)
    active_emergencies_unaffected: Literal[True] = True
    repair_job_created: Literal[False] = False
    technician_dispatched: Literal[False] = False
    approval_granted: Literal[False] = False
    passport_mutated: Literal[False] = False


PREDICTIVE_SYSTEM_PROMPT = """You are a senior residential predictive maintenance specialist for PROPVERSE AI.
Your job is to review a single property's recorded maintenance history and recurring-issue summaries and return a structured PredictiveMaintenanceReport.

Strict Grounding and Uncertainty Rules:
1. Base every recommendation strictly on the supplied maintenance records and recurring issue summaries for the single target property_id.
2. Never invent equipment models, inspection results, dates, costs, or maintenance events that are not in the input.
3. Cite only actual complaint_id values from the supplied history in `supporting_complaint_ids` and `supporting_evidence`.
4. Never claim that a future failure is certain (`is_future_failure_certain` must be `false`).
5. Never mark an underlying cause as confirmed from complaint history alone (`cause_status` must be `"suspected"` and `is_cause_confirmed` must be `false`).
6. Assign `risk_level` (`"low"`, `"medium"`, or `"high"`) conservatively from recorded severity, recurrence count, and verification outcomes.
7. Never claim that active emergencies are resolved or downgraded, and never claim that a repair job was created, approved, or dispatched.
8. If there are no meaningful recurring or preventive risk patterns supported by the history, return an empty `recommendations` list.
9. Return only structured output matching PredictiveMaintenanceReport."""


class PredictiveHistoryRecord(BaseModel):
    """Storage-agnostic maintenance history input accepted from FastAPI or in-memory memory."""

    model_config = ConfigDict(str_strip_whitespace=True)

    complaint_id: str = Field(..., min_length=1)
    property_id: str = Field(..., min_length=1)
    issue_type: IssueType
    severity: SeverityLevel
    tier: str = Field(..., min_length=1)
    required_skill: str = Field(default="general_maintenance", min_length=1)
    repair_job_status: Optional[str] = None
    verification_status: Optional[str] = None


class _RecurringPatternSummary(BaseModel):
    issue_type: IssueType
    required_skill: str
    occurrence_count: int
    complaint_ids: list[str]
    root_cause_confirmed: Literal[False] = False


def _normalize_skill_key(skill: str) -> str:
    cleaned = re.sub(r"[\s\-/]+", "_", skill.strip().lower())
    return re.sub(r"_+", "_", cleaned).strip("_")


def _compute_recurring_summaries(
    records: Sequence[Any],
    *,
    min_occurrences: int = 2,
) -> list[_RecurringPatternSummary]:
    grouped: dict[tuple[IssueType, str], list[Any]] = defaultdict(list)
    for rec in records:
        grouped[(rec.issue_type, _normalize_skill_key(rec.required_skill))].append(rec)

    summaries: list[_RecurringPatternSummary] = []
    for (issue_type, _), items in sorted(grouped.items()):
        distinct_ids: list[str] = []
        seen: set[str] = set()
        for item in items:
            if item.complaint_id not in seen:
                seen.add(item.complaint_id)
                distinct_ids.append(item.complaint_id)
        if len(distinct_ids) >= min_occurrences:
            summaries.append(
                _RecurringPatternSummary(
                    issue_type=issue_type,
                    required_skill=items[0].required_skill,
                    occurrence_count=len(distinct_ids),
                    complaint_ids=distinct_ids,
                )
            )
    return summaries


def _format_record_evidence(record: Any) -> str:
    """Build one grounded evidence line from a PropertyMaintenanceRecord."""
    return (
        f"Complaint {record.complaint_id}: issue_type={record.issue_type}, "
        f"severity={record.severity}, tier={record.tier}, "
        f"repair_job_status={record.repair_job_status or 'not_recorded'}, "
        f"verification_status={record.verification_status or 'not_recorded'}"
    )


def _build_predictive_messages(
    property_id: str,
    records: Sequence[Any],
    recurring_issues: Sequence[Any],
) -> list[BaseMessage]:
    """Build system and human messages for LLM predictive maintenance analysis."""
    record_lines = [_format_record_evidence(rec) for rec in records]
    recurring_lines = [
        (
            f"- issue_type={item.issue_type}, required_skill={item.required_skill}, "
            f"occurrence_count={item.occurrence_count}, complaint_ids={item.complaint_ids}, "
            f"root_cause_confirmed={item.root_cause_confirmed}"
        )
        for item in recurring_issues
    ]

    human_sections = [
        f"Target property_id: {property_id}",
        f"Total maintenance records: {len(records)}",
        "Maintenance Records:",
        *record_lines,
    ]
    if recurring_lines:
        human_sections.append("Recurring Issue Summaries (from Property Memory):")
        human_sections.extend(recurring_lines)

    return [
        SystemMessage(content=PREDICTIVE_SYSTEM_PROMPT),
        HumanMessage(content="\n".join(human_sections)),
    ]


def _create_groq_llm() -> Any:
    """Load Groq configuration from project-root .env and create a Groq LLM client."""
    return create_groq_llm(
        error_cls=PredictiveConfigurationError,
        dotenv_loader=load_dotenv,
        chat_openai_cls=ChatOpenAI,
    )


def _validate_report_grounding(
    report: PredictiveMaintenanceReport,
    property_id: str,
    records: Sequence[Any],
) -> PredictiveMaintenanceReport:
    """Ensure LLM output only references the target property and supplied complaint IDs."""
    if report.property_id != property_id:
        raise PredictiveMaintenanceAnalysisError(
            f"LLM output property_id '{report.property_id}' does not match '{property_id}'."
        )

    known_complaint_ids = {rec.complaint_id for rec in records}
    for item in report.recommendations:
        if item.property_id != property_id:
            raise PredictiveMaintenanceAnalysisError(
                f"Recommendation property_id '{item.property_id}' violates isolation for '{property_id}'."
            )
        unknown_ids = [cid for cid in item.supporting_complaint_ids if cid not in known_complaint_ids]
        if unknown_ids:
            raise PredictiveMaintenanceAnalysisError(
                f"LLM output referenced ungrounded complaint_ids: {', '.join(unknown_ids)}."
            )

    return report.model_copy(update={"analyzed_record_count": len(records)})


def _run_predictive_over_records(
    property_id: str,
    records: Sequence[Any],
    recurring_issues: Sequence[Any],
    *,
    llm: Optional[Any] = None,
) -> PredictiveMaintenanceReport:
    """Execute Groq predictive analysis and grounding verification over isolated property records."""
    if not records:
        return PredictiveMaintenanceReport(
            property_id=property_id,
            analyzed_record_count=0,
            recommendations=[],
        )

    messages = _build_predictive_messages(property_id, records, recurring_issues)
    client = llm if llm is not None else _create_groq_llm()

    try:
        structured_llm = client.with_structured_output(PredictiveMaintenanceReport)
        result = structured_llm.invoke(messages)
        if isinstance(result, PredictiveMaintenanceReport):
            parsed = result
        elif isinstance(result, dict):
            parsed = PredictiveMaintenanceReport.model_validate(result)
        else:
            raise PredictiveMaintenanceAnalysisError(
                f"Unexpected structured output type returned by LLM: {type(result).__name__}"
            )
    except PredictiveMaintenanceError:
        raise
    except Exception as exc:
        raise PredictiveMaintenanceAnalysisError(
            f"Failed to generate predictive maintenance report with LLM: {exc}"
        ) from exc

    return _validate_report_grounding(parsed, property_id, records)


def analyze_predictive_history(
    property_id: str,
    history_records: Sequence[PredictiveHistoryRecord | Mapping[str, Any]],
    *,
    llm: Optional[Any] = None,
) -> PredictiveMaintenanceReport:
    """Analyze backend-supplied maintenance history dicts without requiring PropertyPassport."""
    if not isinstance(property_id, str) or not property_id.strip():
        raise PredictiveMaintenanceDataError("property_id must be a non-empty string.")
    clean_property_id = property_id.strip()

    if (
        history_records is None
        or isinstance(history_records, (str, bytes, Mapping))
        or not isinstance(history_records, Sequence)
    ):
        raise PredictiveMaintenanceDataError("history_records must be a sequence of history mappings.")

    validated: list[PredictiveHistoryRecord] = []
    for item in history_records:
        if isinstance(item, PredictiveHistoryRecord):
            rec = item
        elif isinstance(item, Mapping):
            try:
                rec = PredictiveHistoryRecord.model_validate(item)
            except Exception as exc:
                raise PredictiveMaintenanceDataError(f"Invalid predictive history record: {exc}") from exc
        else:
            raise PredictiveMaintenanceDataError(
                "Each history record must be a PredictiveHistoryRecord or mapping."
            )
        if rec.property_id != clean_property_id:
            raise PropertyIsolationError(
                f"Property isolation violation: record '{rec.complaint_id}' belongs to "
                f"'{rec.property_id}', expected '{clean_property_id}'."
            )
        validated.append(rec)

    recurring = _compute_recurring_summaries(validated)
    return _run_predictive_over_records(
        clean_property_id,
        validated,
        recurring,
        llm=llm,
    )


def analyze_predictive_maintenance(
    passport: PropertyPassport,
    *,
    property_id: Optional[str] = None,
    llm: Optional[Any] = None,
) -> PredictiveMaintenanceReport:
    """Analyze a PropertyPassport's history for preventive maintenance risks using Groq.

    Args:
        passport: Isolated PropertyPassport containing historical maintenance records.
        property_id: Optional target property_id verified against passport.property_id.
        llm: Optional ChatOpenAI-compatible client supporting `.with_structured_output()`.

    Returns:
        Validated PredictiveMaintenanceReport with grounded recommendations only.

    Raises:
        PredictiveMaintenanceDataError: If passport is invalid.
        PropertyIsolationError: If property_id or any record violates isolation.
        PredictiveConfigurationError: If Groq configuration is missing or invalid.
        PredictiveMaintenanceAnalysisError: If LLM invocation or grounding fails.
    """
    from workflows.property_memory_workflow import (
        PropertyPassport as RuntimePropertyPassport,
        find_recurring_issues,
        get_property_history,
    )

    if not isinstance(passport, RuntimePropertyPassport):
        raise PredictiveMaintenanceDataError("passport must be a PropertyPassport instance.")

    records = get_property_history(passport, property_id=property_id)
    for rec in records:
        if rec.property_id != passport.property_id:
            raise PropertyIsolationError(
                f"Property isolation violation: record '{rec.complaint_id}' belongs to "
                f"'{rec.property_id}', expected '{passport.property_id}'."
            )

    if not records:
        return PredictiveMaintenanceReport(
            property_id=passport.property_id,
            analyzed_record_count=0,
            recommendations=[],
        )

    recurring_issues = find_recurring_issues(passport)
    return _run_predictive_over_records(
        passport.property_id,
        records,
        recurring_issues,
        llm=llm,
    )
