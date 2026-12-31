"""End-to-end verification tests executing the real installed Windows Tesseract OCR binary.

Notice:
- Uses ONLY synthetic documents generated in memory (no PII, no external files).
- Exercises actual `TesseractOCRBackend` subprocess execution (no mock OCR backend)
  for English PNG/JPEG, Arabic PNG, and scanned PDFs, plus native PyMuPDF bypass checks
  and controlled failure checks for missing binaries/language packs.
"""

from __future__ import annotations

import io
from pathlib import Path
from unittest.mock import MagicMock, patch

import fitz
from PIL import Image, ImageDraw, ImageFont
import pytest

from agents.document_verification.ocr_agent import (
    run_ocr_and_classify_document,
    run_ocr_and_extract,
)
from schemas.document_schema import DocumentClassificationLLMOutput
from schemas.ocr_schema import (
    OCRConfigurationError,
    OCRDocumentInput,
    OCRLanguageUnavailableError,
    OCRProcessingConfig,
)
from services.document_ocr_service import (
    OCREnvironmentStatus,
    TesseractOCRBackend,
    resolve_tesseract_executable,
)

_ENV_STATUS = TesseractOCRBackend().get_environment_status()
pytestmark = pytest.mark.skipif(
    not _ENV_STATUS.tesseract_available,
    reason="Real Tesseract binary is not installed in this environment.",
)

_ARIAL_TTF = Path(r"C:\Windows\Fonts\arial.ttf")


def _render_english_image_bytes(lines: list[str], fmt: str = "PNG") -> bytes:
    """Render clean high-contrast synthetic English document text into PNG or JPEG bytes."""
    im = Image.new("RGB", (1500, 950), color=(255, 255, 255))
    draw = ImageDraw.Draw(im)
    font = (
        ImageFont.truetype(str(_ARIAL_TTF), 34)
        if _ARIAL_TTF.is_file()
        else ImageFont.load_default()
    )
    draw.multiline_text((80, 70), "\n".join(lines), fill=(0, 0, 0), font=font, spacing=18)

    buf = io.BytesIO()
    save_kwargs = {"quality": 95} if fmt.upper() == "JPEG" else {}
    im.save(buf, format=fmt.upper(), **save_kwargs)
    im.close()
    return buf.getvalue()


def _render_scanned_pdf_from_images(image_bytes_list: list[bytes]) -> bytes:
    """Embed raster images into PDF pages with zero selectable native text."""
    doc = fitz.open()
    for img_bytes in image_bytes_list:
        page = doc.new_page(width=842, height=1191)
        page.insert_image(fitz.Rect(30, 30, 812, 600), stream=img_bytes)
    raw = doc.tobytes()
    doc.close()
    return raw


def _render_arabic_png_bytes(html_lines: list[str]) -> bytes:
    """Render right-to-left connected Arabic glyphs cleanly via PyMuPDF HarfBuzz/FriBidi."""
    doc = fitz.open()
    page = doc.new_page(width=1200, height=560)
    body = "<br>".join(html_lines)
    html = (
        '<div dir="rtl" style="font-family: Arial, Tahoma, sans-serif; '
        'font-size: 38px; line-height: 1.7; color: #000000;">'
        f"{body}"
        "</div>"
    )
    page.insert_htmlbox(fitz.Rect(60, 60, 1140, 500), html)
    pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
    raw = pix.tobytes("png")
    doc.close()
    return raw


