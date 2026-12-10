"""Unit tests for official decree PDF parser and table extraction."""
from pathlib import Path
import json
import pytest

from lebanon_fuel.structural.pdf_parser import (
    normalize_arabic,
    parse_arabic_date,
    parse_decision_number,
    parse_decree_table,
    extract_pdf_content,
    parse_official_pdf,
)

ROOT = Path(__file__).resolve().parents[2]
PDF_FIXTURE_DIGITAL = ROOT / "data/raw/official_document/12b629160cb79062cbd84635136cd0bd297376936c1b080b80968c6ff427dd43.pdf"
PDF_FIXTURE_SCANNED = ROOT / "data/raw/official_document/9f59129eaa93ba4fe82d5614a28b73a02ae271e5a1f30a1e5a9537c693fa0d39.pdf"


@pytest.mark.parametrize("raw,expected", [
    ("وزارة الطاق ـة والميـاه", "وزارة الطاقة والمياه"),
    ("وزارة الطاقة والمياه", "وزارة الطاقة والمياه"),
    ("الطاق\nـة 33300", "الطاق\nة 33300"),
])
def test_normalization_repairs_only_horizontal_tatweel_word_spacing(raw, expected):
    assert normalize_arabic(raw) == expected


def test_arabic_date_parsing():
    assert parse_arabic_date("بيروت في 27/10/2010") == "2010-10-27"
    assert parse_arabic_date("الأربعاء 27 تشرين الأول 2010") == "2010-10-27"
    assert parse_arabic_date("تاريخ 12 أيار 2023") == "2023-05-12"
    assert parse_arabic_date("صدر بتاريخ 29/5/2025") == "2025-05-29"
    assert parse_arabic_date("invalid date string") is None


def test_decision_number_parsing():
    assert parse_decision_number("قرار رقم 180") == "180"
    assert parse_decision_number("قرار رقم: 245") == "245"
    assert parse_decision_number("قرار 166 الصادر عن") == "166"
    assert parse_decision_number("بلا قرار مذكور") is None


@pytest.mark.published_snapshot
def test_extract_digital_pdf_content():
    assert PDF_FIXTURE_DIGITAL.is_file(), "Restore the pinned publication fixtures"
    content = extract_pdf_content(PDF_FIXTURE_DIGITAL)
    assert content["page_count"] == 1
    assert content["is_scanned_raster"] is False
    assert content["total_text_length"] > 100
    assert content["sha256"] == "12b629160cb79062cbd84635136cd0bd297376936c1b080b80968c6ff427dd43"
    assert "وزارة الطاقة والمياه" in normalize_arabic(content["pages"][0]["text"])


@pytest.mark.published_snapshot
def test_parse_decree_table_arithmetic():
    assert PDF_FIXTURE_DIGITAL.is_file(), "Restore the pinned publication fixtures"
    content = extract_pdf_content(PDF_FIXTURE_DIGITAL)
    text = content["pages"][0]["text"]
    parsed = parse_decree_table(text)

    assert parsed["date"] == "2010-10-27"
    assert "gasoline_95" in parsed["products"]
    g95 = parsed["products"]["gasoline_95"]
    assert g95["pretax_lbp_20l"] == 20740
    assert g95["tax_and_fees_lbp_20l"] == 12557
    assert g95["consumer_price_lbp_20l"] == 33300
    assert g95["arithmetic_valid"] is True
    assert g95["rounding_discrepancy_lbp_20l"] == 3  # 20740 + 12557 = 33297, rounded up to 33300


@pytest.mark.parametrize('amounts', [
    '1,350,000 139,000 1,489,000', '1,489,000 139,000 1,350,000',
    '١٬٤٨٩٬٠٠٠ ١٣٩٬٠٠٠ ١٬٣٥٠٬٠٠٠',
])
def test_gasoline_pdf_separators_and_reversed_column_order(amounts):
    record = parse_decree_table('بنزين ٩٥ أوكتان ' + amounts)['products']['gasoline_95']
    assert record['pretax_lbp_20l'] == 1_350_000
    assert record['tax_and_fees_lbp_20l'] == 139_000
    assert record['consumer_price_lbp_20l'] == 1_489_000


@pytest.mark.parametrize('text', [
    'بنزين 95 أوكتان 1,350,00 139,000 1,489,000',
    'بنزين 95 أوكتان 1,350,000 139,000 1,480,000',
    'بنزين 95 أوكتان 1,350,000 139,000 1,489,000\nبنزين 95 أوكتان 1,400,000 139,000 1,539,000',
])
def test_gasoline_pdf_rejects_ambiguous_or_unreconciled_prices(text):
    assert not parse_decree_table(text)['gasoline_95_found']

