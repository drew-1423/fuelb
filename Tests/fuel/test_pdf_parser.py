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
    assert result["error"] == "pypdf is not installed"
    assert result["products"] == {}
    assert result["is_scanned_raster"] is None


def test_structural_cli_reports_unreadable_pdf_with_nonzero_status(tmp_path, capsys):
    from hashlib import sha256
    from lebanon_fuel.structural.cli import main

    document = tmp_path / "decree.pdf"
    raw = b"%PDF-1.4\ntruncated document\n"
    document.write_bytes(raw)

    assert main(["parse-pdf", str(document)]) == 1
    result = json.loads(capsys.readouterr().out)
    assert result["file_sha256"] == sha256(raw).hexdigest()
    assert result["extraction_status"] == "pdf_extraction_failed"
    assert result["products"] == {}
    assert "unreadable" in result["error"]
