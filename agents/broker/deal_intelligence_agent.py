"""Phase 7 Deal Intelligence Agent: Offer Analysis, Comparison, Negotiation & Owner Report.

Strictly advisory: never accepts, rejects, modifies agreements, or guarantees financial/legal
outcomes. Never treats unverified buyer claims as verified capacity.
"""

from __future__ import annotations

from datetime import date
import logging
import os
from typing import Any, Mapping, Optional, Union

from agents.broker.security import inspect_broker_prompt_injection, redact_broker_pii, sanitize_broker_error
from agents.llm_config import create_groq_llm, invoke_structured_with_json_mode_fallback
from prompts.deal_intelligence_prompt import build_offer_analysis_messages
from schemas.broker_schema import BrokerAIConfigurationError, BrokerAIValidationError
from schemas.deal_intelligence_schema import (
    DealComparisonInput,
    DealLLMOverlayOutput,
    DealOfferAnalysisResult,
    DealOfferInput,
    DealRiskIndicator,
    FinancialSummary,
    NegotiationInsightsResult,
    NegotiationSuggestion,
    OfferComparisonMatrixRow,
    OfferComparisonResult,
    OwnerOfferReportInput,
    OwnerOfferReportResult,
    PaymentTermsSummary,
    TimelineAnalysis,
)

logger = logging.getLogger(__name__)


def _parse_iso_date(raw: Optional[str]) -> Optional[date]:
    if not raw:
        return None
    clean = raw.strip()[:10]
    try:
        return date.fromisoformat(clean)
    except ValueError:
        return None