@pytest.mark.published_snapshot
def test_scanned_raster_detection():
    assert PDF_FIXTURE_SCANNED.is_file(), "Restore the pinned publication fixtures"
    result = parse_official_pdf(PDF_FIXTURE_SCANNED)
    assert result["page_count"] == 2
    assert result["is_scanned_raster"] is True
    assert result["extraction_status"] == "scanned_raster_requires_ocr_or_visual_transcription"
    assert "failure_reason" not in result
    assert result["file_sha256"] == "9f59129eaa93ba4fe82d5614a28b73a02ae271e5a1f30a1e5a9537c693fa0d39"


@pytest.mark.published_snapshot
def test_structural_cli_parse_pdf():
    assert PDF_FIXTURE_DIGITAL.is_file(), "Restore the pinned publication fixtures"
    from lebanon_fuel.structural.cli import main
    import io
    from contextlib import redirect_stdout

    buf = io.StringIO()
    with redirect_stdout(buf):
        exit_code = main(["parse-pdf", str(PDF_FIXTURE_DIGITAL)])
    assert exit_code == 0
    payload = json.loads(buf.getvalue())
    assert payload["extraction_status"] == "success_digital_text"
    assert "failure_reason" not in payload
    assert payload["date"] == "2010-10-27"
    assert payload["products"]["gasoline_95"]["consumer_price_lbp_20l"] == 33300


def test_official_pdf_preserves_evidence_when_optional_reader_is_unavailable(tmp_path, monkeypatch):
    from hashlib import sha256
    from lebanon_fuel.structural import pdf_parser

    document = tmp_path / "decree.pdf"
    raw = b"%PDF-1.4\n"
    document.write_bytes(raw)
    monkeypatch.setattr(pdf_parser, "PYPDF_AVAILABLE", False)

    result = parse_official_pdf(document, source_url="https://example.org/decree")
    assert result["file_sha256"] == sha256(raw).hexdigest()
    assert result["source_url"] == "https://example.org/decree"
    assert result["extraction_status"] == "pdf_extraction_failed"
    assert result["failure_reason"] == "pdf_reader_unavailable"
    assert result["error"] == "pypdf is not installed"
    assert result["products"] == {}
    assert result["is_scanned_raster"] is None


