# PROPVERSE AI — Monitoring & Evaluation (`monitoring/`)

- `WorkflowExecutionTracker`: records per-job and per-node durations, retry counts, OCR/classification confidences, risk scores, decision actions, review frequencies, and tool failures without logging raw PII.
- `compute_metrics_snapshot`: aggregates observed operational metrics cleanly.
- `evaluate_labelled_dataset`: calculates empirical precision, recall, F1, false positives, and false negatives strictly from labelled test datasets (`None` when denominators are zero — never fabricated).
