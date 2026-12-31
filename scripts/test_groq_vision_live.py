"""Live multimodal Groq Vision API integration check for PROPVERSE AI.

Runs an opt-in, real HTTPS multimodal inference request using the project's
existing `GroqVisionProvider` and `VisualInspectionService` against actual
before/after repair images placed at:
  - tests/sample_images/before_repair.jpg
  - tests/sample_images/after_repair.jpg

Usage:
  .\\.venv\\Scripts\\python.exe scripts\\test_groq_vision_live.py
"""

from __future__ import annotations

import os
from pathlib import Path
import sys
from typing import Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

# Initialize workflows package before services to avoid circular import order.
import workflows  # noqa: E402, F401
from dotenv import load_dotenv  # noqa: E402

from agents.llm_config import DEFAULT_ENV_PATH, _PLACEHOLDER_API_KEYS  # noqa: E402
from services.image_storage import (  # noqa: E402
    AllowedImageFormat,
    ImageValidationError,
    detect_and_validate_image_format,
)
from services.visual_inspection_service import (  # noqa: E402
    DEFAULT_GROQ_VISION_MODEL,
    GroqVisionProvider,
    VisionImageInput,
    VisualInspectionConfigurationError,
    VisualInspectionError,
    VisualInspectionResult,
    VisualInspectionService,
    create_groq_vision_llm,
)

BEFORE_IMAGE_PATH = PROJECT_ROOT / "tests" / "sample_images" / "before_repair.jpg"
AFTER_IMAGE_PATH = PROJECT_ROOT / "tests" / "sample_images" / "after_repair.jpg"

_FORMAT_TO_MIME: dict[AllowedImageFormat, str] = {
    "jpeg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
}


def _scrub_secret(text: str, secret: str) -> str:
    """Remove any accidental occurrence of the secret key from diagnostic output."""
    if secret and secret in text:
        return text.replace(secret, "[REDACTED]")
    return text


def _classify_error(exc: Exception) -> str:
    """Classify an API/client exception into a safe, actionable category."""
    parts = [type(exc).__name__, str(exc)]
    cause = exc.__cause__ or exc.__context__
    if cause is not None:
        parts.extend([type(cause).__name__, str(cause)])
    combined = " ".join(parts).lower()

    if any(tok in combined for tok in ("401", "authentication", "invalid api key", "unauthorized")):
        return "authentication_error"
    if any(tok in combined for tok in ("429", "rate limit", "rate_limit")):
        return "rate_limit_error"
    if any(tok in combined for tok in ("timeout", "timed out")):
        return "timeout_error"
    if any(tok in combined for tok in ("connection", "apiconnectionerror", "name resolution", "dns")):
        return "connection_error"
    if any(tok in combined for tok in ("model_not_found", "does not exist", "not found", "unsupported", "image")):
        return "model_or_multimodal_compatibility_error"
    if any(tok in combined for tok in ("400", "badrequest", "invalid_request")):
        return "bad_request_error"
    if any(tok in combined for tok in ("500", "502", "503", "504", "internal server")):
        return "groq_service_error"
    return "api_or_validation_error"


def _load_sample_image(
    path: Path,
    *,
    image_id: str,
    role: str,
) -> tuple[Optional[VisionImageInput], Optional[str]]:
    """Read and validate actual image bytes from disk into VisionImageInput."""
    if not path.is_file():
        return None, f"Missing file: {path}"

    raw_bytes = path.read_bytes()
    if not raw_bytes:
        return None, f"Empty image file: {path}"

    try:
        image_format = detect_and_validate_image_format(raw_bytes)
    except ImageValidationError as exc:
        return None, f"Invalid image data in {path}: {exc}"

    return (
        VisionImageInput(
            image_id=image_id,
            role="before" if role == "before" else "after",
            image_format=image_format,
            content_type=_FORMAT_TO_MIME[image_format],
            data_bytes=raw_bytes,
        ),
        None,
    )


