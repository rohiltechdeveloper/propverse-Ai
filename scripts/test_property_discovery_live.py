"""Standalone live Groq verification for Agent 1 (Property Discovery & Recommendation).

Never prints `GROQ_API_KEY` or raw secrets. Run inside Propverse AI:
  .\\.venv\\Scripts\\python.exe scripts\\test_property_discovery_live.py
"""

from __future__ import annotations

import json
from pathlib import Path
import sys

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from agents import extract_property_search_requirements  # noqa: E402


def main() -> int:
    scenarios = [
        ("BUY_APARTMENT", "buy", "I need a 2-bedroom apartment in Dubai Marina under 1 million AED with gym and parking."),
        ("RENT_OFFICE", "rent", "Looking for a fitted office in Business Bay around 150k AED per year."),
        ("BUY_EMPTY_LAND", "buy", "Find commercial empty land corner plot in Dubai South."),
        ("TAB_CONFLICT", "buy", "I want to rent a villa in Dubai Hills."),
    ]
    all_ok = True
    for label, tab, query in scenarios:
        res = extract_property_search_requirements(query, active_tab=tab)
        summary = {
            "label": label,
            "success": res.success,
            "active_tab": res.active_tab,
            "normalized_listing_type": res.normalized_listing_type,
            "error_code": res.error_code,
            "has_conflict": res.intent_conflict.has_conflict,
            "confidence_score": res.confidence_score,
            "category": res.requirements.property_category if res.requirements else None,
            "location": res.requirements.location if res.requirements else None,
            "max_budget": res.requirements.max_budget if res.requirements else None,
            "currency": res.requirements.currency if res.requirements else None,
        }
        print(json.dumps(summary))
        if res.error_code and res.error_code.endswith("_FALLBACK"):
            all_ok = False
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
