"""Unit and functional tests for PROPVERSE AI OCR & Data Extraction Agent."""

from __future__ import annotations

import io
from typing import Any, Sequence
from unittest.mock import MagicMock

import fitz  # PyMuPDF
from PIL import Image, ImageDraw, ImageFilter
import pytest

from agents.document_verification.ocr_agent import run_ocr_and_extract
from schemas.ocr_schema import (
    OCRConfigurationError,
    OCRCorruptedDocumentError,
    OCRDocumentInput,
    OCRDocumentOutput,
    OCREncryptedDocumentError,
    OCRExtractionError,
    OCRLanguageUnavailableError,
    OCRLLMExtractedFieldItem,
    OCRLLMExtractionResult,
    OCRProcessingConfig,
)
from services.document_ocr_service import (
    OCREnvironmentStatus,
    PageOCRResponse,
    TesseractOCRBackend,
    detect_text_language,
    preprocess_image_for_ocr,
)


def _make_pdf_bytes(pages: Sequence[tuple[str, int]], *, encrypt_password: str | None = None) -> bytes:
    """Create a real in-memory PyMuPDF document with digital text or blank pages."""
    doc = fitz.open()
    for text, rot in pages:
        page = doc.new_page(width=595, height=842)
        if text:
            page.insert_text((50, 80), text, fontsize=11)
        if rot:
            page.set_rotation(rot)
    if encrypt_password:
        perm = fitz.PDF_PERM_ACCESSIBILITY
        raw = doc.tobytes(
            encryption=fitz.PDF_ENCRYPT_AES_256,
            owner_pw=encrypt_password,
            user_pw=encrypt_password,
            permissions=perm,
        )
    else:
        raw = doc.tobytes()
    doc.close()
    return raw


def _make_scanned_pdf_bytes(page_count: int = 1, *, mixed_first_digital: str | None = None) -> bytes:
    """Create a PDF whose scanned pages contain raster images (no native text)."""
    doc = fitz.open()
    start_idx = 0
    if mixed_first_digital:
        p0 = doc.new_page(width=595, height=842)
        p0.insert_text((50, 80), mixed_first_digital, fontsize=11)
        start_idx = 1

    img = Image.new("RGB", (600, 800), color=(248, 248, 248))
    draw = ImageDraw.Draw(img)
    for y in range(60, 420, 40):
        draw.rectangle((40, y, 520, y + 14), fill=(25, 25, 25))
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    img_bytes = buf.getvalue()
    img.close()

    for _ in range(start_idx, page_count):
        page = doc.new_page(width=595, height=842)
        page.insert_image(fitz.Rect(40, 40, 550, 760), stream=img_bytes)

    raw = doc.tobytes()
    doc.close()
    return raw


def _make_image_bytes(
    fmt: str = "PNG",
    *,
    size: tuple[int, int] = (700, 700),
    blank: bool = False,
    blur: bool = False,
    exif_rotate: bool = False,
    frames: int = 1,
) -> bytes:
    imgs: list[Image.Image] = []
    for idx in range(frames):
        im = Image.new("RGB", size, color=(250, 250, 250))
        if not blank:
            draw = ImageDraw.Draw(im)
            for y in range(40, min(size[1] - 40, 500), 35):
                draw.rectangle((30, y, min(size[0] - 30, 500), y + 12), fill=(20 + idx * 5, 20, 20))
        if blur:
            im = im.filter(ImageFilter.GaussianBlur(radius=4))
        imgs.append(im)

    buf = io.BytesIO()
    if fmt.upper() == "TIFF" and frames > 1:
        imgs[0].save(buf, format="TIFF", save_all=True, append_images=imgs[1:])
    else:
        save_kwargs: dict[str, Any] = {}
        if exif_rotate and fmt.upper() == "JPEG":
            exif = imgs[0].getexif()
            exif[274] = 6  # 90 CW EXIF orientation
            save_kwargs["exif"] = exif
        imgs[0].save(buf, format=fmt.upper(), **save_kwargs)

    for im in imgs:
        im.close()
    return buf.getvalue()