def main() -> int:
    print("=== PROPVERSE AI — Live Groq Vision API Test ===")
    print("Mode: REAL Groq HTTPS multimodal inference (no mocked LLM responses)")

    # Step 1: Configuration Check
    load_dotenv(dotenv_path=DEFAULT_ENV_PATH, override=False)
    raw_api_key = os.getenv("GROQ_API_KEY", "").strip()
    api_configured = bool(raw_api_key) and raw_api_key.lower() not in _PLACEHOLDER_API_KEYS
    print(f"API configuration: {'PASS' if api_configured else 'FAIL'}")

    configured_env_model = os.getenv("GROQ_VISION_MODEL", "").strip()
    resolved_model_hint = configured_env_model or DEFAULT_GROQ_VISION_MODEL
    model_source = "GROQ_VISION_MODEL" if configured_env_model else "default"

    model_configured = False
    model_detail = ""
    if api_configured:
        try:
            _, checked_model = create_groq_vision_llm()
            model_configured = True
            model_detail = f"({checked_model}, source={model_source})"
        except VisualInspectionConfigurationError as exc:
            model_detail = f"({_scrub_secret(str(exc), raw_api_key)})"
    else:
        model_detail = f"(pending valid GROQ_API_KEY; configured target={resolved_model_hint}, source={model_source})"

    print(f"Model configuration: {'PASS' if model_configured else 'FAIL'} {model_detail}".rstrip())

    # Step 2: Sample Images Check & Load
    before_input, before_err = _load_sample_image(
        BEFORE_IMAGE_PATH,
        image_id="live-before-001",
        role="before",
    )
    after_input, after_err = _load_sample_image(
        AFTER_IMAGE_PATH,
        image_id="live-after-001",
        role="after",
    )

    print(
        f"Before image loaded: {'PASS' if before_input is not None else 'FAIL'}"
        + (f" ({BEFORE_IMAGE_PATH})" if before_input is not None else f" ({before_err})")
    )
    print(
        f"After image loaded: {'PASS' if after_input is not None else 'FAIL'}"
        + (f" ({AFTER_IMAGE_PATH})" if after_input is not None else f" ({after_err})")
    )

    if not api_configured or not model_configured or before_input is None or after_input is None:
        print("Real Groq API request: FAIL (preconditions not met; no HTTPS inference request sent)")
        print("Structured response validation: FAIL (not run)")
        if before_input is None or after_input is None:
            print(
                "\nAction required: Place two non-sensitive sample repair photos at:\n"
                f"  - {BEFORE_IMAGE_PATH}\n"
                f"  - {AFTER_IMAGE_PATH}\n"
                "Then re-run: .\\.venv\\Scripts\\python.exe scripts\\test_groq_vision_live.py"
            )
        return 1

    # Step 3: Initialize existing provider and service, then run real Groq Vision inference
    provider = GroqVisionProvider()
    service = VisualInspectionService(provider=provider)

    try:
        result = service.inspect_images(
            [before_input, after_input],
            job_id="JOB-LIVE-VISION-001",
            issue_type="plumbing",
            complaint_description="Water dripping under bathroom sink trap.",
            repair_description="Replaced leaking P-trap washer and tightened slip-joint coupling.",
        )
        print("Real Groq API request: PASS")
    except VisualInspectionError as exc:
        safe_msg = _scrub_secret(str(exc), raw_api_key)
        category = _classify_error(exc)
        print("Real Groq API request: FAIL")
        print("Structured response validation: FAIL")
        print(f"Failure category: {category}")
        print(f"Error detail: {safe_msg}")
        return 1
    except Exception as exc:  # pragma: no cover - defensive live error guard
        safe_msg = _scrub_secret(str(exc), raw_api_key)
        category = _classify_error(exc)
        print("Real Groq API request: FAIL")
        print("Structured response validation: FAIL")
        print(f"Failure category: {category}")
        print(f"Error detail: {safe_msg}")
        return 1

    # Step 4: Validate & Print Structured Result
    try:
        validated = VisualInspectionResult.model_validate(result)
        print("Structured response validation: PASS")
    except Exception as exc:
        print("Structured response validation: FAIL")
        print(f"Validation error: {_scrub_secret(str(exc), raw_api_key)}")
        return 1

    print("\n--- Structured VisualInspectionResult ---")
    print(f"Model used: {validated.model_used}")
    print(f"Job ID: {validated.job_id}")
    print(f"Issue type: {validated.issue_type}")
    print(f"Inspected image IDs: {validated.inspected_image_ids}")
    print(f"Visual observations: {validated.visual_observations}")
    print(f"Before image quality: {validated.before_image_quality}")
    print(f"After image quality: {validated.after_image_quality}")
    print(f"Visible damage: {validated.visible_damage}")
    print(f"Apparent repair improvement: {validated.apparent_repair_improvement}")
    print(f"Evidence sufficiency: {validated.evidence_sufficiency}")
    print(f"Confidence score: {validated.confidence_score}")
    print(f"Limitations: {validated.limitations}")
    print(f"Recommended action: {validated.recommended_action}")
    print(f"Safety cleared by image: {validated.safety_cleared_by_image}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