@pytest.mark.parametrize("raw", [b"", b"%PDF-1.4\ntruncated document\n"], ids=["empty", "truncated"])
def test_structural_cli_reports_unreadable_pdf_with_nonzero_status(tmp_path, capsys, raw):
    from hashlib import sha256
    from lebanon_fuel.structural.cli import main

    document = tmp_path / "decree.pdf"
    document.write_bytes(raw)

    assert main(["parse-pdf", str(document)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["file_sha256"] == sha256(raw).hexdigest()
    assert result["extraction_status"] == "pdf_extraction_failed"
    assert result["products"] == {}
    assert result["failure_reason"] == "pdf_unreadable"
    assert "unreadable" in result["error"]


def _synthetic_pdf(path, kind):
    from pypdf import PdfWriter
    from pypdf.generic import (
        DecodedStreamObject, DictionaryObject, EncodedStreamObject, NameObject, NumberObject,
    )

    writer = PdfWriter()
    page = writer.add_blank_page(width=72, height=72)
    if kind == "encrypted":
        writer.encrypt("synthetic-test-password", algorithm="RC4-128")
    elif kind == "unsupported":
        stream = EncodedStreamObject()
        stream._data = b"q Q"
        stream[NameObject("/Filter")] = NameObject("/TestUnsupportedFilter")
        page[NameObject("/Contents")] = writer._add_object(stream)
    elif kind in ("image", "truncated-image"):
        width = height = 2
        image_bytes = b"invalid JPEG bytes"
        if kind == "truncated-image":
            from io import BytesIO
            from PIL import Image

            width = height = 18
            raster = Image.new("RGB", (width, height))
            raster.putdata([((n * 149) % 253, (n * 171) % 251, (n * 37) % 249) for n in range(width * height)])
            encoded = BytesIO()
            raster.save(encoded, format="JPEG")
            image_bytes = encoded.getvalue()[:-20]
        image = EncodedStreamObject()
        image._data = image_bytes
        image.update({
            NameObject("/Type"): NameObject("/XObject"),
            NameObject("/Subtype"): NameObject("/Image"),
            NameObject("/Width"): NumberObject(width),
            NameObject("/Height"): NumberObject(height),
            NameObject("/ColorSpace"): NameObject("/DeviceRGB"),
            NameObject("/BitsPerComponent"): NumberObject(8),
            NameObject("/Filter"): NameObject("/DCTDecode"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/XObject"): DictionaryObject({NameObject("/Img"): writer._add_object(image)}),
        })
    elif kind == "encoding":
        embedded_font = DecodedStreamObject()
        # The embedded font's glyph name contains an invalid UTF-8 byte.
        embedded_font.set_data(b"%!PS-AdobeFont-1.0\n/Encoding 256 array\ndup 65 /\xff put\n")
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
            NameObject("/FontDescriptor"): DictionaryObject({
                NameObject("/FontFile"): writer._add_object(embedded_font),
            }),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): writer._add_object(font)}),
        })
        content = DecodedStreamObject()
        content.set_data(b"BT /F1 12 Tf (A) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(content)
    writer.write(path)


@pytest.mark.parametrize("kind,reason", [
    ("encrypted", "pdf_encrypted"),
    ("unsupported", "pdf_unsupported"),
    ("image", "pdf_invalid_image"),
    ("truncated-image", "pdf_invalid_image"),
    ("encoding", "pdf_invalid_encoding"),
])
def test_structural_cli_reports_real_decoder_failures(tmp_path, capsys, kind, reason):
    from hashlib import sha256
    from lebanon_fuel.structural.cli import main

    path = tmp_path / (kind + ".pdf")
    _synthetic_pdf(path, kind)
    url = "https://example.invalid/official/decree.pdf"

    assert main(["parse-pdf", str(path), "--url", url]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["extraction_status"] == "pdf_extraction_failed"
    assert payload["failure_reason"] == reason
    assert payload["file_sha256"] == sha256(path.read_bytes()).hexdigest()
    assert payload["file_path"] == str(path)
    assert payload["source_url"] == url
    assert payload["products"] == {}
    assert payload["page_count"] == 0
    assert payload["is_scanned_raster"] is None


@pytest.mark.parametrize("create_file", [False, True], ids=["missing", "permission-denied"])
def test_structural_cli_leaves_hash_empty_when_input_bytes_cannot_be_read(tmp_path, monkeypatch, capsys, create_file):
    from lebanon_fuel.structural.cli import main

    path = tmp_path / "decree.pdf"
    if create_file:
        path.write_bytes(b"%PDF-1.4\n")
        # The test runner may have privileges that bypass filesystem mode bits.
        read_bytes = Path.read_bytes

        def read_without_permission(current_path):
            if current_path == path:
                raise PermissionError("synthetic permission denial")
            return read_bytes(current_path)

        monkeypatch.setattr(Path, "read_bytes", read_without_permission)
    url = "https://example.invalid/decree.pdf"

    assert main(["parse-pdf", str(path), "--url", url]) == 1
    payload = json.loads(capsys.readouterr().out)
    assert payload["extraction_status"] == "pdf_extraction_failed"
    assert payload["failure_reason"] == "file_unreadable"
    assert payload["file_sha256"] is None
    assert payload["file_path"] == str(path)
    assert payload["source_url"] == url
    assert payload["products"] == {}


@pytest.mark.parametrize("dependency", ["pypdf-decoder", "pillow"])
def test_pdf_decoder_dependency_failure_has_separate_reason(tmp_path, monkeypatch, dependency):
    from hashlib import sha256
    from pypdf.errors import DependencyError
    from lebanon_fuel.structural import pdf_parser

    path = tmp_path / "decree.pdf"
    _synthetic_pdf(path, "blank")

    def unavailable_decoder(_):
        if dependency == "pillow":
            try:
                raise ModuleNotFoundError("synthetic pillow unavailable", name="PIL")
            except ModuleNotFoundError as error:
                raise ImportError("Pillow image decoder required") from error
        raise DependencyError("synthetic dependency unavailable")

    monkeypatch.setattr(pdf_parser, "PdfReader", unavailable_decoder)
    payload = parse_official_pdf(path)
    assert payload["extraction_status"] == "pdf_extraction_failed"
    assert payload["failure_reason"] == "pdf_decoder_unavailable"
    assert payload["file_sha256"] == sha256(path.read_bytes()).hexdigest()
    assert payload["products"] == {}


@pytest.mark.parametrize("error_type,detail", [
    pytest.param(TypeError, "unrelated error", id="TypeError"),
    pytest.param(RuntimeError, "unrelated error", id="RuntimeError"),
    pytest.param(OSError, "unrelated error", id="OSError"),
    pytest.param(ImportError, "unrelated error", id="ImportError"),
    pytest.param(OSError, "image file is truncated", id="non-Pillow-truncation"),
])
def test_pdf_parser_does_not_hide_unrelated_decoder_exceptions(tmp_path, monkeypatch, error_type, detail):
    from types import SimpleNamespace
    from lebanon_fuel.structural import pdf_parser

    path = tmp_path / "decree.pdf"
    _synthetic_pdf(path, "blank")

    class UnexpectedImageError:
        def extract_text(self):
            return ""

        @property
        def images(self):
            raise error_type(detail)

    monkeypatch.setattr(pdf_parser, "PdfReader", lambda _: SimpleNamespace(pages=[UnexpectedImageError()]))
    with pytest.raises(error_type, match=detail):
        extract_pdf_content(path)


def test_readable_blank_pdf_keeps_separate_no_table_status(tmp_path, capsys):
    from lebanon_fuel.structural.cli import main

    path = tmp_path / "blank.pdf"
    _synthetic_pdf(path, "blank")

    assert main(["parse-pdf", str(path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["extraction_status"] == "no_pricing_table_matched"
    assert "failure_reason" not in payload
    assert payload["products"] == {}
