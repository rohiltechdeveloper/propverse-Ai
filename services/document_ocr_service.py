"""PDF native extraction, image preprocessing, and multilingual Tesseract OCR service."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeoutError
from dataclasses import dataclass
import io
import os
from pathlib import Path
import re
import shutil
from typing import TYPE_CHECKING, Any, Literal, Optional, Protocol, Sequence

from schemas.ocr_schema import (
    OCRConfigurationError,
    OCRCorruptedDocumentError,
    OCRDocumentInput,
    OCRDocumentMetadata,
    OCRExtractionError,
    OCRLanguageCode,
    OCRLanguageUnavailableError,
    OCRPageQuality,
    OCRPageResult,
    OCRProcessingConfig,
    OCRProcessingError,
    OCRQualityAssessment,
    OCRResourceLimitError,
    OCRSecurityAssessment,
    OCRTimeoutError,
)

if TYPE_CHECKING:
    from services.document_file_validation import ValidatedDocumentBinary

WINDOWS_TESSERACT_CANDIDATES: tuple[Path, ...] = (
    Path(r"C:\Program Files\Tesseract-OCR\tesseract.exe"),
    Path(r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe"),
)

TESSERACT_WINDOWS_INSTALL_GUIDE = (
    "Tesseract OCR binary was not found. Install Tesseract OCR on Windows "
    "(e.g. UB-Mannheim Windows installer to `C:\\Program Files\\Tesseract-OCR\\tesseract.exe` "
    "or add `tesseract.exe` to PATH / set TESSERACT_CMD). "
    "During setup, select Arabic (`ara`) and English (`eng`) traineddata language packs."
)

ARABIC_LANGUAGE_INSTALL_GUIDE = (
    "Arabic OCR language pack (`ara.traineddata`) is unavailable in Tesseract `tessdata`. "
    "Download/enable Arabic traineddata inside your Windows Tesseract `tessdata` directory "
    "(e.g. `C:\\Program Files\\Tesseract-OCR\\tessdata\\ara.traineddata`)."
)

_ARABIC_CHAR_RE = re.compile(r"[\u0600-\u06FF\u0750-\u077F\u08A0-\u08FF]")
_LATIN_CHAR_RE = re.compile(r"[A-Za-z]")


@dataclass(frozen=True)
class OCREnvironmentStatus:
    """Detected local OCR engine and language pack capabilities."""

    tesseract_available: bool
    tesseract_cmd: Optional[str]
    available_languages: tuple[str, ...]
    english_available: bool
    arabic_available: bool


@dataclass(frozen=True)
class PageOCRResponse:
    """Output returned by an OCR engine backend for one image/rendered page."""

    text: str
    confidence_score: float
    detected_rotation: int = 0
    warnings: tuple[str, ...] = ()


class OCREngineBackend(Protocol):
    """Protocol abstracting local Tesseract OCR and deterministic test doubles."""

    def get_environment_status(self) -> OCREnvironmentStatus:
        ...

    def ocr_image(
        self,
        image: Any,
        *,
        languages: Sequence[str],
        timeout_seconds: float,
    ) -> PageOCRResponse:
        ...


def detect_text_language(text: str) -> Literal["eng", "ara", "eng+ara", "unknown"]:
    """Detect English, Arabic Unicode, or mixed English+Arabic script presence."""
    has_ara = bool(_ARABIC_CHAR_RE.search(text))
    has_eng = bool(_LATIN_CHAR_RE.search(text))
    if has_ara and has_eng:
        return "eng+ara"
    if has_ara:
        return "ara"
    if has_eng:
        return "eng"
    return "unknown"


def _is_garbled_text(text: str) -> bool:
    stripped = text.strip()
    if not stripped:
        return True
    meaningful = sum(1 for ch in stripped if ch.isalnum() or "\u0600" <= ch <= "\u06ff")
    non_space = sum(1 for ch in stripped if not ch.isspace())
    if meaningful < 8:
        return True
    if non_space > 0 and (meaningful / non_space) < 0.25:
        return True
    return False


def resolve_tesseract_executable() -> Optional[str]:
    """Locate existing Tesseract executable without downloading any external binary."""
    env_cmd = os.getenv("TESSERACT_CMD", "").strip()
    if env_cmd and Path(env_cmd).is_file():
        return env_cmd
    which_cmd = shutil.which("tesseract")
    if which_cmd:
        return which_cmd
    for candidate in WINDOWS_TESSERACT_CANDIDATES:
        if candidate.is_file():
            return str(candidate)
    return None


class TesseractOCRBackend:
    """Real PyTesseract + Tesseract OCR backend with Windows path auto-discovery."""

    def __init__(self, tesseract_cmd: Optional[str] = None) -> None:
        self._explicit_cmd = tesseract_cmd

    def _get_pytesseract(self):
        try:
            import pytesseract
        except ImportError as exc:
            raise OCRConfigurationError(
                f"Python package `pytesseract` is not installed. {TESSERACT_WINDOWS_INSTALL_GUIDE}"
            ) from exc
        cmd = self._explicit_cmd or resolve_tesseract_executable()
        if not cmd or not (Path(cmd).is_file() or shutil.which(cmd)):
            raise OCRConfigurationError(TESSERACT_WINDOWS_INSTALL_GUIDE)
        pytesseract.pytesseract.tesseract_cmd = cmd
        return pytesseract, cmd

    def get_environment_status(self) -> OCREnvironmentStatus:
        try:
            pytesseract, cmd = self._get_pytesseract()
        except OCRConfigurationError:
            return OCREnvironmentStatus(
                tesseract_available=False,
                tesseract_cmd=None,
                available_languages=(),
                english_available=False,
                arabic_available=False,
            )

        try:
            langs = tuple(sorted(set(pytesseract.get_languages(config=""))))
        except Exception:
            langs = ()
        return OCREnvironmentStatus(
            tesseract_available=True,
            tesseract_cmd=cmd,
            available_languages=langs,
            english_available="eng" in langs,
            arabic_available="ara" in langs,
        )

    def ocr_image(
        self,
        image: Any,
        *,
        languages: Sequence[str],
        timeout_seconds: float,
    ) -> PageOCRResponse:
        pytesseract, _ = self._get_pytesseract()
        lang_str = "+".join(languages) if languages else "eng"
        warnings: list[str] = []
        detected_rotation = 0

        try:
            osd = pytesseract.image_to_osd(
                image,
                output_type=pytesseract.Output.DICT,
                timeout=max(1.0, min(timeout_seconds, 10.0)),
            )
            rotate_val = int(osd.get("rotate", 0) or 0)
            if rotate_val in (90, 180, 270):
                detected_rotation = rotate_val
                image = image.rotate(-rotate_val, expand=True)
        except Exception:
            # OSD frequently fails on sparse/short scans; do not fail OCR because OSD could not detect script angle.
            pass

        def _run_tesseract():
            data = pytesseract.image_to_data(
                image,
                lang=lang_str,
                output_type=pytesseract.Output.DICT,
                timeout=timeout_seconds,
            )
            return data

        with ThreadPoolExecutor(max_workers=1) as pool:
            fut = pool.submit(_run_tesseract)
            try:
                data = fut.result(timeout=timeout_seconds)
            except (FutureTimeoutError, TimeoutError) as exc:
                raise OCRTimeoutError(
                    f"OCR processing exceeded timeout of {timeout_seconds} seconds."
                ) from exc
            except Exception as exc:
                msg = str(exc).lower()
                if "timeout" in msg:
                    raise OCRTimeoutError(
                        f"OCR processing exceeded timeout of {timeout_seconds} seconds."
                    ) from exc
                if "failed loading language" in msg or "tessdata" in msg:
                    raise OCRLanguageUnavailableError(
                        f"Requested OCR language pack ({lang_str}) unavailable. {ARABIC_LANGUAGE_INSTALL_GUIDE}"
                    ) from exc
                raise OCRExtractionError("Local OCR execution failed on page image.") from exc

        lines_map: dict[tuple[int, int, int], list[str]] = {}
        confs: list[float] = []
        raw_texts = data.get("text") or []
        raw_confs = data.get("conf") or []
        raw_blocks = data.get("block_num") or [0] * len(raw_texts)
        raw_pars = data.get("par_num") or [0] * len(raw_texts)
        raw_lines = data.get("line_num") or [0] * len(raw_texts)
        for blk, par, ln, word, conf in zip(
            raw_blocks, raw_pars, raw_lines, raw_texts, raw_confs
        ):
            clean_word = str(word or "").strip()
            if not clean_word:
                continue
            key = (int(blk or 0), int(par or 0), int(ln or 0))
            lines_map.setdefault(key, []).append(clean_word)
            try:
                conf_num = float(conf)
                if conf_num >= 0:
                    confs.append(min(100.0, max(0.0, conf_num)) / 100.0)
            except (TypeError, ValueError):
                pass

        extracted = "\n".join(" ".join(line_words) for line_words in lines_map.values()).strip()
        mean_conf = round(sum(confs) / len(confs), 3) if confs else (0.0 if not extracted else 0.5)
        if detected_rotation:
            warnings.append(f"Auto-rotated page by {detected_rotation} degrees for OCR.")
        return PageOCRResponse(
            text=extracted,
            confidence_score=mean_conf,
            detected_rotation=detected_rotation,
            warnings=tuple(warnings),
        )


@dataclass(frozen=True)
class PreprocessedImageResult:
    """Memory-safe preprocessed Pillow image and quality metrics (preserves original image)."""

    image: Any
    width_px: int
    height_px: int
    is_blank: bool
    is_blurry: bool
    is_low_resolution: bool
    exif_rotated: bool
    warnings: tuple[str, ...]


def preprocess_image_for_ocr(
    original_image: Any,
    *,
    config: OCRProcessingConfig,
    is_scanned_render: bool = False,
) -> PreprocessedImageResult:
    """Safely preprocess a copy of `original_image` for OCR without mutating the source image."""
    from PIL import Image, ImageChops, ImageFilter, ImageOps, ImageStat

    warnings: list[str] = []
    # Preserve original image by working strictly on a transposed/copied instance.
    exif_orientation = 1
    try:
        exif_orientation = int(original_image.getexif().get(274, 1) or 1)
    except Exception:
        exif_orientation = 1
    working = ImageOps.exif_transpose(original_image)
    exif_rotated = exif_orientation in (2, 3, 4, 5, 6, 7, 8)
    if working is original_image:
        working = original_image.copy()
    if exif_rotated:
        warnings.append("Corrected EXIF image orientation.")

    orig_w, orig_h = working.size
    if orig_w <= 0 or orig_h <= 0:
        raise OCRCorruptedDocumentError("Image page has invalid dimensions.")

    is_low_resolution = min(orig_w, orig_h) < 500
    if is_low_resolution:
        warnings.append(f"Low image resolution detected ({orig_w}x{orig_h} px).")

    # Memory-safe resizing if pixels approach ceiling
    max_dim = min(config.max_image_dimension, 4096)
    if orig_w > max_dim or orig_h > max_dim:
        scale = max_dim / float(max(orig_w, orig_h))
        new_size = (max(1, round(orig_w * scale)), max(1, round(orig_h * scale)))
        resized = working.resize(new_size, Image.Resampling.LANCZOS)
        working.close()
        working = resized
        warnings.append(f"Resized image safely to {new_size[0]}x{new_size[1]} for memory protection.")

    gray = working.convert("L")
    working.close()

    stat = ImageStat.Stat(gray)
    stddev = float(stat.stddev[0]) if stat.stddev else 0.0
    is_blank = stddev < 2.5
    if is_blank:
        warnings.append("Page appears blank or nearly uniform.")

    # Edge-sharpness check: compare FIND_EDGES and high-frequency blur differential (no OpenCV needed)
    edges = gray.filter(ImageFilter.FIND_EDGES)
    edge_stat = ImageStat.Stat(edges)
    edge_std = float(edge_stat.stddev[0]) if edge_stat.stddev else 0.0
    edges.close()
    reblurred = gray.filter(ImageFilter.GaussianBlur(radius=2))
    high_freq = ImageChops.difference(gray, reblurred)
    _, hf_max = high_freq.getextrema()
    g_min, g_max = gray.getextrema()
    dyn_range = max(1, int(g_max) - int(g_min))
    sharpness_ratio = float(hf_max) / float(dyn_range)
    reblurred.close()
    high_freq.close()
    is_blurry = (not is_blank) and (
        sharpness_ratio < 0.25 or (edge_std < 8.0 and sharpness_ratio < 0.35)
    )
    if is_blurry:
        warnings.append("Image appears blurry or low-contrast; OCR accuracy may be reduced.")

    # Selective preprocessing: avoid destructive thresholding on crisp digital renders
    if not is_blank:
        if stddev < 45.0 or is_blurry:
            enhanced = ImageOps.autocontrast(gray, cutoff=1)
            gray.close()
            gray = enhanced
        if is_scanned_render or is_blurry:
            filtered = gray.filter(ImageFilter.MedianFilter(size=3))
            gray.close()
            gray = filtered
        if stddev < 32.0 and not is_low_resolution:
            # Gentle binary threshold only for faint washed-out scans
            mean_val = float(ImageStat.Stat(gray).mean[0]) if stat.mean else 128.0
            cutoff = max(90, min(180, int(mean_val * 0.85)))
            thresholded = gray.point(lambda px: 255 if px > cutoff else 0, mode="L")
            gray.close()
            gray = thresholded

    final_w, final_h = gray.size
    return PreprocessedImageResult(
        image=gray,
        width_px=final_w,
        height_px=final_h,
        is_blank=is_blank,
        is_blurry=is_blurry,
        is_low_resolution=is_low_resolution,
        exif_rotated=exif_rotated,
        warnings=tuple(warnings),
    )


def _resolve_requested_ocr_languages(
    requested_languages: Sequence[OCRLanguageCode],
    env_status: OCREnvironmentStatus,
    *,
    require_requested: bool,
) -> tuple[list[str], list[str], list[str]]:
    """Return (active_languages, missing_languages, warnings) or raise controlled errors."""
    if not env_status.tesseract_available:
        raise OCRConfigurationError(TESSERACT_WINDOWS_INSTALL_GUIDE)

    missing: list[str] = []
    available_requested: list[str] = []
    for lang in requested_languages:
        if lang in env_status.available_languages:
            available_requested.append(lang)
        else:
            missing.append(lang)

    warnings: list[str] = []
    if missing:
        if require_requested or not available_requested:
            raise OCRLanguageUnavailableError(
                f"Requested OCR language pack(s) unavailable: {', '.join(missing)}. {ARABIC_LANGUAGE_INSTALL_GUIDE}"
            )
        warnings.append(
            f"Requested OCR language pack(s) unavailable: {', '.join(missing)}. "
            "Proceeding without claiming extraction in missing languages."
        )

    return available_requested, missing, warnings


def _classify_page_quality(
    *,
    extracted_text: str,
    confidence: float,
    is_blank: bool,
    is_blurry: bool,
    is_low_resolution: bool,
) -> OCRPageQuality:
    if is_blank and not extracted_text.strip():
        return "blank"
    if _is_garbled_text(extracted_text):
        if is_blurry:
            return "blurry"
        if is_low_resolution:
            return "low_resolution"
        return "unreadable"
    if is_blurry:
        return "blurry" if confidence < 0.70 else "partially_readable"
    if is_low_resolution and confidence < 0.75:
        return "low_resolution"
    if confidence < 0.65:
        return "partially_readable"
    return "readable"


def run_document_ocr(
    doc_input: OCRDocumentInput,
    validated_binary: ValidatedDocumentBinary,
    *,
    ocr_backend: Optional[OCREngineBackend] = None,
) -> tuple[
    list[OCRPageResult],
    OCRDocumentMetadata,
    OCRQualityAssessment,
    OCRSecurityAssessment,
    Literal["success", "partial_success", "unreadable", "unsupported", "failed"],
    list[str],
    list[str],
]:
    """Execute native PDF extraction + intelligent scanned-page / image OCR pipeline."""
    backend = ocr_backend or TesseractOCRBackend()
    config = doc_input.processing_config
    page_results: list[OCRPageResult] = []
    warnings: list[str] = []
    errors: list[str] = []
    blank_pages: list[int] = []
    blurry_pages: list[int] = []
    low_res_pages: list[int] = []
    rotated_pages: list[int] = []
    failed_pages: list[int] = []
    any_scanned = False

    env_status: Optional[OCREnvironmentStatus] = None
    active_langs: Optional[list[str]] = None
    missing_langs: list[str] = []

    def _ensure_ocr_ready() -> tuple[list[str], OCREnvironmentStatus]:
        nonlocal env_status, active_langs, missing_langs
        if env_status is None or active_langs is None:
            env_status = backend.get_environment_status()
            active_langs, missing_langs, lang_warns = _resolve_requested_ocr_languages(
                doc_input.requested_languages,
                env_status,
                require_requested=config.require_requested_languages,
            )
            warnings.extend(lang_warns)
        return active_langs, env_status

    if validated_binary.detected_format == "pdf":
        import fitz

        try:
            pdf_doc = fitz.open(stream=doc_input.file_bytes, filetype="pdf")
        except Exception as exc:
            raise OCRCorruptedDocumentError("Failed to open PDF document.") from exc

        try:
            for idx in range(pdf_doc.page_count):
                page_no = idx + 1
                try:
                    page = pdf_doc.load_page(idx)
                    native_text = (page.get_text("text") or "").strip()
                    page_rotation = int(getattr(page, "rotation", 0) or 0)
                    if page_rotation:
                        rotated_pages.append(page_no)

                    if len(native_text) >= config.min_native_text_chars_per_page and not _is_garbled_text(native_text):
                        lang = detect_text_language(native_text)
                        page_warns = (
                            [f"PDF page rotated {page_rotation} degrees; native text extracted cleanly."]
                            if page_rotation
                            else []
                        )
                        page_results.append(
                            OCRPageResult(
                                page_number=page_no,
                                extracted_text=native_text,
                                extraction_method="native_pdf_text",
                                confidence_score=0.96,
                                detected_language=lang,
                                page_quality="readable",
                                warnings=page_warns,
                                rotation_degrees=page_rotation,
                                source_reference=f"pdf:page:{page_no}:native",
                            )
                        )
                        continue

                    # Insufficient or scanned native text -> render & OCR page
                    any_scanned = True
                    langs, _ = _ensure_ocr_ready()
                    zoom = max(1.0, config.render_dpi / 72.0)
                    pix = page.get_pixmap(matrix=fitz.Matrix(zoom, zoom), alpha=False)
                    if pix.width * pix.height > config.max_image_pixels:
                        raise OCRResourceLimitError(
                            f"Rendered page {page_no} pixel dimensions exceed safety limit."
                        )
                    from PIL import Image

                    pil_img = Image.open(io.BytesIO(pix.tobytes("png")))
                    try:
                        prep = preprocess_image_for_ocr(pil_img, config=config, is_scanned_render=True)
                    finally:
                        pil_img.close()

                    try:
                        if prep.is_blank and not native_text:
                            blank_pages.append(page_no)
                            page_results.append(
                                OCRPageResult(
                                    page_number=page_no,
                                    extracted_text="",
                                    extraction_method="blank",
                                    confidence_score=0.0,
                                    detected_language="unknown",
                                    page_quality="blank",
                                    warnings=list(prep.warnings),
                                    rotation_degrees=page_rotation,
                                    source_reference=f"pdf:page:{page_no}:blank",
                                )
                            )
                            continue

                        ocr_res = backend.ocr_image(
                            prep.image,
                            languages=langs,
                            timeout_seconds=config.ocr_timeout_seconds,
                        )
                    finally:
                        prep.image.close()

                    combined_page_text = ocr_res.text or native_text
                    page_conf = ocr_res.confidence_score
                    all_page_warns = list(prep.warnings) + list(ocr_res.warnings)
                    if prep.is_blurry:
                        blurry_pages.append(page_no)
                    if prep.is_low_resolution:
                        low_res_pages.append(page_no)
                    total_rot = (page_rotation + ocr_res.detected_rotation) % 360
                    if ocr_res.detected_rotation and page_no not in rotated_pages:
                        rotated_pages.append(page_no)

                    pq = _classify_page_quality(
                        extracted_text=combined_page_text,
                        confidence=page_conf,
                        is_blank=prep.is_blank,
                        is_blurry=prep.is_blurry,
                        is_low_resolution=prep.is_low_resolution,
                    )
                    page_results.append(
                        OCRPageResult(
                            page_number=page_no,
                            extracted_text=combined_page_text,
                            extraction_method="hybrid" if native_text and ocr_res.text else "pdf_render_ocr",
                            confidence_score=page_conf,
                            detected_language=detect_text_language(combined_page_text),
                            page_quality=pq,
                            warnings=all_page_warns,
                            rotation_degrees=total_rot,
                            source_reference=f"pdf:page:{page_no}:ocr",
                        )
                    )
                except (
                    OCRConfigurationError,
                    OCRLanguageUnavailableError,
                    OCRTimeoutError,
                    OCRResourceLimitError,
                ):
                    raise
                except Exception as exc:
                    failed_pages.append(page_no)
                    errors.append(f"Page {page_no} extraction failed ({type(exc).__name__}).")
                    page_results.append(
                        OCRPageResult(
                            page_number=page_no,
                            extracted_text="",
                            extraction_method="failed",
                            confidence_score=0.0,
                            detected_language="unknown",
                            page_quality="failed",
                            warnings=["Page extraction failed safely."],
                            source_reference=f"pdf:page:{page_no}:failed",
                        )
                    )
        finally:
            pdf_doc.close()

    else:
        # Image formats (PNG, JPEG, TIFF multi-frame)
        from PIL import Image

        any_scanned = True
        langs, _ = _ensure_ocr_ready()
        with Image.open(io.BytesIO(doc_input.file_bytes)) as root_img:
            n_frames = max(1, int(getattr(root_img, "n_frames", 1)))
            for frame_idx in range(n_frames):
                page_no = frame_idx + 1
                try:
                    root_img.seek(frame_idx)
                    frame_copy = root_img.copy()
                    try:
                        prep = preprocess_image_for_ocr(frame_copy, config=config, is_scanned_render=False)
                    finally:
                        frame_copy.close()

                    try:
                        if prep.exif_rotated:
                            rotated_pages.append(page_no)
                        if prep.is_blank:
                            blank_pages.append(page_no)
                            page_results.append(
                                OCRPageResult(
                                    page_number=page_no,
                                    extracted_text="",
                                    extraction_method="blank",
                                    confidence_score=0.0,
                                    detected_language="unknown",
                                    page_quality="blank",
                                    warnings=list(prep.warnings),
                                    source_reference=f"image:frame:{page_no}:blank",
                                )
                            )
                            continue

                        ocr_res = backend.ocr_image(
                            prep.image,
                            languages=langs,
                            timeout_seconds=config.ocr_timeout_seconds,
                        )
                    finally:
                        prep.image.close()

                    if prep.is_blurry:
                        blurry_pages.append(page_no)
                    if prep.is_low_resolution:
                        low_res_pages.append(page_no)
                    if ocr_res.detected_rotation and page_no not in rotated_pages:
                        rotated_pages.append(page_no)

                    pq = _classify_page_quality(
                        extracted_text=ocr_res.text,
                        confidence=ocr_res.confidence_score,
                        is_blank=prep.is_blank,
                        is_blurry=prep.is_blurry,
                        is_low_resolution=prep.is_low_resolution,
                    )
                    page_results.append(
                        OCRPageResult(
                            page_number=page_no,
                            extracted_text=ocr_res.text,
                            extraction_method="image_ocr",
                            confidence_score=ocr_res.confidence_score,
                            detected_language=detect_text_language(ocr_res.text),
                            page_quality=pq,
                            warnings=list(prep.warnings) + list(ocr_res.warnings),
                            rotation_degrees=ocr_res.detected_rotation,
                            source_reference=f"image:frame:{page_no}:ocr",
                        )
                    )
                except (
                    OCRConfigurationError,
                    OCRLanguageUnavailableError,
                    OCRTimeoutError,
                    OCRResourceLimitError,
                ):
                    raise
                except Exception as exc:
                    failed_pages.append(page_no)
                    errors.append(f"Frame {page_no} OCR failed ({type(exc).__name__}).")
                    page_results.append(
                        OCRPageResult(
                            page_number=page_no,
                            extracted_text="",
                            extraction_method="failed",
                            confidence_score=0.0,
                            detected_language="unknown",
                            page_quality="failed",
                            warnings=["Frame extraction failed safely."],
                            source_reference=f"image:frame:{page_no}:failed",
                        )
                    )

    if failed_pages and len(failed_pages) == len(page_results):
        raise OCRExtractionError("All pages failed during OCR extraction.")

    usable_pages = [
        p
        for p in page_results
        if p.extraction_method not in ("failed", "blank")
        and p.page_quality not in ("unreadable", "failed", "blank")
        and p.extracted_text.strip()
    ]
    readable_confs = [
        p.confidence_score
        for p in page_results
        if p.extraction_method not in ("failed", "blank")
    ]
    avg_conf = round(sum(readable_confs) / len(readable_confs), 3) if readable_confs else 0.0

    if not usable_pages and not failed_pages:
        overall_quality: Literal["readable", "partially_readable", "unreadable"] = "unreadable"
        status: Literal["success", "partial_success", "unreadable", "unsupported", "failed"] = "unreadable"
    elif failed_pages or missing_langs or avg_conf < config.min_confidence_for_success or any(
        p.page_quality in ("partially_readable", "blurry", "low_resolution", "unreadable")
        for p in page_results
        if p.page_quality != "blank"
    ):
        overall_quality = "partially_readable" if usable_pages else "unreadable"
        status = "partial_success" if usable_pages else "unreadable"
    else:
        overall_quality = "readable"
        status = "success"

    quality_warns: list[str] = []
    if blank_pages:
        quality_warns.append(f"Blank pages detected: {blank_pages}")
    if blurry_pages:
        quality_warns.append(f"Blurry pages detected: {blurry_pages}")
    if low_res_pages:
        quality_warns.append(f"Low-resolution pages detected: {low_res_pages}")
    if failed_pages:
        quality_warns.append(f"Failed pages excluded from text extraction: {failed_pages}")

    quality_assessment = OCRQualityAssessment(
        overall_quality=overall_quality,
        average_confidence=avg_conf,
        blank_pages=blank_pages,
        blurry_pages=blurry_pages,
        low_resolution_pages=low_res_pages,
        rotated_pages=rotated_pages,
        failed_pages=failed_pages,
        missing_language_support=missing_langs,
        quality_warnings=warnings + quality_warns,
    )

    metadata = OCRDocumentMetadata(
        original_filename=doc_input.original_filename,
        file_extension=doc_input.file_extension,
        mime_type=doc_input.mime_type,
        file_size_bytes=doc_input.file_size_bytes,
        detected_format=validated_binary.detected_format,
        is_scanned=any_scanned,
        ocr_engine=("tesseract" if any_scanned else "pymupdf_native"),
        available_languages=list(env_status.available_languages) if env_status else [],
        requested_languages=list(doc_input.requested_languages),
        missing_languages=missing_langs,
        sha256_checksum=validated_binary.sha256_checksum,
    )

    security_assessment = OCRSecurityAssessment(
        magic_bytes_verified=True,
        mime_extension_consistent=True,
        active_content_blocked=True,
        resource_limits_enforced=True,
        security_flags=list(validated_binary.security_flags),
    )

    return page_results, metadata, quality_assessment, security_assessment, status, warnings, errors