class _FakeOCRBackend:
    def __init__(
        self,
        responses: Sequence[PageOCRResponse | Exception],
        *,
        env_status: OCREnvironmentStatus | None = None,
    ) -> None:
        self._responses = list(responses)
        self._idx = 0
        self.calls: list[tuple[list[str], float]] = []
        self._env = env_status or OCREnvironmentStatus(
            tesseract_available=True,
            tesseract_cmd="mock-tesseract",
            available_languages=("ara", "eng"),
            english_available=True,
            arabic_available=True,
        )

    def get_environment_status(self) -> OCREnvironmentStatus:
        return self._env

    def ocr_image(self, image: Any, *, languages: Sequence[str], timeout_seconds: float) -> PageOCRResponse:
        self.calls.append((list(languages), timeout_seconds))
        item = self._responses[min(self._idx, len(self._responses) - 1)]
        self._idx += 1
        if isinstance(item, Exception):
            raise item
        return item


class TestPDFExtractionAndQuality:
    """Verify PyMuPDF digital, scanned, multi-page, mixed, encrypted, blank, rotated, and failed PDFs."""

    def test_digital_multipage_pdf_extracts_without_tesseract_or_groq(self) -> None:
        p1 = (
            "Dubai Land Department Electronic Title Deed\n"
            "Title Deed No: 2024-998811\n"
            "Owner Name: Test Resident Synthetic\n"
            "Plot No: 345-123\n"
            "Unit No: 404\n"
            "Property Area: 1,250.50 sq.ft\n"
            "Issue Date: 15/03/2024\n"
        )
        p2 = (
            "Page 2 Registration Continuation\n"
            "Community: Dubai Marina\n"
            "Building Name: Marina Crown Tower\n"
            "DLD Reference: DLD-REF-7744\n"
            "Registration Date: 20/03/2024\n"
        )
        pdf_bytes = _make_pdf_bytes([(p1, 0), (p2, 90)])
        out = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="DOC-PDF-1",
                original_filename="title_deed.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(pdf_bytes),
                file_bytes=pdf_bytes,
                document_type_hint="dld_electronic_title_deed",
            ),
            # Missing tesseract binary must NOT break pure digital PDF extraction
            ocr_backend=_FakeOCRBackend(
                [],
                env_status=OCREnvironmentStatus(False, None, (), False, False),
            ),
        )
        assert isinstance(out, OCRDocumentOutput)
        assert out.processing_status == "success"
        assert out.total_pages == 2
        assert out.processed_pages == 2
        assert out.document_metadata.is_scanned is False
        assert out.page_results[0].extraction_method == "native_pdf_text"
        assert out.page_results[1].rotation_degrees == 90
        assert 2 in out.quality_assessment.rotated_pages
        by_name = {f.field_name: f for f in out.extracted_fields}
        assert by_name["title_deed_number"].field_value == "2024-998811"
        assert by_name["plot_number"].field_value == "345-123"
        assert by_name["unit_number"].field_value == "404"
        assert by_name["property_area"].normalized_value == "1250.50"
        assert by_name["issue_date"].normalized_value == "2024-03-15"
        assert by_name["community"].source_page == 2

    def test_mixed_digital_scanned_and_blank_pdf_pages(self) -> None:
        raw_mixed = _make_scanned_pdf_bytes(
            page_count=2,
            mixed_first_digital="Dubai Land Department Oqood Certificate\nOqood Reference: OQD-551122\nUnit No: 902\nProperty Area: 950 sqm\n",
        )
        # Append blank page 3
        doc = fitz.open(stream=raw_mixed, filetype="pdf")
        doc.new_page(width=595, height=842)
        mixed_3page = doc.tobytes()
        doc.close()

        backend = _FakeOCRBackend(
            [
                PageOCRResponse(
                    text="Project Name: Creek Horizon\nDeveloper Name: Emaar Properties\nPurchase Value: AED 2,400,000\n",
                    confidence_score=0.88,
                )
            ]
        )
        out = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="DOC-MIXED-1",
                original_filename="oqood.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(mixed_3page),
                file_bytes=mixed_3page,
                document_type_hint="oqood_certificate",
            ),
            ocr_backend=backend,
        )
        assert out.total_pages == 3
        assert out.page_results[0].extraction_method == "native_pdf_text"
        assert out.page_results[1].extraction_method == "pdf_render_ocr"
        assert out.page_results[2].extraction_method == "blank"
        assert out.quality_assessment.blank_pages == [3]
        assert out.processing_status == "success"
        names = {f.field_name for f in out.extracted_fields}
        assert {"oqood_reference", "project_name", "developer_name", "purchase_value"}.issubset(names)

    def test_partial_page_failure_preserves_good_pages(self) -> None:
        pdf_bytes = _make_scanned_pdf_bytes(page_count=2)
        backend = _FakeOCRBackend(
            [
                PageOCRResponse(text="Dubai Municipality Building Permit No: BP-112233\nPlot No: 778-9", confidence_score=0.85),
                RuntimeError("Transient render OCR failure"),
            ]
        )
        out = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="DOC-PARTIAL-1",
                original_filename="permit.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(pdf_bytes),
                file_bytes=pdf_bytes,
            ),
            ocr_backend=backend,
        )
        assert out.processing_status == "partial_success"
        assert out.processed_pages == 1
        assert out.quality_assessment.failed_pages == [2]
        assert out.requires_human_review is True
        assert "BP-112233" in out.combined_text

    def test_all_pages_fail_raises_ocr_extraction_error(self) -> None:
        pdf_bytes = _make_scanned_pdf_bytes(page_count=1)
        backend = _FakeOCRBackend([RuntimeError("Fatal page failure")])
        with pytest.raises(OCRExtractionError):
            run_ocr_and_extract(
                OCRDocumentInput(
                    document_id="DOC-ALLFAIL",
                    original_filename="scan.pdf",
                    file_extension=".pdf",
                    mime_type="application/pdf",
                    file_size_bytes=len(pdf_bytes),
                    file_bytes=pdf_bytes,
                ),
                ocr_backend=backend,
            )

    def test_encrypted_and_corrupted_and_blank_pdfs(self) -> None:
        enc_pdf = _make_pdf_bytes([("Secret deed", 0)], encrypt_password="secret")
        with pytest.raises(OCREncryptedDocumentError):
            run_ocr_and_extract(
                OCRDocumentInput(
                    document_id="DOC-ENC",
                    original_filename="enc.pdf",
                    file_extension=".pdf",
                    mime_type="application/pdf",
                    file_size_bytes=len(enc_pdf),
                    file_bytes=enc_pdf,
                )
            )

        corrupt_pdf = b"%PDF-1.7\n%corrupt_garbage_stream"
        with pytest.raises(OCRCorruptedDocumentError):
            run_ocr_and_extract(
                OCRDocumentInput(
                    document_id="DOC-CORRUPT-PDF",
                    original_filename="bad.pdf",
                    file_extension=".pdf",
                    mime_type="application/pdf",
                    file_size_bytes=len(corrupt_pdf),
                    file_bytes=corrupt_pdf,
                )
            )

        blank_pdf = _make_pdf_bytes([("", 0)])
        out = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="DOC-BLANK-PDF",
                original_filename="blank.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(blank_pdf),
                file_bytes=blank_pdf,
            ),
            ocr_backend=_FakeOCRBackend([PageOCRResponse(text="", confidence_score=0.0)]),
        )
        assert out.processing_status == "unreadable"
        assert out.quality_assessment.blank_pages == [1]


