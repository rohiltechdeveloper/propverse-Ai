"""Pydantic v2 schemas for Phase 7: Deal Intelligence Agent."""

from __future__ import annotations

import re
from typing import Any, Literal, Optional, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from schemas.broker_schema import (
    BrokerAIError,
    BrokerAIConfigurationError,
    BrokerAIExecutionError,
    BrokerAIValidationError,
    MAX_LIST_ITEMS,
    _CONTROL_CHAR_RE,
    _clean_string_list,
    _clean_text,
)

TransactionType = Literal["SALE", "RENT"]
ConfidenceLevel = Literal["LOW", "MEDIUM", "HIGH"]
RiskSeverity = Literal["LOW", "MEDIUM", "HIGH", "CRITICAL"]

_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")


class SuppliedFeeItem(BaseModel):
    """Explicitly supplied fee or deduction used only for grounded net-proceeds math."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    label: str = Field(..., min_length=1, max_length=120)
    amount: float = Field(..., ge=0.0, le=1e12)


class DealOfferInput(BaseModel):
    """Validated offer input submitted by authorized FastAPI backend (never fabricated)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    offer_id: Union[int, str]
    property_id: int = Field(..., ge=1)
    transaction_type: TransactionType
    offered_price: float = Field(..., gt=0.0, le=1e12)
    currency: str = Field(default="INR", max_length=8)
    asking_price: Optional[float] = Field(default=None, gt=0.0, le=1e12)

    security_deposit: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    down_payment: Optional[float] = Field(default=None, ge=0.0, le=1e12)
    payment_schedule: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)
    financing_conditions: Optional[str] = Field(default=None, max_length=800)
    contingencies: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)
    proposed_closing_date: Optional[str] = Field(default=None, max_length=32)
    agreement_conditions: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)
    offer_expiration: Optional[str] = Field(default=None, max_length=32)
    buyer_supporting_info: Optional[str] = Field(default=None, max_length=2000)

    financial_readiness_verified: bool = False
    verified_readiness_evidence: Optional[str] = Field(default=None, max_length=600)
    supplied_documents: list[str] = Field(default_factory=list, max_length=MAX_LIST_ITEMS)
    fees_and_deductions: list[SuppliedFeeItem] = Field(default_factory=list, max_length=20)
    handler_role: Literal["owner", "broker"] = "owner"

    @field_validator("transaction_type", mode="before")
    @classmethod
    def _norm_tx_type(cls, value: Any) -> str:
        low = str(value or "").strip().lower()
        if low in {"sale", "buy", "sell"}:
            return "SALE"
        if low in {"rent", "rental", "lease"}:
            return "RENT"
        raise ValueError("transaction_type must be 'SALE' or 'RENT'.")

    @field_validator("currency")
    @classmethod
    def _val_currency(cls, value: Optional[str]) -> str:
        upper = (value or "INR").strip().upper()
        if not _CURRENCY_RE.match(upper):
            raise ValueError("currency must be a 3-letter ISO currency code.")
        return upper

    @field_validator("payment_schedule", "contingencies", "agreement_conditions", "supplied_documents", mode="before")
    @classmethod
    def _coerce_lists(cls, value: Any) -> list[str]:
        if value is None:
            return []
        if isinstance(value, str):
            parts = [p.strip() for p in re.split(r"[\n;]+", value) if p.strip()]
            return _clean_string_list(parts)
        if isinstance(value, list):
            return _clean_string_list([str(x) for x in value])
        raise ValueError("Expected list of strings or string.")

    @field_validator("buyer_supporting_info", "financing_conditions", "verified_readiness_evidence")
    @classmethod
    def _clean_opt_text(cls, value: Optional[str]) -> Optional[str]:
        return _clean_text(value, max_len=2000)


