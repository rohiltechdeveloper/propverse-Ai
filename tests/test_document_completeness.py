"""Functional tests covering all 20 Document Completeness scenarios in PROPVERSE AI."""

from __future__ import annotations

from datetime import date

import pytest

from agents.document_verification.completeness_agent import (
    evaluate_document_completeness,
    get_default_requirement_template,
)
from schemas.document_completeness_schema import (
    DocumentCompletenessInput,
    DocumentRequirement,
    InvalidRequirementConfigurationError,
    PropertyVerificationContext,
    RequirementCondition,
    SubmittedDocumentInput,
)
from schemas.document_schema import DocumentClassificationOutput
from schemas.ocr_schema import OCRExtractedField


def _clf(
    doc_id: str,
    doc_type: str,
    *,
    confidence: float = 0.94,
    status: str = "classified",
    quality: str = "readable",
    review: bool = False,
) -> DocumentClassificationOutput:
    return DocumentClassificationOutput(
        document_id=doc_id,
        document_type=doc_type,  # type: ignore[arg-type]
        document_category="property_ownership" if "title" in doc_type or "oqood" in doc_type or "ownership" in doc_type else "identity",
        jurisdiction="dubai_uae",
        confidence_score=confidence,
        classification_status=status,  # type: ignore[arg-type]
        detected_indicators=["synthetic indicator"],
        document_source_format="scanned_ocr",
        document_quality=quality,  # type: ignore[arg-type]
        requires_human_review=review,
        classification_reason="Synthetic classification for completeness testing.",
    )


