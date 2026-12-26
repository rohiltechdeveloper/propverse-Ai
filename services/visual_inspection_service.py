"""AI Visual Inspection Service for repair before/after images (decoupled from storage).

Vision Provider Architecture:
- `VisionProvider` operates strictly on in-memory `VisionImageInput` payloads (bytes + role + MIME),
  completely independent of `LocalTemporaryImageStorage` or any future S3 object storage.
- Text-only Groq models (e.g., `openai/gpt-oss-20b`) do NOT accept image inputs and are rejected.
- Default vision model `qwen/qwen3.8-27b` is multimodal on Groq (`GROQ_VISION_MODEL` override).
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import os
from typing import TYPE_CHECKING, Any, Literal, Optional, Protocol, Sequence

from dotenv import load_dotenv
from langchain_core.messages import BaseMessage, HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel, ConfigDict, Field

from agents.llm_config import DEFAULT_ENV_PATH, GROQ_BASE_URL, _PLACEHOLDER_API_KEYS
from schemas.complaint_schema import IssueType

if TYPE_CHECKING:
    from services.image_storage import ImageUploadMetadata, RepairImageService
    from workflows.repair_job_workflow import RepairJob

ImageRole = Literal["before", "after"]
AllowedImageFormat = Literal["jpeg", "png", "webp"]

DEFAULT_GROQ_VISION_MODEL = "qwen/qwen3.8-27b"
MAX_GROQ_VISION_IMAGES = 3

_TEXT_ONLY_GROQ_MODELS: frozenset[str] = frozenset(
    {
        "openai/gpt-oss-20b",
        "openai/gpt-oss-120b",
        "openai/gpt-oss-safeguard-20b",
        "allam-2-7b",
    }
)

ImageQuality = Literal["good", "acceptable", "poor", "unusable", "not_provided"]
RepairImprovement = Literal[
    "significant",
    "moderate",
    "partial",
    "none",
    "worsened",
    "indeterminate",
]
EvidenceSufficiency = Literal["sufficient", "partial", "insufficient", "unclear"]

VISUAL_INSPECTION_SYSTEM_PROMPT = """You are a senior residential property maintenance visual inspection specialist for PROPVERSE AI.
Your job is to inspect technician-uploaded before-repair and/or after-repair photos and return a structured VisualInspectionResult.