class TestImageOCRAndMultilingualSupport:
    """Verify PNG/JPEG/TIFF preprocessing, quality flags, English/Arabic, and missing Tesseract."""

    @pytest.mark.parametrize(
        ("ext", "mime", "fmt", "frames"),
        [
            (".png", "image/png", "PNG", 1),
            (".jpg", "image/jpeg", "JPEG", 1),
            (".tif", "image/tiff", "TIFF", 2),
        ],
    )
    def test_png_jpeg_and_multiframe_tiff_ocr(self, ext: str, mime: str, fmt: str, frames: int) -> None:
        raw = _make_image_bytes(fmt=fmt, frames=frames)
        backend = _FakeOCRBackend(
            [
                PageOCRResponse(text="Developer NOC Ref: NOC-2025-88\nUnit No: 301", confidence_score=0.89),
                PageOCRResponse(text="Transfer Conditions: Cleared service fees", confidence_score=0.87),
            ]
        )
        out = run_ocr_and_extract(
            OCRDocumentInput(
                document_id=f"DOC-{fmt}",
                original_filename=f"doc{ext}",
                file_extension=ext,
                mime_type=mime,
                file_size_bytes=len(raw),
                file_bytes=raw,
            ),
            ocr_backend=backend,
        )
        assert out.processing_status == "success"
        assert out.total_pages == frames
        assert out.document_metadata.detected_format == ("jpeg" if fmt == "JPEG" else fmt.lower())

    def test_blurry_low_res_rotated_and_blank_images(self) -> None:
        blurry_low = _make_image_bytes("PNG", size=(300, 300), blur=True)
        out_bl = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="DOC-BLUR-LOW",
                original_filename="blur.png",
                file_extension=".png",
                mime_type="image/png",
                file_size_bytes=len(blurry_low),
                file_bytes=blurry_low,
            ),
            ocr_backend=_FakeOCRBackend([PageOCRResponse(text="Partial blurry deed text here", confidence_score=0.52, detected_rotation=90)]),
        )
        assert out_bl.processing_status == "partial_success"
        assert out_bl.quality_assessment.blurry_pages == [1]
        assert out_bl.quality_assessment.low_resolution_pages == [1]
        assert 1 in out_bl.quality_assessment.rotated_pages
        assert out_bl.requires_human_review is True

        blank_jpg = _make_image_bytes("JPEG", blank=True)
        out_blank = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="DOC-BLANK-IMG",
                original_filename="blank.jpg",
                file_extension=".jpg",
                mime_type="image/jpeg",
                file_size_bytes=len(blank_jpg),
                file_bytes=blank_jpg,
            ),
            ocr_backend=_FakeOCRBackend([]),
        )
        assert out_blank.processing_status == "unreadable"
        assert out_blank.quality_assessment.blank_pages == [1]

    def test_preprocessing_preserves_original_image_instance(self) -> None:
        raw = _make_image_bytes("PNG", size=(800, 800))
        with Image.open(io.BytesIO(raw)) as src:
            orig_mode = src.mode
            orig_size = src.size
            res = preprocess_image_for_ocr(src, config=OCRProcessingConfig())
            try:
                assert src.mode == orig_mode
                assert src.size == orig_size
                assert res.image.mode == "L"
            finally:
                res.image.close()

    def test_arabic_and_mixed_language_and_missing_pack_behavior(self) -> None:
        raw = _make_image_bytes("PNG")
        ara_text = "دائرة الأراضي والأملاك\nرقم السند: DLD-8811\nالمالك: Test Synthetic Owner"
        assert detect_text_language(ara_text) == "eng+ara"

        # When ara + eng installed
        out_bi = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="DOC-ARA-1",
                original_filename="deed_ara.png",
                file_extension=".png",
                mime_type="image/png",
                file_size_bytes=len(raw),
                file_bytes=raw,
                requested_languages=["eng", "ara"],
            ),
            ocr_backend=_FakeOCRBackend([PageOCRResponse(text=ara_text, confidence_score=0.90)]),
        )
        assert out_bi.processing_status == "success"
        assert out_bi.page_results[0].detected_language == "eng+ara"
        assert any(f.field_name == "title_deed_number" for f in out_bi.extracted_fields)

        # Missing Arabic when require_requested_languages=True -> controlled OCRLanguageUnavailableError
        no_ara_env = OCREnvironmentStatus(True, "mock", ("eng",), True, False)
        with pytest.raises(OCRLanguageUnavailableError, match="ara.traineddata"):
            run_ocr_and_extract(
                OCRDocumentInput(
                    document_id="DOC-NO-ARA-STRICT",
                    original_filename="deed.png",
                    file_extension=".png",
                    mime_type="image/png",
                    file_size_bytes=len(raw),
                    file_bytes=raw,
                    requested_languages=["eng", "ara"],
                    processing_config=OCRProcessingConfig(require_requested_languages=True),
                ),
                ocr_backend=_FakeOCRBackend([], env_status=no_ara_env),
            )

        # Missing Arabic with non-strict ["eng", "ara"] warns and never claims Arabic extraction succeeded
        out_fallback = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="DOC-NO-ARA-WARN",
                original_filename="deed.png",
                file_extension=".png",
                mime_type="image/png",
                file_size_bytes=len(raw),
                file_bytes=raw,
                requested_languages=["eng", "ara"],
            ),
            ocr_backend=_FakeOCRBackend(
                [PageOCRResponse(text="Dubai Land Department Deed No 123", confidence_score=0.88)],
                env_status=no_ara_env,
            ),
        )
        assert out_fallback.processing_status == "partial_success"
        assert out_fallback.document_metadata.missing_languages == ["ara"]
        assert out_fallback.requires_human_review is True

    def test_missing_tesseract_binary_raises_configuration_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        raw = _make_image_bytes("PNG")
        monkeypatch.setattr("services.document_ocr_service.resolve_tesseract_executable", lambda: None)
        with pytest.raises(OCRConfigurationError, match="Tesseract OCR binary"):
            run_ocr_and_extract(
                OCRDocumentInput(
                    document_id="DOC-NO-TESS",
                    original_filename="scan.png",
                    file_extension=".png",
                    mime_type="image/png",
                    file_size_bytes=len(raw),
                    file_bytes=raw,
                ),
                ocr_backend=TesseractOCRBackend(),
            )