class TestDocumentCompletenessFunctional:
    """Covers complete packages, missing docs, duplicates, alternatives, OCR failures, expiry, and scoring."""

    EVAL_DATE = date(2026, 12, 30)

    def test_01_complete_property_ownership_package(self) -> None:
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-001",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-TD-1",
                        original_filename="title_deed.pdf",
                        classification_result=_clf("DOC-TD-1", "dld_electronic_title_deed"),
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="title_deed_number",
                                field_value="TD-990011",
                                normalized_value="TD-990011",
                                source_page=1,
                                confidence_score=0.95,
                                extraction_method="deterministic_regex",
                            )
                        ],
                    ),
                    SubmittedDocumentInput(
                        document_id="DOC-EID-1",
                        original_filename="emirates_id.png",
                        classification_result=_clf("DOC-EID-1", "uae_emirates_id"),
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="expiry_date",
                                field_value="2029-05-15",
                                normalized_value="2029-05-15",
                                source_page=1,
                                confidence_score=0.95,
                                extraction_method="deterministic_regex",
                            )
                        ],
                    ),
                ],
            )
        )
        assert res.overall_status == "complete"
        assert res.completeness_score == 1.0
        assert res.required_requirements == 2
        assert res.satisfied_requirements == 2
        assert res.missing_requirements == []
        assert res.human_review_required is False
        assert res.authenticity_verified is False
        assert res.legal_ownership_verified is False
        assert res.government_verified is False

    def test_02_missing_required_document(self) -> None:
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-002",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-TD-1",
                        classification_result=_clf("DOC-TD-1", "dld_electronic_title_deed"),
                    )
                ],
            )
        )
        assert res.overall_status == "incomplete"
        assert res.completeness_score == 0.5
        assert res.missing_requirements == ["REQ-OWN-IDENTITY"]
        assert res.satisfied_requirements == 1
        assert res.required_requirements == 2

    def test_03_multiple_missing_documents(self) -> None:
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-003",
                verification_scenario="mortgage_related_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[],
            )
        )
        assert res.overall_status == "incomplete"
        assert res.completeness_score == 0.0
        assert set(res.missing_requirements) == {"REQ-MTG-LETTER", "REQ-MTG-TITLE", "REQ-MTG-IDENTITY"}

    def test_04_duplicate_documents_detected_without_double_counting(self) -> None:
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-004",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-TD-1",
                        classification_result=_clf("DOC-TD-1", "dld_electronic_title_deed"),
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="title_deed_number",
                                field_value="TD-445566",
                                source_page=1,
                                confidence_score=0.95,
                                extraction_method="deterministic_regex",
                            )
                        ],
                    ),
                    SubmittedDocumentInput(
                        document_id="DOC-TD-2",
                        classification_result=_clf("DOC-TD-2", "dld_electronic_title_deed"),
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="title_deed_number",
                                field_value="TD-445566",
                                source_page=1,
                                confidence_score=0.90,
                                extraction_method="deterministic_regex",
                            )
                        ],
                    ),
                    SubmittedDocumentInput(
                        document_id="DOC-EID-1",
                        classification_result=_clf("DOC-EID-1", "uae_emirates_id"),
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="expiry_date",
                                field_value="2028-01-01",
                                source_page=1,
                                confidence_score=0.95,
                                extraction_method="deterministic_regex",
                            )
                        ],
                    ),
                ],
            )
        )
        assert len(res.duplicate_documents) == 1
        assert res.duplicate_documents[0].primary_document_id == "DOC-TD-1"
        assert res.duplicate_documents[0].duplicate_document_ids == ["DOC-TD-2"]
        assert res.overall_status == "needs_review"
        assert res.human_review_required is True

    def test_05_accepted_alternative_document(self) -> None:
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-005",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-CERT-1",
                        classification_result=_clf("DOC-CERT-1", "property_ownership_certificate"),
                    ),
                    SubmittedDocumentInput(
                        document_id="DOC-PASS-1",
                        classification_result=_clf("DOC-PASS-1", "passport"),
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="expiry_date",
                                field_value="2030-10-10",
                                source_page=1,
                                confidence_score=0.92,
                                extraction_method="mrz_parser",
                            )
                        ],
                    ),
                ],
            )
        )
        assert res.overall_status == "complete"
        assert res.completeness_score == 1.0
        req_map = {r.requirement_id: r for r in res.requirement_results}
        assert req_map["REQ-OWN-TITLE"].alternative_used is True
        assert req_map["REQ-OWN-IDENTITY"].alternative_used is True

    def test_06_unreadable_ocr_document_not_treated_as_missing_and_not_complete(self) -> None:
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-006",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-TD-UNREAD",
                        ocr_status="unreadable",
                        ocr_quality="unreadable",
                        classification_result=_clf("DOC-TD-UNREAD", "dld_electronic_title_deed", confidence=0.35, quality="unreadable", review=True),
                    ),
                    SubmittedDocumentInput(
                        document_id="DOC-EID-1",
                        classification_result=_clf("DOC-EID-1", "uae_emirates_id"),
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="expiry_date",
                                field_value="2028-06-01",
                                source_page=1,
                                confidence_score=0.95,
                                extraction_method="deterministic_regex",
                            )
                        ],
                    ),
                ],
            )
        )
        assert res.overall_status == "incomplete"
        assert res.unreadable_documents == ["DOC-TD-UNREAD"]
        assert "REQ-OWN-TITLE" not in res.missing_requirements
        req_map = {r.requirement_id: r for r in res.requirement_results}
        assert req_map["REQ-OWN-TITLE"].status == "unreadable"
        assert res.completeness_score == 0.5
        assert res.human_review_required is True

    def test_07_failed_ocr_document_flagged_without_false_missing_or_complete(self) -> None:
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-007",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-TD-FAIL",
                        ocr_status="failed",
                        submission_status="failed",
                        classification_result=None,
                    )
                ],
            )
        )
        assert res.overall_status == "unreadable_submission"
        assert res.unreadable_documents == ["DOC-TD-FAIL"]
        assert len(res.errors) >= 1
        assert res.human_review_required is True

    def test_08_low_confidence_classification_rejected_as_confirmed_match(self) -> None:
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-008",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-LOW-CONF",
                        classification_result=_clf("DOC-LOW-CONF", "dld_electronic_title_deed", confidence=0.45, status="classified"),
                    )
                ],
            )
        )
        assert res.overall_status == "incomplete"
        assert res.uncertain_matches == ["DOC-LOW-CONF"]
        assert res.completeness_score == 0.0
        assert res.human_review_required is True

    def test_09_uncertain_document_match_and_filename_not_trusted(self) -> None:
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-009",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-UNC",
                        original_filename="dld_electronic_title_deed.pdf",
                        classification_result=_clf("DOC-UNC", "unknown", confidence=0.40, status="unknown", review=True),
                    )
                ],
            )
        )
        assert res.uncertain_matches == ["DOC-UNC"]
        assert res.satisfied_requirements == 0
        assert res.human_review_required is True

    def test_10_expired_identity_document(self) -> None:
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-010",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-TD-1",
                        classification_result=_clf("DOC-TD-1", "dld_electronic_title_deed"),
                    ),
                    SubmittedDocumentInput(
                        document_id="DOC-EID-EXP",
                        classification_result=_clf("DOC-EID-EXP", "uae_emirates_id"),
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="issue_date",
                                field_value="2020-01-01",
                                source_page=1,
                                confidence_score=0.95,
                                extraction_method="deterministic_regex",
                            ),
                            OCRExtractedField(
                                field_name="expiry_date",
                                field_value="2025-12-31",
                                source_page=1,
                                confidence_score=0.95,
                                extraction_method="deterministic_regex",
                            ),
                        ],
                    ),
                ],
            )
        )
        assert res.overall_status == "incomplete"
        assert res.expired_documents == ["DOC-EID-EXP"]
        assert res.completeness_score == 0.5
        assert res.human_review_required is True

    def test_11_document_without_expiry_field_when_not_required_and_when_required(self) -> None:
        # Title deed has no expiry requirement -> expiry_not_applicable
        # Emirates ID has expiry_check_required=True and missing expiry_date -> expiry_unknown / incomplete
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-011",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-TD-NOEXP",
                        classification_result=_clf("DOC-TD-NOEXP", "dld_electronic_title_deed"),
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="issue_date",
                                field_value="2020-01-01",
                                source_page=1,
                                confidence_score=0.95,
                                extraction_method="deterministic_regex",
                            )
                        ],
                    ),
                    SubmittedDocumentInput(
                        document_id="DOC-EID-NOEXP",
                        classification_result=_clf("DOC-EID-NOEXP", "uae_emirates_id"),
                    ),
                ],
            )
        )
        doc_map = {d.document_id: d for d in res.document_assessments}
        assert doc_map["DOC-TD-NOEXP"].expiry_status == "expiry_not_applicable"
        assert doc_map["DOC-EID-NOEXP"].expiry_status == "expiry_unknown"
        assert "DOC-EID-NOEXP" in res.incomplete_documents
        assert res.completeness_score == 0.5

    def test_12_13_conditional_and_not_applicable_requirements(self) -> None:
        # Off-plan property without mortgage: Oqood becomes mandatory, Title Deed & Mortgage become not_applicable
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-012",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                property_context=PropertyVerificationContext(is_off_plan=True, has_mortgage=False),
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-OQOOD-1",
                        classification_result=_clf("DOC-OQOOD-1", "oqood_certificate"),
                    ),
                    SubmittedDocumentInput(
                        document_id="DOC-EID-1",
                        classification_result=_clf("DOC-EID-1", "uae_emirates_id"),
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="expiry_date",
                                field_value="2028-03-01",
                                source_page=1,
                                confidence_score=0.95,
                                extraction_method="deterministic_regex",
                            )
                        ],
                    ),
                ],
            )
        )
        assert "REQ-OWN-TITLE" in res.not_applicable_requirements
        assert "REQ-OWN-MORTGAGE" in res.not_applicable_requirements
        assert res.required_requirements == 2  # Oqood + Identity only
        assert res.completeness_score == 1.0
        assert res.overall_status == "complete"

    def test_14_empty_document_submission(self) -> None:
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-014",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[],
            )
        )
        assert res.overall_status == "incomplete"
        assert res.completeness_score == 0.0
        assert res.human_review_required is True
        assert any(w.code == "EMPTY_SUBMISSION" for w in res.warnings)

    def test_15_multiple_submitted_documents_isolated_across_requirements(self) -> None:
        # Submitting one document does not allow matching two unrelated mandatory requirements simultaneously
        custom_reqs = [
            DocumentRequirement(
                requirement_id="REQ-R1",
                document_type="dld_electronic_title_deed",
                display_name="Primary Deed",
            ),
            DocumentRequirement(
                requirement_id="REQ-R2",
                document_type="property_ownership_certificate",
                display_name="Secondary Deed Copy",
                allow_alternative_document=True,
                alternative_document_types=["dld_electronic_title_deed"],
                allow_shared_document=False,
            ),
        ]
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-015",
                verification_scenario="general_property_review",
                evaluation_date=self.EVAL_DATE,
                requirement_configuration=custom_reqs,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-TD-SINGLE",
                        classification_result=_clf("DOC-TD-SINGLE", "dld_electronic_title_deed"),
                    )
                ],
            )
        )
        assert res.satisfied_requirements == 1
        assert res.completeness_score == 0.5
        assert res.overall_status == "incomplete"

    @pytest.mark.parametrize(
        "scenario",
        [
            "property_ownership_verification",
            "property_purchase_verification",
            "property_sale_transfer_verification",
            "off_plan_property_verification",
            "mortgage_related_verification",
            "rental_tenancy_verification",
            "general_property_review",
        ],
    )
    def test_16_all_seven_verification_scenarios_supported(self, scenario: str) -> None:
        template = get_default_requirement_template(scenario)  # type: ignore[arg-type]
        assert len(template) >= 3
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id=f"VER-SCEN-{scenario[:8]}",
                verification_scenario=scenario,  # type: ignore[arg-type]
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[],
            )
        )
        assert res.scenario == scenario
        assert res.overall_status == "incomplete"

    def test_17_18_custom_and_invalid_requirement_configuration(self) -> None:
        custom = [
            DocumentRequirement(
                requirement_id="CUSTOM-BLD-PERMIT",
                document_type="building_permit",
                display_name="Building Permit",
                required=True,
                required_fields=["building_permit_number"],
                verification_notes="Custom rule",
            )
        ]
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-017",
                verification_scenario="general_property_review",
                evaluation_date=self.EVAL_DATE,
                requirement_configuration=custom,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-BP-1",
                        classification_result=_clf("DOC-BP-1", "building_permit"),
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="building_permit_number",
                                field_value="BP-778899",
                                source_page=1,
                                confidence_score=0.92,
                                extraction_method="deterministic_regex",
                            )
                        ],
                    )
                ],
            )
        )
        assert res.overall_status == "complete"
        assert res.completeness_score == 1.0

        with pytest.raises(InvalidRequirementConfigurationError):
            evaluate_document_completeness(
                {
                    "verification_id": "VER-018",
                    "verification_scenario": "general_property_review",
                    "evaluation_date": "2026-12-30",
                    "requirement_configuration": [],
                }
            )

        with pytest.raises(InvalidRequirementConfigurationError):
            DocumentRequirement(
                requirement_id="BAD-ALT",
                document_type="dld_electronic_title_deed",
                display_name="Bad Alt",
                allow_alternative_document=False,
                alternative_document_types=["passport"],
            )

    def test_19_20_score_excludes_not_applicable_and_optional_and_never_false_complete(self) -> None:
        # 2 required applicable + 1 conditional not_applicable + 1 optional missing
        # Optional map missing MUST NOT lower score below 1.0; not_applicable excluded from denominator.
        # Adding a low-confidence extra doc triggers review -> overall_status cannot be complete.
        res = evaluate_document_completeness(
            DocumentCompletenessInput(
                verification_id="VER-019",
                verification_scenario="property_ownership_verification",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    SubmittedDocumentInput(
                        document_id="DOC-TD-1",
                        classification_result=_clf("DOC-TD-1", "dld_electronic_title_deed"),
                    ),
                    SubmittedDocumentInput(
                        document_id="DOC-EID-1",
                        classification_result=_clf("DOC-EID-1", "uae_emirates_id"),
                        extracted_fields=[
                            OCRExtractedField(
                                field_name="expiry_date",
                                field_value="2028-01-01",
                                source_page=1,
                                confidence_score=0.94,
                                extraction_method="deterministic_regex",
                            )
                        ],
                    ),
                    SubmittedDocumentInput(
                        document_id="DOC-EXTRA-LOW",
                        classification_result=_clf("DOC-EXTRA-LOW", "dubai_property_map", confidence=0.40, status="uncertain"),
                    ),
                ],
            )
        )
        assert res.completeness_score == 1.0
        assert res.overall_status == "needs_review"
        assert res.overall_status != "complete"