Strict Safety, Grounding, and Honesty Rules:
1. Report ONLY observations that are directly visible in the supplied images. Never hallucinate hidden pipes, internal wiring, unseen moisture, or unshown test results.
2. NEVER claim that a photo proves a repair is safe, code-compliant, or fully functional (`safety_cleared_by_image` must remain `false`). Visual photos cannot verify electrical safety, internal pressure, gas tightness, or structural integrity.
3. Explicitly evaluate `before_image_quality` and `after_image_quality` (`good`, `acceptable`, `poor`, `unusable`, or `not_provided` if that role was not supplied).
4. If images are blurry, dark, obstructed, cropped, or missing comparison angles, set `evidence_sufficiency` to `"insufficient"` or `"unclear"` and list those limitations clearly in `limitations`.
5. Assess `apparent_repair_improvement` conservatively (`significant`, `moderate`, `partial`, `none`, `worsened`, or `indeterminate`).
6. Keep `confidence_score` between 0.0 and 1.0 reflecting only how clear and conclusive the visible evidence is.
7. Recommend concise follow-up actions in `recommended_action` grounded strictly in visible observations.
8. Return only structured output matching VisualInspectionResult."""


class VisualInspectionError(Exception):
    """Base error raised by the AI Visual Inspection Service."""


class VisualInspectionConfigurationError(VisualInspectionError):
    """Raised when Groq vision model configuration is missing or text-only."""


class VisualInspectionValidationError(VisualInspectionError, ValueError):
    """Raised when visual inspection input or structured output is invalid."""


@dataclass(frozen=True)
class VisionImageInput:
    """Storage-agnostic image payload passed directly to a VisionProvider."""

    image_id: str
    role: ImageRole
    image_format: AllowedImageFormat
    content_type: str
    data_bytes: bytes


class VisualInspectionResult(BaseModel):
    """Structured AI assessment of uploaded before/after repair photographs."""

    model_config = ConfigDict(str_strip_whitespace=True)

    job_id: str = Field(..., min_length=1)
    issue_type: IssueType
    visual_observations: list[str] = Field(..., min_length=1)
    before_image_quality: ImageQuality
    after_image_quality: ImageQuality
    visible_damage: list[str] = Field(default_factory=list)
    apparent_repair_improvement: RepairImprovement
    evidence_sufficiency: EvidenceSufficiency
    confidence_score: float = Field(..., ge=0.0, le=1.0)
    limitations: list[str] = Field(default_factory=list)
    recommended_action: str = Field(..., min_length=1)
    safety_cleared_by_image: Literal[False] = False
    inspected_image_ids: list[str] = Field(default_factory=list)
    model_used: Optional[str] = None


class VisionProvider(Protocol):
    """Abstract multimodal vision provider interface (Groq vision or test mock)."""

    def inspect(
        self,
        images: Sequence[VisionImageInput],
        *,
        job_id: str,
        issue_type: IssueType,
        complaint_description: Optional[str] = None,
        repair_description: Optional[str] = None,
    ) -> VisualInspectionResult:
        """Analyze before/after repair images and return structured VisualInspectionResult."""


def create_groq_vision_llm(
    *,
    vision_model: Optional[str] = None,
    dotenv_loader: Any = load_dotenv,
    chat_openai_cls: Any = ChatOpenAI,
) -> tuple[Any, str]:
    """Create a Groq ChatOpenAI client configured explicitly with a vision-capable model."""
    dotenv_loader(dotenv_path=DEFAULT_ENV_PATH, override=False)

    api_key = os.getenv("GROQ_API_KEY", "").strip()
    if not api_key or api_key.lower() in _PLACEHOLDER_API_KEYS:
        raise VisualInspectionConfigurationError(
            "Missing or invalid required Groq configuration: GROQ_API_KEY."
        )

    resolved_model = (
        vision_model.strip()
        if isinstance(vision_model, str) and vision_model.strip()
        else os.getenv("GROQ_VISION_MODEL", DEFAULT_GROQ_VISION_MODEL).strip()
    )
    if not resolved_model:
        resolved_model = DEFAULT_GROQ_VISION_MODEL

    if resolved_model.lower() in _TEXT_ONLY_GROQ_MODELS:
        raise VisualInspectionConfigurationError(
            f"Configured model '{resolved_model}' is text-only and does not support image inputs. "
            f"Use a multimodal vision model such as '{DEFAULT_GROQ_VISION_MODEL}'."
        )

    client = chat_openai_cls(
        model=resolved_model,
        api_key=api_key,
        base_url=GROQ_BASE_URL,
        temperature=0,
    )
    return client, resolved_model


def _select_representative_images(
    images: Sequence[VisionImageInput],
    *,
    max_images: int = MAX_GROQ_VISION_IMAGES,
) -> tuple[list[VisionImageInput], Optional[str]]:
    """Select up to max_images prioritizing at least one before and one after image."""
    if len(images) <= max_images:
        return list(images), None

    befores = [img for img in images if img.role == "before"]
    afters = [img for img in images if img.role == "after"]
    selected: list[VisionImageInput] = []
    if befores:
        selected.append(befores[0])
    if afters and len(selected) < max_images:
        selected.append(afters[0])

    selected_ids = {img.image_id for img in selected}
    for img in images:
        if len(selected) >= max_images:
            break
        if img.image_id not in selected_ids:
            selected.append(img)
            selected_ids.add(img.image_id)

    omitted = len(images) - len(selected)
    note = (
        f"Vision request capped at {max_images} images ({omitted} additional uploaded image(s) "
        "excluded from model payload)."
    )
    return selected, note


def build_vision_inspection_messages(
    images: Sequence[VisionImageInput],
    *,
    job_id: str,
    issue_type: IssueType,
    complaint_description: Optional[str] = None,
    repair_description: Optional[str] = None,
) -> list[BaseMessage]:
    """Build multimodal SystemMessage + HumanMessage with base64 data URIs for Groq vision."""
    header_lines = [
        f"job_id: {job_id}",
        f"issue_type: {issue_type}",
        f"before_images_count: {sum(1 for img in images if img.role == 'before')}",
        f"after_images_count: {sum(1 for img in images if img.role == 'after')}",
    ]
    if complaint_description and complaint_description.strip():
        header_lines.append(f"reported_complaint: {complaint_description.strip()}")
    if repair_description and repair_description.strip():
        header_lines.append(f"technician_repair_report: {repair_description.strip()}")

    content_blocks: list[dict[str, Any]] = [
        {"type": "text", "text": "\n".join(header_lines)}
    ]
    for idx, img in enumerate(images, start=1):
        b64 = base64.b64encode(img.data_bytes).decode("ascii")
        content_blocks.append(
            {
                "type": "text",
                "text": (
                    f"Image {idx}: image_id={img.image_id}, role={img.role}, "
                    f"format={img.image_format}"
                ),
            }
        )
        content_blocks.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:{img.content_type};base64,{b64}"},
            }
        )

    return [
        SystemMessage(content=VISUAL_INSPECTION_SYSTEM_PROMPT),
        HumanMessage(content=content_blocks),
    ]


class GroqVisionProvider:
    """Real Groq multimodal vision provider (injectable LLM/model for testing)."""

    def __init__(
        self,
        *,
        llm: Optional[Any] = None,
        vision_model: Optional[str] = None,
        max_images: int = MAX_GROQ_VISION_IMAGES,
    ) -> None:
        self._llm = llm
        self._vision_model = vision_model
        self._max_images = max_images

    def inspect(
        self,
        images: Sequence[VisionImageInput],
        *,
        job_id: str,
        issue_type: IssueType,
        complaint_description: Optional[str] = None,
        repair_description: Optional[str] = None,
    ) -> VisualInspectionResult:
        if not images:
            raise VisualInspectionValidationError("At least one image is required for visual inspection.")

        selected, truncation_note = _select_representative_images(
            images, max_images=self._max_images
        )
        if self._llm is not None:
            client = self._llm
            model_name = self._vision_model or DEFAULT_GROQ_VISION_MODEL
        else:
            client, model_name = create_groq_vision_llm(vision_model=self._vision_model)

        messages = build_vision_inspection_messages(
            selected,
            job_id=job_id,
            issue_type=issue_type,
            complaint_description=complaint_description,
            repair_description=repair_description,
        )

        try:
            structured = client.with_structured_output(VisualInspectionResult)
            raw_output = structured.invoke(messages)
            if isinstance(raw_output, VisualInspectionResult):
                parsed = raw_output
            elif isinstance(raw_output, dict):
                parsed = VisualInspectionResult.model_validate(raw_output)
            else:
                raise VisualInspectionError(
                    f"Unexpected visual inspection output type: {type(raw_output).__name__}"
                )
        except VisualInspectionError:
            raise
        except Exception as exc:
            raise VisualInspectionError(
                f"Failed to complete AI visual inspection: {exc}"
            ) from exc

        extra_limitations = list(parsed.limitations)
        if truncation_note and truncation_note not in extra_limitations:
            extra_limitations.append(truncation_note)
        has_before = any(img.role == "before" for img in selected)
        has_after = any(img.role == "after" for img in selected)
        if not has_before and "No before-repair image provided for baseline comparison." not in extra_limitations:
            extra_limitations.append("No before-repair image provided for baseline comparison.")
        if not has_after and "No after-repair image provided to verify repair completion." not in extra_limitations:
            extra_limitations.append("No after-repair image provided to verify repair completion.")

        return parsed.model_copy(
            update={
                "job_id": job_id,
                "issue_type": issue_type,
                "before_image_quality": parsed.before_image_quality if has_before else "not_provided",
                "after_image_quality": parsed.after_image_quality if has_after else "not_provided",
                "limitations": extra_limitations,
                "safety_cleared_by_image": False,
                "inspected_image_ids": [img.image_id for img in selected],
                "model_used": model_name,
            }
        )


class VisualInspectionService:
    """Service coordinating storage-agnostic AI visual inspection with injectable providers."""

    def __init__(self, *, provider: Optional[VisionProvider] = None) -> None:
        self._provider: VisionProvider = (
            provider if provider is not None else GroqVisionProvider()
        )

    def inspect_images(
        self,
        images: Sequence[VisionImageInput],
        *,
        job_id: str,
        issue_type: IssueType,
        complaint_description: Optional[str] = None,
        repair_description: Optional[str] = None,
    ) -> VisualInspectionResult:
        """Inspect supplied VisionImageInput payloads using the configured VisionProvider."""
        if not isinstance(job_id, str) or not job_id.strip():
            raise VisualInspectionValidationError("job_id must be a non-empty string.")
        if not images:
            raise VisualInspectionValidationError(
                "At least one image must be supplied for visual inspection."
            )
        for img in images:
            if not isinstance(img, VisionImageInput):
                raise VisualInspectionValidationError(
                    "All items must be VisionImageInput instances."
                )
            if not img.data_bytes:
                raise VisualInspectionValidationError(
                    f"Image '{img.image_id}' has empty image bytes."
                )

        result = self._provider.inspect(
            images,
            job_id=job_id.strip(),
            issue_type=issue_type,
            complaint_description=complaint_description,
            repair_description=repair_description,
        )
        if not isinstance(result, VisualInspectionResult):
            raise VisualInspectionError("VisionProvider returned an invalid result object.")
        if result.job_id != job_id.strip():
            raise VisualInspectionValidationError(
                f"Visual inspection result job_id '{result.job_id}' does not match '{job_id}'."
            )
        return result.model_copy(update={"safety_cleared_by_image": False})

    def inspect_job_uploads(
        self,
        job: RepairJob,
        uploaded_images: Sequence[ImageUploadMetadata],
        *,
        image_service: RepairImageService,
        complaint_description: Optional[str] = None,
        repair_description: Optional[str] = None,
    ) -> VisualInspectionResult:
        """Load validated image bytes from RepairImageService and inspect via VisionProvider."""
        validated_meta = image_service.validate_job_images(job, uploaded_images)
        payloads = [
            VisionImageInput(
                image_id=meta.image_id,
                role=meta.role,
                image_format=meta.image_format,
                content_type=meta.content_type,
                data_bytes=image_service.load_image_bytes(
                    meta.image_id, expected_job_id=job.job_id
                ),
            )
            for meta in validated_meta
        ]
        return self.inspect_images(
            payloads,
            job_id=job.job_id,
            issue_type=job.issue_type,
            complaint_description=complaint_description,
            repair_description=repair_description,
        )