class FinancialSummary(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    offered_price: float
    currency: str
    asking_price: Optional[float] = None
    variance_vs_asking_pct: Optional[float] = None
    security_deposit: Optional[float] = None
    down_payment: Optional[float] = None
    down_payment_pct: Optional[float] = None
    total_supplied_deductions: Optional[float] = None
    estimated_net_proceeds: Optional[float] = None
    net_proceeds_basis: str


class PaymentTermsSummary(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    payment_schedule_items: list[str] = Field(default_factory=list)
    financing_conditions: Optional[str] = None
    contingencies: list[str] = Field(default_factory=list)
    agreement_conditions: list[str] = Field(default_factory=list)
    financial_readiness_verified: bool = False
    financial_readiness_note: str


class TimelineAnalysis(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    proposed_closing_date: Optional[str] = None
    offer_expiration: Optional[str] = None
    timeline_clarity: Literal["CLEAR", "PARTIAL", "MISSING"]
    timeline_notes: list[str] = Field(default_factory=list)


class DealRiskIndicator(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    code: str
    severity: RiskSeverity
    title: str
    detail: str


class NegotiationSuggestion(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    action_type: Literal[
        "request_payment_clarification",
        "request_missing_documents",
        "consider_counteroffer",
        "clarify_closing_date",
        "request_financing_confirmation",
        "negotiate_terms",
        "highlight_risk",
    ]
    title: str
    rationale: str
    suggested_talking_point: str
    proposed_counteroffer_amount: Optional[float] = None
    proposal_only: Literal[True] = True
    binding: Literal[False] = False


class DealLLMOverlayOutput(BaseModel):
    """Structured advisory overlay returned by Groq LLM (non-binding)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    strengths: list[str] = Field(default_factory=list, max_length=12)
    concerns: list[str] = Field(default_factory=list, max_length=12)
    negotiation_talking_points: list[str] = Field(default_factory=list, max_length=8)
    advisory_summary: str = Field(..., min_length=10, max_length=1500)

    @field_validator("strengths", "concerns", "negotiation_talking_points", mode="before")
    @classmethod
    def _coerce_null_list(cls, value: Any) -> list[Any]:
        if value is None:
            return []
        return value


class DealOfferAnalysisResult(BaseModel):
    """Complete advisory Deal Offer Analysis (never accepts/rejects or auto-commits)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    offer_id: Union[int, str]
    property_id: int
    transaction_type: TransactionType
    financial_summary: FinancialSummary
    payment_terms: PaymentTermsSummary
    timeline_analysis: TimelineAnalysis
    completeness_score: float = Field(..., ge=0.0, le=100.0)
    risk_indicators: list[DealRiskIndicator] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    concerns: list[str] = Field(default_factory=list)
    negotiation_insights: list[NegotiationSuggestion] = Field(default_factory=list)
    confidence: ConfidenceLevel
    human_review_required: bool
    advisory_only: Literal[True] = True
    can_auto_accept: Literal[False] = False
    advisory_summary: str
    warnings: list[str] = Field(default_factory=list)
    processing_status: Literal["completed", "fallback_deterministic"] = "completed"
    model_metadata: dict[str, Any] = Field(default_factory=dict)


class DealComparisonInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int = Field(..., ge=1)
    transaction_type: Optional[TransactionType] = None
    handler_role: Literal["owner", "broker"] = "owner"
    offers: list[DealOfferInput] = Field(..., min_length=1, max_length=25)


class OfferComparisonMatrixRow(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    offer_id: Union[int, str]
    offered_price: float
    currency: str
    estimated_net_proceeds: Optional[float] = None
    financial_attractiveness: Literal["HIGH", "MEDIUM", "LOW"]
    transaction_certainty: Literal["HIGH", "MEDIUM", "LOW"]
    timeline_attractiveness: Literal["HIGH", "MEDIUM", "LOW"]
    completeness_score: float
    outstanding_conditions: list[str] = Field(default_factory=list)
    risks: list[str] = Field(default_factory=list)
    strengths: list[str] = Field(default_factory=list)
    evidence_summary: str


class OfferComparisonResult(BaseModel):
    """Transparent comparison matrix (never auto-selects highest price as winner)."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int
    transaction_type: TransactionType
    offer_count: int
    comparison_matrix: list[OfferComparisonMatrixRow]
    neutral_considerations: list[str] = Field(default_factory=list)
    highest_price_not_auto_selected: Literal[True] = True
    advisory_only: Literal[True] = True
    owner_decision_required: Literal[True] = True
    processing_status: Literal["completed", "fallback_deterministic"] = "completed"
    model_metadata: dict[str, Any] = Field(default_factory=dict)


class NegotiationInsightsResult(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    offer_id: Union[int, str]
    property_id: int
    transaction_type: TransactionType
    suggestions: list[NegotiationSuggestion]
    negotiable_terms: list[str] = Field(default_factory=list)
    potential_risks: list[str] = Field(default_factory=list)
    advisory_only: Literal[True] = True
    binding_action_taken: Literal[False] = False
    processing_status: Literal["completed", "fallback_deterministic"] = "completed"
    model_metadata: dict[str, Any] = Field(default_factory=dict)


class OwnerOfferReportInput(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int = Field(..., ge=1)
    property_title: Optional[str] = Field(default=None, max_length=200)
    offers: list[DealOfferInput] = Field(..., min_length=1, max_length=25)
    focus_offer_id: Optional[Union[int, str]] = None


class OwnerOfferReportResult(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    property_id: int
    property_title: Optional[str] = None
    executive_summary: str
    offer_analyses: list[DealOfferAnalysisResult]
    comparison: Optional[OfferComparisonResult] = None
    owner_next_steps: list[str] = Field(default_factory=list)
    only_owner_can_decide: Literal[True] = True
    advisory_only: Literal[True] = True
    processing_status: Literal["completed", "fallback_deterministic"] = "completed"
    model_metadata: dict[str, Any] = Field(default_factory=dict)