class TestStructuredDataExtractionAllDocumentTypes:
    """Verify deterministic extraction for Dubai property, identity, MRZ, mortgage, NOC, and utility."""

    def test_passport_mrz_mortgage_and_utility_extraction(self) -> None:
        text = (
            "United Arab Emirates Passport\n"
            "Full Name: Synthetic Traveler\n"
            "P<ARESYNTHETIC<<TRAVELER<<<<<<<<<<<<<<<\n"
            "N998877660ARE9002011M3001015<<<<<<<<<<<<<<04\n"
            "Bank Name: Emirates Islamic Bank\n"
            "Mortgage Reference: MTG-554433\n"
            "Outstanding Liability: AED 1,100,000\n"
            "Utility Provider: DEWA\n"
            "Account No: DEWA-778899\n"
            "Premise No: 25491 81023\n"
        )
        pdf_bytes = _make_pdf_bytes([(text, 0)])
        out = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="DOC-ALL-FIELDS",
                original_filename="packet.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(pdf_bytes),
                file_bytes=pdf_bytes,
            )
        )
        fields = {f.field_name: f for f in out.extracted_fields}
        assert fields["passport_number"].normalized_value == "N99887766"
        assert fields["date_of_birth"].normalized_value == "1990-02-01"
        assert fields["expiry_date"].normalized_value == "2030-01-01"
        assert fields["nationality"].normalized_value == "ARE"
        assert fields["bank_name"].field_value == "Emirates Islamic Bank"
        assert fields["mortgage_reference"].field_value == "MTG-554433"
        assert fields["outstanding_liability"].normalized_value == "1100000"
        assert fields["currency"].field_value == "AED"
        assert fields["utility_provider"].field_value == "DEWA"
        assert fields["account_reference"].field_value == "DEWA-778899"
        assert fields["premise_number"].field_value == "25491 81023"

    def test_optional_llm_assisted_extraction_supplements_missing_fields(self) -> None:
        pdf_bytes = _make_pdf_bytes([("Dubai Land Department Title Deed Plot No: 55-12\nEmirates ID: 784-1990-1234567-1", 0)])
        structured = MagicMock()
        structured.invoke.return_value = OCRLLMExtractionResult(
            fields=[
                OCRLLMExtractedFieldItem(
                    field_name="community",
                    field_value="Business Bay",
                    source_page=1,
                    confidence_score=0.86,
                )
            ]
        )
        mock_llm = MagicMock()
        mock_llm.with_structured_output.return_value = structured

        out = run_ocr_and_extract(
            OCRDocumentInput(
                document_id="DOC-LLM-SUPP",
                original_filename="deed.pdf",
                file_extension=".pdf",
                mime_type="application/pdf",
                file_size_bytes=len(pdf_bytes),
                file_bytes=pdf_bytes,
                processing_config=OCRProcessingConfig(enable_llm_extraction=True),
            ),
            llm=mock_llm,
        )
        fields = {f.field_name: f for f in out.extracted_fields}
        assert fields["community"].field_value == "Business Bay"
        assert fields["community"].extraction_method == "llm_assisted"
        sent = structured.invoke.call_args[0][0][1].content
        assert "784-1990-1234567-1" not in sent