def _compute_deterministic_analysis(inp: DealOfferInput) -> tuple[
    FinancialSummary,
    PaymentTermsSummary,
    TimelineAnalysis,
    float,
    list[DealRiskIndicator],
    list[str],
    list[str],
    list[str],
    list[NegotiationSuggestion],
    list[str],
]:
    warnings: list[str] = []
    risks: list[DealRiskIndicator] = []
    missing: list[str] = []
    strengths: list[str] = []
    concerns: list[str] = []
    suggestions: list[NegotiationSuggestion] = []

    variance_pct: Optional[float] = None
    if inp.asking_price and inp.asking_price > 0:
        variance_pct = round(((inp.offered_price - inp.asking_price) / inp.asking_price) * 100.0, 2)

    down_pct: Optional[float] = None
    if inp.down_payment is not None and inp.offered_price > 0:
        down_pct = round((inp.down_payment / inp.offered_price) * 100.0, 2)
        if inp.down_payment > inp.offered_price:
            risks.append(
                DealRiskIndicator(
                    code="CONFLICTING_DOWN_PAYMENT",
                    severity="HIGH",
                    title="Down payment exceeds offered price",
                    detail="Supplied down_payment is higher than offered_price; clarification required.",
                )
            )
            concerns.append("Down payment amount conflicts with offered price.")

    total_deductions: Optional[float] = None
    net_proceeds: Optional[float] = None
    net_basis = "Not calculated: fees and deductions were not supplied."
    if inp.fees_and_deductions:
        total_deductions = round(sum(float(f.amount) for f in inp.fees_and_deductions), 2)
        net_proceeds = round(inp.offered_price - total_deductions, 2)
        labels = ", ".join(f.label for f in inp.fees_and_deductions[:5])
        net_basis = f"Offered price minus supplied deductions ({labels})."

    fin_summary = FinancialSummary(
        offered_price=inp.offered_price,
        currency=inp.currency,
        asking_price=inp.asking_price,
        variance_vs_asking_pct=variance_pct,
        security_deposit=inp.security_deposit,
        down_payment=inp.down_payment,
        down_payment_pct=down_pct,
        total_supplied_deductions=total_deductions,
        estimated_net_proceeds=net_proceeds,
        net_proceeds_basis=net_basis,
    )

    if inp.transaction_type == "RENT" and inp.security_deposit is None:
        missing.append("Security deposit amount")
    if inp.transaction_type == "SALE" and inp.down_payment is None:
        missing.append("Down payment / advance deposit amount")
    if not inp.payment_schedule:
        missing.append("Payment schedule breakdown")
        suggestions.append(
            NegotiationSuggestion(
                action_type="request_payment_clarification",
                title="Request payment schedule breakdown",
                rationale="No tranche or instalment dates were provided with the offer.",
                suggested_talking_point="Please share milestone dates and percentages for advance/balance payments.",
            )
        )
    if not inp.financing_conditions:
        missing.append("Financing vs. cash terms")
        suggestions.append(
            NegotiationSuggestion(
                action_type="request_financing_confirmation",
                title="Confirm financing or cash source",
                rationale="Offer does not specify whether payment is self-funded or mortgage-dependent.",
                suggested_talking_point="Please clarify whether purchase relies on bank financing or direct funds.",
            )
        )
    if not inp.proposed_closing_date:
        missing.append("Proposed closing / move-in date")
        suggestions.append(
            NegotiationSuggestion(
                action_type="clarify_closing_date",
                title="Clarify target closing/handover date",
                rationale="No proposed closing or occupancy target date was specified.",
                suggested_talking_point="Could you confirm your target completion / move-in date?",
            )
        )
    if not inp.offer_expiration:
        missing.append("Offer expiration timestamp")
    if not inp.supplied_documents:
        missing.append("Supporting buyer verification documents")
        suggestions.append(
            NegotiationSuggestion(
                action_type="request_missing_documents",
                title="Request supporting verification documents",
                rationale="No KYC or readiness documents have been attached.",
                suggested_talking_point="Please provide ID and proof-of-funds/pre-approval documentation for review.",
            )
        )

    readiness_note = (
        f"Verified readiness evidence supplied: {inp.verified_readiness_evidence}"
        if inp.financial_readiness_verified and inp.verified_readiness_evidence
        else (
            "Verified readiness flag true."
            if inp.financial_readiness_verified
            else "Financial capacity is NOT independently verified; treat any buyer text claims as unverified."
        )
    )
    if not inp.financial_readiness_verified:
        risks.append(
            DealRiskIndicator(
                code="UNVERIFIED_FINANCIAL_CAPACITY",
                severity="MEDIUM",
                title="Buyer financial capacity unverified",
                detail="No verified proof of funds or lender pre-approval is confirmed yet.",
            )
        )

    fin_low = (inp.financing_conditions or "").lower()
    cont_low = " ".join(inp.contingencies).lower()
    if "cash" in fin_low and ("mortgage" in cont_low or "loan" in cont_low):
        risks.append(
            DealRiskIndicator(
                code="CONFLICTING_FINANCING_TERMS",
                severity="HIGH",
                title="Cash terms conflict with financing contingency",
                detail="Financing states cash while contingencies mention mortgage/loan approval.",
            )
        )
        concerns.append("Conflicting cash statement and mortgage contingency.")

    if inp.contingencies:
        concerns.append(f"Offer carries {len(inp.contingencies)} contingency condition(s).")
        suggestions.append(
            NegotiationSuggestion(
                action_type="negotiate_terms",
                title="Review and tighten contingencies",
                rationale=f"Contingencies present: {', '.join(inp.contingencies[:3])}.",
                suggested_talking_point="Consider setting explicit deadlines on all offer contingencies.",
            )
        )

    # Timeline parsing & conflict checks
    close_dt = _parse_iso_date(inp.proposed_closing_date)
    exp_dt = _parse_iso_date(inp.offer_expiration)
    timeline_notes: list[str] = []
    if close_dt and exp_dt and close_dt < exp_dt:
        risks.append(
            DealRiskIndicator(
                code="CONFLICTING_DATES",
                severity="HIGH",
                title="Proposed closing date precedes offer expiration",
                detail="Proposed closing date is earlier than the offer expiration date.",
            )
        )
        timeline_notes.append("Proposed closing date appears earlier than offer expiration.")

    if inp.proposed_closing_date and inp.offer_expiration:
        clarity = "CLEAR"
    elif inp.proposed_closing_date or inp.offer_expiration:
        clarity = "PARTIAL"
    else:
        clarity = "MISSING"

    timeline = TimelineAnalysis(
        proposed_closing_date=inp.proposed_closing_date,
        offer_expiration=inp.offer_expiration,
        timeline_clarity=clarity,
        timeline_notes=timeline_notes,
    )

    # Variance & counteroffer proposal (never auto-sent)
    if variance_pct is not None:
        if variance_pct >= 0:
            strengths.append(f"Offered price meets or exceeds asking price ({variance_pct:+.2f}%).")
        elif variance_pct <= -10.0:
            concerns.append(f"Offer is {abs(variance_pct):.1f}% below asking price.")
            midpoint = round((inp.offered_price + float(inp.asking_price or inp.offered_price)) / 2.0, 2)
            suggestions.append(
                NegotiationSuggestion(
                    action_type="consider_counteroffer",
                    title="Consider structured counteroffer proposal",
                    rationale=f"Offer sits {abs(variance_pct):.1f}% below asking price.",
                    suggested_talking_point=f"Owner may consider proposing {inp.currency} {midpoint:,.0f} subject to tighter deposit/timeline.",
                    proposed_counteroffer_amount=midpoint,
                )
            )

    if inp.financial_readiness_verified:
        strengths.append("Verified financial readiness evidence provided.")
    if inp.payment_schedule:
        strengths.append(f"Includes {len(inp.payment_schedule)} explicit payment schedule item(s).")
    if not inp.contingencies and inp.financing_conditions:
        strengths.append("No extra contingencies reported.")

    # Completeness score across 7 core fields
    checks = [
        inp.offered_price > 0,
        (inp.security_deposit is not None) if inp.transaction_type == "RENT" else (inp.down_payment is not None),
        len(inp.payment_schedule) > 0,
        bool(inp.financing_conditions),
        bool(inp.proposed_closing_date),
        bool(inp.offer_expiration),
        len(inp.supplied_documents) > 0 or inp.financial_readiness_verified,
    ]
    completeness = round((sum(1 for c in checks if c) / len(checks)) * 100.0, 1)

    if net_proceeds is not None and total_deductions and total_deductions > inp.offered_price:
        risks.append(
            DealRiskIndicator(
                code="EXCESSIVE_DEDUCTIONS",
                severity="CRITICAL",
                title="Supplied deductions exceed offered price",
                detail="Supplied fee deductions exceed total offer price.",
            )
        )

    for r in risks:
        if r.severity in {"HIGH", "CRITICAL"}:
            suggestions.append(
                NegotiationSuggestion(
                    action_type="highlight_risk",
                    title=f"Address {r.title}",
                    rationale=r.detail,
                    suggested_talking_point=f"Request written clarification on: {r.title}.",
                )
            )

    payment_terms = PaymentTermsSummary(
        payment_schedule_items=inp.payment_schedule,
        financing_conditions=inp.financing_conditions,
        contingencies=inp.contingencies,
        agreement_conditions=inp.agreement_conditions,
        financial_readiness_verified=inp.financial_readiness_verified,
        financial_readiness_note=readiness_note,
    )
    return fin_summary, payment_terms, timeline, completeness, risks, missing, strengths, concerns, suggestions, warnings


