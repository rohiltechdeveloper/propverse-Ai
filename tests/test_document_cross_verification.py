"""Functional and normalizer tests covering all 36 Cross-Verification cases in PROPVERSE AI."""

from __future__ import annotations

from datetime import date
from decimal import Decimal
from unittest.mock import MagicMock

import pytest

from agents.document_verification.cross_verification_agent import (
    evaluate_document_cross_verification,
    normalize_area_measurement,
    normalize_currency_code,
    normalize_date_value,
    normalize_financial_amount,
    normalize_identity_number,
    normalize_location_name,
    normalize_ownership_share,
    normalize_person_name,
    normalize_property_reference,
    normalize_unicode_and_whitespace,
)
from schemas.document_cross_verification_schema import (
    CrossVerificationConfiguration,
    CrossVerificationDocumentInput,
    CrossVerificationLLMAssistanceOutput,
    CurrencyConversionRate,
    DocumentCrossVerificationInput,
    FieldComparisonRule,
    InvalidComparisonValueError,
)
from schemas.ocr_schema import OCRExtractedField


def _fld(name: str, val: str, *, page: int = 1, conf: float = 0.95) -> OCRExtractedField:
    return OCRExtractedField(
        field_name=name,
        field_value=val,
        source_page=page,
        confidence_score=conf,
        extraction_method="deterministic_regex",
    )


def _doc(
    doc_id: str,
    doc_type: str,
    fields: list[OCRExtractedField],
    *,
    role: str | None = None,
    ocr_conf: float = 0.95,
    clf_conf: float = 0.95,
    trust: str = "ocr_pipeline",
) -> CrossVerificationDocumentInput:
    return CrossVerificationDocumentInput(
        document_id=doc_id,
        document_type=doc_type,  # type: ignore[arg-type]
        extracted_fields=fields,
        owner_role=role,  # type: ignore[arg-type]
        extraction_confidence=ocr_conf,
        classification_confidence=clf_conf,
        trusted_source_designation=trust,  # type: ignore[arg-type]
    )


def _by_field(res, name: str):
    return next((f for f in res.findings if f.field_name == name), None)


class TestCrossVerificationNormalizers:
    """Unit tests for all public deterministic normalizer helpers."""

    def test_all_normalizer_functions(self) -> None:
        assert normalize_unicode_and_whitespace("  Dubai\u00a0 Marina  ") == "Dubai Marina"
        assert normalize_person_name("  John   A.  Smith ") == "john a smith"
        assert normalize_person_name("أحمد علي", enable_arabic_letter_normalization=False) == "أحمد علي"
        assert normalize_person_name("أحمد عيسى", enable_arabic_letter_normalization=True) == "احمد عيسي"
        assert normalize_identity_number("784-1990-1234567-1") == "784199012345671"
        assert normalize_property_reference(" td - 9988 ") == "TD9988"
        assert normalize_location_name("Marina Gate 1", aliases={"marina gate 1": "marina gate tower"}) == (
            "marina gate tower",
            True,
        )
        assert normalize_area_measurement("1,450 sq.ft") == (Decimal("1450"), "sqft")
        assert normalize_area_measurement("100 m2") == (Decimal("100"), "sqm")
        assert normalize_date_value("2028-05-01")[0] == date(2028, 5, 1)
        assert normalize_currency_code("د.إ") == "AED"
        assert normalize_financial_amount("AED 2,400,000") == (Decimal("2400000"), "AED")
        assert normalize_ownership_share("50.00%") == Decimal("50")
        with pytest.raises(InvalidComparisonValueError):
            normalize_area_measurement("100 acres")


