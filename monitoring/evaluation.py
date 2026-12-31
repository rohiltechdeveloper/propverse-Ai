"""Empirical evaluation utilities for labelled verification datasets (zero invented metrics)."""

from __future__ import annotations

from typing import Optional, Sequence

from pydantic import BaseModel, ConfigDict, Field


class LabelledVerificationCase(BaseModel):
    """Single ground-truth labelled outcome vs predicted positive/negative alert."""

    model_config = ConfigDict(str_strip_whitespace=True, extra="forbid")

    case_id: str = Field(..., min_length=1, max_length=128)
    expected_positive: bool
    predicted_positive: bool


class DatasetEvaluationReport(BaseModel):
    """Exact empirical precision, recall, F1, FP, and FN metrics computed from labelled cases."""

    model_config = ConfigDict(str_strip_whitespace=True)

    total_cases: int = Field(..., ge=0)
    true_positives: int = Field(..., ge=0)
    true_negatives: int = Field(..., ge=0)
    false_positives: int = Field(..., ge=0)
    false_negatives: int = Field(..., ge=0)
    precision: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    recall: Optional[float] = Field(default=None, ge=0.0, le=1.0)
    f1_score: Optional[float] = Field(default=None, ge=0.0, le=1.0)


def evaluate_labelled_dataset(
    cases: Sequence[LabelledVerificationCase],
) -> DatasetEvaluationReport:
    """Compute precision, recall, FP, and FN directly from labelled cases (no fabricated values)."""
    if not cases:
        return DatasetEvaluationReport(
            total_cases=0,
            true_positives=0,
            true_negatives=0,
            false_positives=0,
            false_negatives=0,
            precision=None,
            recall=None,
            f1_score=None,
        )

    tp = sum(1 for c in cases if c.expected_positive and c.predicted_positive)
    tn = sum(1 for c in cases if (not c.expected_positive) and (not c.predicted_positive))
    fp = sum(1 for c in cases if (not c.expected_positive) and c.predicted_positive)
    fn = sum(1 for c in cases if c.expected_positive and (not c.predicted_positive))

    precision = round(tp / (tp + fp), 4) if (tp + fp) > 0 else None
    recall = round(tp / (tp + fn), 4) if (tp + fn) > 0 else None
    f1 = (
        round((2.0 * precision * recall) / (precision + recall), 4)
        if (precision is not None and recall is not None and (precision + recall) > 0)
        else (0.0 if (precision is not None and recall is not None) else None)
    )
    return DatasetEvaluationReport(
        total_cases=len(cases),
        true_positives=tp,
        true_negatives=tn,
        false_positives=fp,
        false_negatives=fn,
        precision=precision,
        recall=recall,
        f1_score=f1,
    )