def analyze_property_offer(
    payload: Union[DealOfferInput, Mapping[str, Any]],
    *,
    use_mock: bool = False,
    llm: Optional[Any] = None,
) -> DealOfferAnalysisResult:
    """Analyze a single property offer and generate strictly advisory findings."""
    try:
        inp = payload if isinstance(payload, DealOfferInput) else DealOfferInput.model_validate(payload)
    except Exception as exc:
        raise BrokerAIValidationError(sanitize_broker_error(str(exc))) from exc

    (
        fin_summary,
        payment_terms,
        timeline,
        completeness,
        risks,
        missing,
        strengths,
        concerns,
        suggestions,
        warnings,
    ) = _compute_deterministic_analysis(inp)

    safe_info = inp.buyer_supporting_info
    if safe_info:
        redacted, changed = redact_broker_pii(safe_info)
        if changed:
            warnings.append("PII redacted from buyer supporting info before AI analysis.")
        if inspect_broker_prompt_injection(safe_info):
            warnings.append("Prompt-injection phrasing neutralized in buyer supporting info.")
        safe_info = redacted

    if completeness >= 75 and not any(r.severity in {"HIGH", "CRITICAL"} for r in risks):
        confidence: Any = "HIGH"
    elif completeness >= 45:
        confidence = "MEDIUM"
    else:
        confidence = "LOW"

    human_review = bool(
        missing
        or not inp.financial_readiness_verified
        or any(r.severity in {"HIGH", "CRITICAL", "MEDIUM"} for r in risks)
    )
    default_summary = (
        f"Advisory assessment for {inp.transaction_type} offer #{inp.offer_id} "
        f"({inp.currency} {inp.offered_price:,.2f}): completeness {completeness}%, "
        f"{len(risks)} risk indicator(s), {len(missing)} missing item(s). "
        "Final acceptance or rejection rests exclusively with the Property Owner."
    )

    if use_mock:
        return DealOfferAnalysisResult(
            offer_id=inp.offer_id,
            property_id=inp.property_id,
            transaction_type=inp.transaction_type,
            financial_summary=fin_summary,
            payment_terms=payment_terms,
            timeline_analysis=timeline,
            completeness_score=completeness,
            risk_indicators=risks,
            missing_information=missing,
            strengths=strengths,
            concerns=concerns,
            negotiation_insights=suggestions,
            confidence=confidence,
            human_review_required=human_review,
            advisory_summary=default_summary,
            warnings=warnings,
            processing_status="completed",
            model_metadata={"mode": "deterministic_mock"},
        )

    try:
        client = llm if llm is not None else create_groq_llm(error_cls=BrokerAIConfigurationError)
        messages = build_offer_analysis_messages(
            offer_facts={
                "offer_id": str(inp.offer_id),
                "property_id": inp.property_id,
                "transaction_type": inp.transaction_type,
                "offered_price": inp.offered_price,
                "currency": inp.currency,
                "asking_price": inp.asking_price,
                "payment_schedule": inp.payment_schedule,
                "financing_conditions": inp.financing_conditions,
                "contingencies": inp.contingencies,
                "buyer_supporting_info": safe_info,
                "financial_readiness_verified": inp.financial_readiness_verified,
            },
            deterministic_findings={
                "completeness_score": completeness,
                "missing_information": missing,
                "risk_codes": [r.code for r in risks],
                "strengths": strengths,
                "concerns": concerns,
            },
        )
        overlay = invoke_structured_with_json_mode_fallback(
            client,
            DealLLMOverlayOutput,
            messages,
            logger=logger,
        )
        if not isinstance(overlay, DealLLMOverlayOutput):
            overlay = DealLLMOverlayOutput.model_validate(overlay)

        merged_strengths = list(dict.fromkeys([*strengths, *overlay.strengths]))[:10]
        merged_concerns = list(dict.fromkeys([*concerns, *overlay.concerns]))[:10]
        return DealOfferAnalysisResult(
            offer_id=inp.offer_id,
            property_id=inp.property_id,
            transaction_type=inp.transaction_type,
            financial_summary=fin_summary,
            payment_terms=payment_terms,
            timeline_analysis=timeline,
            completeness_score=completeness,
            risk_indicators=risks,
            missing_information=missing,
            strengths=merged_strengths,
            concerns=merged_concerns,
            negotiation_insights=suggestions,
            confidence=confidence,
            human_review_required=human_review,
            advisory_summary=overlay.advisory_summary,
            warnings=warnings,
            processing_status="completed",
            model_metadata={"model": os.getenv("GROQ_MODEL", "groq")},
        )
    except Exception as exc:
        warnings.append(f"LLM unavailable; deterministic analysis returned ({sanitize_broker_error(str(exc))}).")
        return DealOfferAnalysisResult(
            offer_id=inp.offer_id,
            property_id=inp.property_id,
            transaction_type=inp.transaction_type,
            financial_summary=fin_summary,
            payment_terms=payment_terms,
            timeline_analysis=timeline,
            completeness_score=completeness,
            risk_indicators=risks,
            missing_information=missing,
            strengths=strengths,
            concerns=concerns,
            negotiation_insights=suggestions,
            confidence=confidence,
            human_review_required=human_review,
            advisory_summary=default_summary,
            warnings=warnings,
            processing_status="fallback_deterministic",
            model_metadata={"mode": "fallback_deterministic"},
        )