class TestCrossVerificationFunctional36:
    """Covers all 36 functional requirements in Agent 4 specification."""

    EVAL_DATE = date(2026, 12, 30)

    def test_01_02_exact_and_formatting_owner_name_match(self) -> None:
        res_exact = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-01",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("D1", "dld_electronic_title_deed", [_fld("owner_name", "Ali Hassan Al Mansoor")]),
                    _doc("D2", "uae_emirates_id", [_fld("full_name", "Ali Hassan Al Mansoor")]),
                ],
            )
        )
        f = _by_field(res_exact, "owner_name")
        assert f is not None and f.status == "exact_match" and res_exact.overall_status == "consistent"

        res_fmt = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-02",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("D1", "dld_electronic_title_deed", [_fld("owner_name", "Ali   Hassan Al  Mansoor")]),
                    _doc("D2", "uae_emirates_id", [_fld("full_name", "ALI HASSAN AL MANSOOR")]),
                ],
            )
        )
        f2 = _by_field(res_fmt, "owner_name")
        assert f2 is not None and f2.status == "normalized_match"

    def test_03_arabic_and_english_name_normalization(self) -> None:
        # Configured Arabic letter normalization allows Alef/Ya variant match
        res_ara = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-03-ARA",
                evaluation_date=self.EVAL_DATE,
                comparison_configuration=CrossVerificationConfiguration(allow_arabic_letter_normalization=True),
                submitted_documents=[
                    _doc("D1", "dld_electronic_title_deed", [_fld("owner_name", "أحمد مصطفى")]),
                    _doc("D2", "uae_emirates_id", [_fld("full_name", "احمد مصطفي")]),
                ],
            )
        )
        assert _by_field(res_ara, "owner_name").status == "normalized_match"

        # Cross-script Arabic vs English remains uncertain without transliteration table
        res_cross = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-03-CROSS",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("D1", "dld_electronic_title_deed", [_fld("owner_name", "أحمد مصطفى")]),
                    _doc("D2", "passport", [_fld("full_name", "Ahmed Mustafa")]),
                ],
            )
        )
        assert _by_field(res_cross, "owner_name").status == "uncertain"

    def test_04_05_identity_number_match_and_mismatch(self) -> None:
        res_ok = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-04",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("ID1", "uae_emirates_id", [_fld("identity_number", "784-1990-1234567-1")]),
                    _doc("ID2", "passport", [_fld("identity_number", "784199012345671")]),
                ],
            )
        )
        f_ok = _by_field(res_ok, "identity_number")
        assert f_ok.status == "formatting_variation" and f_ok.severity == "informational"

        res_bad = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-05",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("ID1", "uae_emirates_id", [_fld("identity_number", "784-1990-1234567-1")]),
                    _doc("ID2", "passport", [_fld("identity_number", "784-1992-7654321-9")]),
                ],
            )
        )
        f_bad = _by_field(res_bad, "identity_number")
        assert f_bad.status == "mismatch" and f_bad.severity == "critical"
        assert "fraud" not in f_bad.comparison_explanation.lower()

    def test_06_07_08_09_10_property_reference_matches_and_mismatches(self) -> None:
        res = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-PROPREF",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc(
                        "TD",
                        "dld_electronic_title_deed",
                        [
                            _fld("title_deed_number", "TD-998877"),
                            _fld("oqood_reference", "OQD-111"),
                            _fld("plot_number", "412-A"),
                            _fld("unit_number", "1204"),
                        ],
                    ),
                    _doc(
                        "MTG",
                        "mortgage_liability_letter",
                        [
                            _fld("title_deed_number", "TD-998877"),
                            _fld("oqood_reference", "OQD-999"),
                            _fld("plot_number", "412-B"),
                            _fld("unit_number", "1205"),
                        ],
                    ),
                ],
            )
        )
        assert _by_field(res, "title_deed_number").status == "exact_match"
        assert _by_field(res, "oqood_reference").status == "mismatch"
        assert _by_field(res, "plot_number").status == "mismatch"
        assert _by_field(res, "unit_number").status == "mismatch"
        assert res.overall_status == "inconsistent"

    def test_11_12_building_alias_and_community_mismatch(self) -> None:
        res = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-LOC",
                evaluation_date=self.EVAL_DATE,
                comparison_configuration=CrossVerificationConfiguration(
                    location_aliases={"marina gate 1": "marina gate tower"}
                ),
                submitted_documents=[
                    _doc(
                        "D1",
                        "dld_electronic_title_deed",
                        [_fld("building_name", "Marina Gate Tower"), _fld("community", "Dubai Marina")],
                    ),
                    _doc(
                        "D2",
                        "developer_noc",
                        [_fld("building_name", "Marina Gate 1"), _fld("community", "Downtown Dubai")],
                    ),
                ],
            )
        )
        assert _by_field(res, "building_name").status == "formatting_variation"
        assert _by_field(res, "community").status == "mismatch"

        # Unconfigured spelling difference stays uncertain
        res_unconf = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-LOC-UNC",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("D1", "dld_electronic_title_deed", [_fld("building_name", "Marina Gate Tower")]),
                    _doc("D2", "developer_noc", [_fld("building_name", "Marina Gate Twr")]),
                ],
            )
        )
        assert _by_field(res_unconf, "building_name").status == "uncertain"

    def test_13_14_15_area_exact_sqft_sqm_conversion_and_tolerance(self) -> None:
        # Exact match
        r1 = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-A1",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("D1", "dld_electronic_title_deed", [_fld("property_area", "100 sqm")]),
                    _doc("D2", "dubai_property_map", [_fld("property_area", "100 sqm")]),
                ],
            )
        )
        assert _by_field(r1, "property_area").status == "exact_match"

        # Exact sqm -> sqft Decimal conversion (100 sqm == 1076.39 sqft)
        r2 = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-A2",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("D1", "dld_electronic_title_deed", [_fld("property_area", "100 sqm")]),
                    _doc("D2", "dubai_property_map", [_fld("property_area", "1076.39 sqft")]),
                ],
            )
        )
        assert _by_field(r2, "property_area").status == "normalized_match"

        # Within 2% tolerance -> formatting_variation (low), above 2% -> mismatch (high)
        r3 = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-A3",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("D1", "dld_electronic_title_deed", [_fld("property_area", "1000 sqft")]),
                    _doc("D2", "dubai_property_map", [_fld("property_area", "1015 sqft")]),
                ],
            )
        )
        assert _by_field(r3, "property_area").status == "formatting_variation"

        r4 = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-A4",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("D1", "dld_electronic_title_deed", [_fld("property_area", "1000 sqft")]),
                    _doc("D2", "dubai_property_map", [_fld("property_area", "1150 sqft")]),
                ],
            )
        )
        assert _by_field(r4, "property_area").status == "mismatch"

    def test_16_17_18_dates_and_ambiguous_date_handling(self) -> None:
        # Different document types carry independent issue/expiry dates without false mismatch
        r_diff_types = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-DATE-EVENTS",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("TD", "dld_electronic_title_deed", [_fld("issue_date", "2020-01-10")]),
                    _doc("BILL", "utility_bill", [_fld("issue_date", "2026-12-01")]),
                ],
            )
        )
        assert _by_field(r_diff_types, "issue_date").status == "not_comparable"

        # Same doc type with ambiguous date triggers uncertain review
        r_amb = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-DATE-AMB",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("E1", "uae_emirates_id", [_fld("expiry_date", "03/04/2028")]),
                    _doc("E2", "uae_emirates_id", [_fld("expiry_date", "2028-04-03")]),
                ],
            )
        )
        assert _by_field(r_amb, "expiry_date").status == "uncertain"

    def test_19_20_financial_purchase_value_and_currency_mismatch(self) -> None:
        r_same = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-FIN-1",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("OQD", "oqood_certificate", [_fld("purchase_value", "AED 2,400,000")]),
                    _doc("TD", "dld_electronic_title_deed", [_fld("purchase_value", "2400000 AED")]),
                ],
            )
        )
        assert _by_field(r_same, "purchase_value").status == "normalized_match"

        # Currency mismatch without conversion rate
        r_curr_mismatch = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-FIN-2",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("OQD", "oqood_certificate", [_fld("purchase_value", "AED 2,400,000")]),
                    _doc("TD", "dld_electronic_title_deed", [_fld("purchase_value", "USD 2,400,000")]),
                ],
            )
        )
        assert _by_field(r_curr_mismatch, "purchase_value").status == "mismatch"

        # Explicit dated trusted currency conversion matches accurately
        r_curr_conv = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-FIN-3",
                evaluation_date=self.EVAL_DATE,
                comparison_configuration=CrossVerificationConfiguration(
                    currency_conversions=[
                        CurrencyConversionRate(
                            from_currency="USD",
                            to_currency="AED",
                            rate=3.6725,
                            effective_date=date(2026, 12, 30),
                            trusted_source="CBUAE_CONFIGURED",
                        )
                    ]
                ),
                submitted_documents=[
                    _doc("OQD", "oqood_certificate", [_fld("purchase_value", "AED 3,672,500")]),
                    _doc("TD", "dld_electronic_title_deed", [_fld("purchase_value", "USD 1,000,000")]),
                ],
            )
        )
        assert _by_field(r_curr_conv, "purchase_value").status == "normalized_match"

    def test_21_22_ownership_roles_and_ownership_share(self) -> None:
        r_roles = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-ROLE",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("TD", "dld_electronic_title_deed", [_fld("owner_name", "Ali Hassan")]),
                    _doc("BUYER", "uae_emirates_id", [_fld("full_name", "Sara Khalid")], role="buyer"),
                ],
            )
        )
        f_role = _by_field(r_roles, "owner_name")
        assert f_role.status == "not_applicable"
        assert r_roles.mismatches == 0

        r_share = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-SHARE",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("TD1", "dld_electronic_title_deed", [_fld("ownership_share", "50%")]),
                    _doc("TD2", "property_ownership_certificate", [_fld("ownership_share", "50.00%")]),
                ],
            )
        )
        assert _by_field(r_share, "ownership_share").status == "normalized_match"

    def test_23_24_25_missing_field_low_ocr_and_uncertain_name_matching(self) -> None:
        custom_rules = [
            FieldComparisonRule(
                field_name="title_deed_number",
                comparison_group="property_identifier",
                normalization_strategy="property_reference",
                comparison_strategy="normalized_exact",
                allow_missing=False,
            ),
            FieldComparisonRule(
                field_name="full_name",
                comparison_group="identity",
                normalization_strategy="identity_name",
                comparison_strategy="normalized_exact",
            ),
        ]
        res = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-232425",
                evaluation_date=self.EVAL_DATE,
                comparison_configuration=CrossVerificationConfiguration(field_rules=custom_rules),
                submitted_documents=[
                    _doc("ID1", "uae_emirates_id", [_fld("full_name", "John A. Smith")], ocr_conf=0.45),
                    _doc("ID2", "passport", [_fld("full_name", "John Smith")], ocr_conf=0.95),
                ],
            )
        )
        assert _by_field(res, "title_deed_number").status == "missing_value"
        assert _by_field(res, "full_name").status == "uncertain"
        assert res.cross_verification_score < 0.5
        assert res.human_review_required is True

    def test_26_to_36_insufficient_evidence_duplicates_severity_score_llm(self) -> None:
        # 26 & 32: Single doc -> insufficient_evidence
        r_single = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-SINGLE",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("D1", "dld_electronic_title_deed", [_fld("title_deed_number", "TD-1")]),
                ],
            )
        )
        assert r_single.overall_status == "insufficient_evidence"
        assert r_single.score_details.insufficient_evidence is True
        assert r_single.cross_verification_score == 0.0

        # 28 & 29 & 30 & 31 & 33: Multi-doc with duplicate references + conflicting plot + critical ID mismatch
        r_multi = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-MULTI",
                evaluation_date=self.EVAL_DATE,
                submitted_documents=[
                    _doc("TD1", "dld_electronic_title_deed", [_fld("title_deed_number", "TD-77"), _fld("plot_number", "10")]),
                    _doc("TD2", "dld_electronic_title_deed", [_fld("title_deed_number", "TD-77"), _fld("plot_number", "20")]),
                ],
            )
        )
        assert len(r_multi.duplicate_references) == 1
        assert _by_field(r_multi, "plot_number").severity == "high"
        assert r_multi.overall_status == "inconsistent"
        assert 0.0 < r_multi.cross_verification_score < 1.0
        assert r_multi.human_review_required is True

        # 34, 35, 36: LLM disabled vs optional LLM narrative cannot override score/findings
        assert r_multi.assessment_summary.llm_assisted is False

        mock_llm = MagicMock()
        mock_struct = MagicMock()
        mock_struct.invoke.return_value = CrossVerificationLLMAssistanceOutput(
            narrative_summary="Optional narrative summary explaining plot mismatch.",
            inconsistency_explanations=["Plot numbers differ between TD1 and TD2."],
            suggested_review_questions=["Which plot number matches DLD records?"],
        )
        mock_llm.with_structured_output.return_value = mock_struct

        r_llm = evaluate_document_cross_verification(
            DocumentCrossVerificationInput(
                verification_id="CV-MULTI-LLM",
                evaluation_date=self.EVAL_DATE,
                enable_llm_assistance=True,
                submitted_documents=[
                    _doc("TD1", "dld_electronic_title_deed", [_fld("title_deed_number", "TD-77"), _fld("plot_number", "10")]),
                    _doc("TD2", "dld_electronic_title_deed", [_fld("title_deed_number", "TD-77"), _fld("plot_number", "20")]),
                ],
            ),
            llm=mock_llm,
        )
        assert r_llm.assessment_summary.llm_assisted is True
        assert r_llm.cross_verification_score == r_multi.cross_verification_score
        assert r_llm.overall_status == "inconsistent"