class TestRealTesseractEndToEndOCR:
    """Verify real local Tesseract OCR execution across PNG, JPEG, scanned PDF, English, and Arabic."""

    def test_real_tesseract_environment_discovery(self) -> None:
        exe = resolve_tesseract_executable()
        status = TesseractOCRBackend().get_environment_status()

        assert exe is not None and Path(exe).is_file()
        assert status.tesseract_available is True
        assert status.tesseract_cmd == exe
        assert "eng" in status.available_languages
        assert "ara" in status.available_languages
        assert "osd" in status.available_languages
        assert status.english_available is True
        assert status.arabic_available is True

    @pytest.mark.parametrize(
        ("fmt", "ext", "mime"),
        [
            ("PNG", ".png", "image/png"),
            ("JPEG", ".jpg", "image/jpeg"),
        ],
    )
    def test_real_tesseract_english_png_and_jpeg_ocr(
        self, fmt: str, ext: str, mime: str
    ) -> None:
        img_bytes = _render_english_image_bytes(
            [
                "Government of Dubai",
                "Dubai Land Department",
                "Electronic Title Deed",
                "Title Deed No: TD-998877",
                "Plot No: 412-B",
                "Unit No: 1204",
                "Property Area: 1450 sqft",
                "Building: Marina Gate Tower",
                "Community: Dubai Marina",
            ],
            fmt=fmt,
        )

        # Explicitly omit mock backend (`ocr_backend=None`) so real Tesseract runs.
        out = run_ocr_and_extract(
            OCRDocumentInput(
                document_id=f"REAL-{fmt}-EN",
                original_filename=f"title_deed{ext}",
                file_extension=ext,
                mime_type=mime,
                file_size_bytes=len(img_bytes),
                file_bytes=img_bytes,
                requested_languages=["eng"],
                document_type_hint="dld_electronic_title_deed",
            )
        )

        assert out.processing_status == "success"
        assert out.total_pages == 1
        assert out.processed_pages == 1
        assert out.document_metadata.is_scanned is True
        assert out.document_metadata.ocr_engine == "tesseract"
        assert "eng" in out.document_metadata.available_languages

        page = out.page_results[0]
        assert page.page_number == 1
        assert page.extraction_method == "image_ocr"
        assert page.detected_language == "eng"
        assert page.page_quality == "readable"
        assert page.confidence_score >= 0.75
        assert out.quality_assessment.overall_quality == "readable"
        assert out.quality_assessment.average_confidence >= 0.75

        assert "Dubai Land Department" in out.combined_text
        assert "Electronic Title Deed" in out.combined_text
        assert "TD-998877" in out.combined_text
        assert "Marina Gate Tower" in out.combined_text

        fields = {f.field_name: f.field_value for f in out.extracted_fields}
        assert fields.get("title_deed_number") == "TD-998877"
        assert fields.get("plot_number") == "412-B"
        assert fields.get("unit_number") == "1204"
        assert fields.get("building_name") == "Marina Gate Tower"
        assert fields.get("community") == "Dubai Marina"

    def test_real_tesseract_scanned_multipage_pdf_ocr(self) -> None:
        page1_img = _render_english_image_bytes(
            [
                "Dubai Land Department",
                "Oqood Registration Certificate",
                "Oqood Reference: OQD-551122",
                "Unit No: 902",
                "Property Area: 950 sqm",
            ],
            fmt="PNG",
        )
        page2_img = _render_english_image_bytes(
            [
                "Project Name: Creek Horizon",
                "Developer Name: Emaar Properties",
                "Building: Tower A",
                "Purchase Value: AED 2,400,000",
            ],
            fmt="PNG",
        )
        scanned_pdf = _render_scanned_pdf_from_images([page1_img, page2_img])

        # Confirm PDF truly has zero native text before running OCR
        probe_doc = fitz.open(stream=scanned_pdf, filetype="pdf")
        try:
            assert all(not (probe_doc.load_page(i).get_text("text") or "").strip() for i in range(2))
        finally:
            probe_doc.close()

        out = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="REAL-SCAN-PDF-2P",
                original_filename="scanned_oqood.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(scanned_pdf),
                file_bytes=scanned_pdf,
                requested_languages=["eng"],
                document_type_hint="oqood_certificate",
            )
        )

        assert out.total_pages == 2
        assert out.processed_pages == 2
        assert out.processing_status == "success"
        assert out.document_metadata.is_scanned is True
        assert out.document_metadata.ocr_engine == "tesseract"
        assert [p.page_number for p in out.page_results] == [1, 2]
        assert out.page_results[0].extraction_method == "pdf_render_ocr"
        assert out.page_results[1].extraction_method == "pdf_render_ocr"
        assert out.page_results[0].source_reference == "pdf:page:1:ocr"
        assert out.page_results[1].source_reference == "pdf:page:2:ocr"
        assert out.quality_assessment.average_confidence >= 0.75

        fields = {f.field_name: f.field_value for f in out.extracted_fields}
        assert fields.get("oqood_reference") == "OQD-551122"
        assert fields.get("unit_number") == "902"
        assert fields.get("project_name") == "Creek Horizon"
        assert fields.get("developer_name") == "Emaar Properties"

    def test_real_tesseract_arabic_language_ocr(self) -> None:
        arabic_png = _render_arabic_png_bytes(
            [
                "دائرة الأراضي والأملاك دبي",
                "شهادة ملكية عقار إلكترونية",
                "رقم القطعة 412",
                "رقم الوحدة 1204",
            ]
        )

        out = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="REAL-PNG-ARA",
                original_filename="arabic_deed.png",
                file_extension=".png",
                mime_type="image/png",
                file_size_bytes=len(arabic_png),
                file_bytes=arabic_png,
                requested_languages=["ara"],
            )
        )

        assert out.processing_status in ("success", "partial_success")
        assert out.total_pages == 1
        assert out.document_metadata.ocr_engine == "tesseract"
        assert "ara" in out.document_metadata.available_languages
        page = out.page_results[0]
        assert page.page_number == 1
        assert page.extraction_method == "image_ocr"
        assert page.detected_language == "ara"
        assert page.confidence_score > 0.4
        assert any("\u0600" <= ch <= "\u06ff" for ch in out.combined_text)
        # Verify core Arabic words are recognized accurately
        assert "دبي" in out.combined_text or "الأراضي" in out.combined_text or "شهادة" in out.combined_text

    def test_digital_pdf_uses_native_pymupdf_without_invoking_tesseract(self) -> None:
        doc = fitz.open()
        page = doc.new_page(width=595, height=842)
        page.insert_text(
            (72, 100),
            (
                "Dubai Land Department\n"
                "Electronic Title Deed\n"
                "Title Deed No: TD-100200\n"
                "Plot No: 88-A\n"
                "Unit No: 505\n"
                "Building: Downtown Views\n"
            ),
            fontsize=13,
        )
        digital_pdf = doc.tobytes()
        doc.close()

        with patch.object(
            TesseractOCRBackend, "ocr_image", autospec=True
        ) as spy_ocr:
            out = run_ocr_and_extract(
                OCRDocumentInput(
                    document_id="REAL-DIGITAL-BYPASS",
                    original_filename="digital_deed.pdf",
                    file_extension=".pdf",
                    mime_type="application/pdf",
                    file_size_bytes=len(digital_pdf),
                    file_bytes=digital_pdf,
                    requested_languages=["eng"],
                )
            )

        assert spy_ocr.call_count == 0
        assert out.processing_status == "success"
        assert out.document_metadata.is_scanned is False
        assert out.document_metadata.ocr_engine == "pymupdf_native"
        assert out.page_results[0].extraction_method == "native_pdf_text"
        assert out.page_results[0].confidence_score == 0.96

    def test_real_ocr_integrates_with_document_classification(self) -> None:
        png_bytes = _render_english_image_bytes(
            [
                "Dubai Land Department",
                "Electronic Title Deed",
                "Title Deed No: TD-778899",
                "Plot No: 300-C",
                "Unit No: 707",
                "Building: Burj Vista",
            ],
            fmt="PNG",
        )
        mock_clf_llm = MagicMock()
        mock_structured = MagicMock()
        mock_structured.invoke.return_value = DocumentClassificationLLMOutput(
            document_type="dld_electronic_title_deed",
            document_category="property_ownership",
            jurisdiction="dubai_uae",
            confidence_score=0.95,
            detected_indicators=["Dubai Land Department", "Electronic Title Deed"],
            issuing_authority_indicators=["Dubai Land Department"],
            document_source_format="scanned_ocr",
            document_quality="readable",
            classification_reason="Clear real-Tesseract DLD title deed extraction.",
        )
        mock_clf_llm.with_structured_output.return_value = mock_structured

        out = run_ocr_and_classify_document(
            OCRDocumentInput(
                document_id="REAL-OCR-CLF",
                original_filename="deed.png",
                file_extension=".png",
                mime_type="image/png",
                file_size_bytes=len(png_bytes),
                file_bytes=png_bytes,
                requested_languages=["eng"],
            ),
            declared_jurisdiction="Dubai, UAE",
            classification_llm=mock_clf_llm,
        )

        assert out.processing_status == "success"
        assert out.classification_result is not None
        assert out.classification_result.document_type == "dld_electronic_title_deed"
        assert out.classification_result.classification_status == "classified"
        assert mock_structured.invoke.call_count == 1

    def test_controlled_errors_when_executable_or_language_unavailable(self) -> None:
        png_bytes = _render_english_image_bytes(
            ["Dubai Land Department Title Deed No: TD-111222"],
            fmt="PNG",
        )

        # 1. Missing Tesseract executable path raises OCRConfigurationError
        missing_exe_backend = TesseractOCRBackend(
            tesseract_cmd=r"C:\NonExistentDir\missing_tesseract.exe"
        )
        with pytest.raises(OCRConfigurationError):
            run_ocr_and_extract(
                OCRDocumentInput(
                    document_id="ERR-NO-EXE",
                    original_filename="deed.png",
                    file_extension=".png",
                    mime_type="image/png",
                    file_size_bytes=len(png_bytes),
                    file_bytes=png_bytes,
                    requested_languages=["eng"],
                ),
                ocr_backend=missing_exe_backend,
            )

        # 2. Missing strict requested language pack raises OCRLanguageUnavailableError
        real_backend = TesseractOCRBackend()
        with patch.object(
            real_backend,
            "get_environment_status",
            return_value=OCREnvironmentStatus(
                tesseract_available=True,
                tesseract_cmd=_ENV_STATUS.tesseract_cmd,
                available_languages=("eng",),
                english_available=True,
                arabic_available=False,
            ),
        ):
            with pytest.raises(OCRLanguageUnavailableError):
                run_ocr_and_extract(
                    OCRDocumentInput(
                        document_id="ERR-NO-ARA",
                        original_filename="deed.png",
                        file_extension=".png",
                        mime_type="image/png",
                        file_size_bytes=len(png_bytes),
                        file_bytes=png_bytes,
                        requested_languages=["ara"],
                        processing_config=OCRProcessingConfig(require_requested_languages=True),
                    ),
                    ocr_backend=real_backend,
                )

        # 3. Direct call to real Tesseract with a nonexistent traineddata code raises OCRLanguageUnavailableError
        with Image.open(io.BytesIO(png_bytes)) as img:
            with pytest.raises(OCRLanguageUnavailableError):
                real_backend.ocr_image(img, languages=["zzz_missing"], timeout_seconds=10.0)