def compare_property_offers(
    payload: Union[DealComparisonInput, Mapping[str, Any]],
    *,
    use_mock: bool = False,
    llm: Optional[Any] = None,
) -> OfferComparisonResult:
    """Compare eligible offers side-by-side transparently without auto-selecting highest price."""
    try:
        inp = payload if isinstance(payload, DealComparisonInput) else DealComparisonInput.model_validate(payload)
    except Exception as exc:
        raise BrokerAIValidationError(sanitize_broker_error(str(exc))) from exc

    analyses = [analyze_property_offer(o, use_mock=use_mock, llm=llm) for o in inp.offers]
    tx_type = inp.transaction_type or analyses[0].transaction_type
    max_price = max(a.financial_summary.offered_price for a in analyses)

    rows: list[OfferComparisonMatrixRow] = []
    for a in analyses:
        ratio = a.financial_summary.offered_price / max_price if max_price > 0 else 1.0
        fin_attr = "HIGH" if ratio >= 0.96 else ("MEDIUM" if ratio >= 0.88 else "LOW")

        has_high_risk = any(r.severity in {"HIGH", "CRITICAL"} for r in a.risk_indicators)
        if a.payment_terms.financial_readiness_verified and not a.payment_terms.contingencies and not has_high_risk:
            certainty = "HIGH"
        elif not has_high_risk and a.completeness_score >= 50:
            certainty = "MEDIUM"
        else:
            certainty = "LOW"

        tl = "HIGH" if a.timeline_analysis.timeline_clarity == "CLEAR" else (
            "MEDIUM" if a.timeline_analysis.timeline_clarity == "PARTIAL" else "LOW"
        )
        rows.append(
            OfferComparisonMatrixRow(
                offer_id=a.offer_id,
                offered_price=a.financial_summary.offered_price,
                currency=a.financial_summary.currency,
                estimated_net_proceeds=a.financial_summary.estimated_net_proceeds,
                financial_attractiveness=fin_attr,
                transaction_certainty=certainty,
                timeline_attractiveness=tl,
                completeness_score=a.completeness_score,
                outstanding_conditions=[*a.payment_terms.contingencies, *a.missing_information],
                risks=[r.title for r in a.risk_indicators],
                strengths=a.strengths,
                evidence_summary=(
                    f"Completeness {a.completeness_score}%, Certainty {certainty}, "
                    f"Timeline {a.timeline_analysis.timeline_clarity}, Risks {len(a.risk_indicators)}."
                ),
            )
        )

    neutral_notes = [
        "Highest-priced offer is NOT automatically selected; evaluate transaction certainty, contingencies, and verified readiness.",
    ]
    if len({r.currency for r in rows}) > 1:
        neutral_notes.append("Offers contain mixed currencies; direct price comparisons require verified conversion.")
    if any(not a.payment_terms.financial_readiness_verified for a in analyses):
        neutral_notes.append("One or more offers lack verified proof of funds or pre-approval.")

    return OfferComparisonResult(
        property_id=inp.property_id,
        transaction_type=tx_type,
        offer_count=len(rows),
        comparison_matrix=rows,
        neutral_considerations=neutral_notes,
        processing_status="fallback_deterministic" if any(a.processing_status == "fallback_deterministic" for a in analyses) else "completed",
        model_metadata={"mode": "deterministic_mock" if use_mock else "advisory_comparison"},
    )


def generate_negotiation_insights(
    payload: Union[DealOfferInput, Mapping[str, Any]],
    *,
    use_mock: bool = False,
    llm: Optional[Any] = None,
) -> NegotiationInsightsResult:
    """Generate non-binding negotiation recommendations and talking points."""
    analysis = analyze_property_offer(payload, use_mock=use_mock, llm=llm)
    negotiable: list[str] = ["Price / deposit balance", "Closing or possession timeline"]
    if analysis.payment_terms.contingencies:
        negotiable.append("Contingency removal deadlines")
    if analysis.payment_terms.agreement_conditions:
        negotiable.append("Special agreement conditions")

    return NegotiationInsightsResult(
        offer_id=analysis.offer_id,
        property_id=analysis.property_id,
        transaction_type=analysis.transaction_type,
        suggestions=analysis.negotiation_insights,
        negotiable_terms=negotiable,
        potential_risks=[r.title for r in analysis.risk_indicators],
        processing_status=analysis.processing_status,
        model_metadata=analysis.model_metadata,
    )


def generate_owner_offer_report(
    payload: Union[OwnerOfferReportInput, Mapping[str, Any]],
    *,
    use_mock: bool = False,
    llm: Optional[Any] = None,
) -> OwnerOfferReportResult:
    """Generate comprehensive Owner-facing decision support report across property offers."""
    try:
        inp = payload if isinstance(payload, OwnerOfferReportInput) else OwnerOfferReportInput.model_validate(payload)
    except Exception as exc:
        raise BrokerAIValidationError(sanitize_broker_error(str(exc))) from exc

    analyses = [analyze_property_offer(o, use_mock=use_mock, llm=llm) for o in inp.offers]
    comparison = compare_property_offers(
        {"property_id": inp.property_id, "offers": inp.offers},
        use_mock=use_mock,
        llm=llm,
    )
    prop_label = inp.property_title or f"Property #{inp.property_id}"
    summary = (
        f"Evaluated {len(analyses)} offer(s) for {prop_label}. "
        + " ".join(comparison.neutral_considerations)
    )
    next_steps = [
        "Request missing readiness documents or payment clarification before committing.",
        "If proposing revised terms, issue a counteroffer explicitly as Owner.",
        "Accept or reject only after verifying buyer readiness and closing timeline.",
    ]
    return OwnerOfferReportResult(
        property_id=inp.property_id,
        property_title=inp.property_title,
        executive_summary=summary,
        offer_analyses=analyses,
        comparison=comparison,
        owner_next_steps=next_steps,
        processing_status="fallback_deterministic" if any(a.processing_status == "fallback_deterministic" for a in analyses) else "completed",
        model_metadata={"offer_count": len(analyses)},
    )
