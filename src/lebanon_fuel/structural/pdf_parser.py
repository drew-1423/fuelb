"""Official Lebanese Ministry of Energy & Water (MEW) PDF decree parser.

Extracts tabular price schedules, taxes, dates, and decision numbers from
digital decrees, and extracts embedded raster images and hashes from scanned decrees.
"""
from datetime import date, datetime
from decimal import Decimal as D
from hashlib import sha256
from io import BytesIO
from pathlib import Path
import re
from typing import Any, Dict, List, Optional, Tuple

try:
    from pypdf import PdfReader, errors as pdf_errors
    PYPDF_AVAILABLE = True
except ImportError:
    PYPDF_AVAILABLE = False

_IMAGE_DECODE_ERRORS = ()
try:
    from PIL import UnidentifiedImageError
except ImportError:
    pass
else:
    _IMAGE_DECODE_ERRORS = (UnidentifiedImageError,)
if PYPDF_AVAILABLE and hasattr(pdf_errors, "EmptyImageDataError"):
    _IMAGE_DECODE_ERRORS += (pdf_errors.EmptyImageDataError,)


ARABIC_MONTHS = {
    "كانون الثاني": 1,
    "شباط": 2,
    "آذار": 3,
    "نيسان": 4,
    "أيار": 5,
    "حزيران": 6,
    "تموز": 7,
    "آب": 8,
    "أيلول": 9,
    "تشرين الأول": 10,
    "تشرين الاول": 10,
    "تشرين أول": 10,
    "تشرين اول": 10,
    "تشرين الثاني": 11,
    "تشرين ثاني": 11,
    "كانون الأول": 12,
    "كانون الاول": 12,
    "كانون أول": 12,
    "كانون اول": 12,
}

PRODUCT_PATTERNS = {
    "gasoline_95": r"بنزين\s*95\s*أوكتان",
    "gasoline_98": r"بنزين\s*98\s*أوكتان",
    "kerosene": r"كـ?از",
    "gasoil": r"مـ?ازوت",
    "diesel": r"ديـ?زل\s*أويـ?ل",
    "lpg_10kg": r"غـ?از\s*سائـ?ل\s*/\s*قـ?ارورة\s*10\s*كلـ?غ",
    "lpg_12_5kg": r"غـ?از\s*سائـ?ل\s*/\s*قـ?ارورة\s*12\.5\s*كلغ",
}
AMOUNT = r"(\d{1,3}(?:,\d{3})+|\d+)(?![\d,.])"


def normalize_arabic(text: str) -> str:
    """Remove tatweel and extraction spacing inside words, preserving boundaries."""
    if not text:
        return ""
    # Some supported PDF extractors put a horizontal space before a connecting
    # tatweel inside a word (e.g. الطاق ـة). Do not join ordinary words or lines.
    letters = r"\u0621-\u063a\u0641-\u064a"
    cleaned = re.sub(rf"(?<=[{letters}])[ \t]+(?=\u0640[{letters}])", "", text)
    cleaned = cleaned.replace("\u0640", "")
    return cleaned


def parse_arabic_date(text: str) -> Optional[str]:
    """Parse Arabic decree date string into ISO YYYY-MM-DD format."""
    text = normalize_arabic(text)
    # 1. Numeric format: dd/mm/yyyy or dd-mm-yyyy
    num_match = re.search(r"(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})", text)
    if num_match:
        day, month, year = map(int, num_match.groups())
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            pass

    # 2. Text format: e.g. "27 تشرين الأول 2010"
    for month_name, month_num in ARABIC_MONTHS.items():
        pattern = rf"(\d{{1,2}})\s+{month_name}\s+(\d{{4}})"
        match = re.search(pattern, text)
        if match:
            day, year = int(match.group(1)), int(match.group(2))
            try:
                return date(year, month_num, day).isoformat()
            except ValueError:
                pass

    return None


def parse_decision_number(text: str) -> Optional[str]:
    """Extract official decree / decision number if present."""
    match = re.search(r"قرار\s*(?:رقم)?\s*[:\s]*(\d+)", text)
    if match:
        return match.group(1)
    return None


def _is_truncated_pillow_image(error: OSError) -> bool:
    """Identify Pillow's deferred image read failure among plain OSErrors."""
    detail = str(error)
    if detail != "image file is truncated" and not detail.startswith("image file is truncated ("):
        return False
    origin = error.__traceback__
    while origin is not None and origin.tb_next is not None:
        origin = origin.tb_next
    return origin is not None and origin.tb_frame.f_globals.get("__name__") == "PIL.ImageFile"


def extract_pdf_content(pdf_path: Path) -> Dict[str, Any]:
    """Extract raw bytes hash, page text streams, and embedded images from a PDF file."""
    pdf_path = Path(pdf_path)
    failure = {
        "path": str(pdf_path), "sha256": None, "page_count": 0,
        "is_scanned_raster": None, "total_text_length": 0, "pages": [],
    }
    try:
        raw_bytes = pdf_path.read_bytes()
    except OSError:
        return dict(failure, failure_reason="file_unreadable", error="PDF file could not be read")

    file_sha256 = sha256(raw_bytes).hexdigest()
    failure["sha256"] = file_sha256
    if not PYPDF_AVAILABLE:
        return dict(failure, failure_reason="pdf_reader_unavailable", error="pypdf is not installed")

    pages = []
    total_text_length = 0
    try:
        reader = PdfReader(BytesIO(raw_bytes))
        for i, page in enumerate(reader.pages):
            page_text = page.extract_text() or ""
            total_text_length += len(page_text)
            image_info = []
            for img in getattr(page, "images", ()):
                img_bytes = img.data
                image_info.append({
                    "name": img.name,
                    "sha256": sha256(img_bytes).hexdigest(),
                    "size_bytes": len(img_bytes),
                })
            pages.append({
                "page_number": i + 1,
                "text": page_text,
                "text_length": len(page_text),
                "images": image_info,
            })
    except pdf_errors.FileNotDecryptedError:
        return dict(failure, failure_reason="pdf_encrypted", error="PDF requires a decryption password")
    except pdf_errors.DependencyError:
        return dict(failure, failure_reason="pdf_decoder_unavailable", error="A PDF decoder is unavailable")
    except NotImplementedError:
        return dict(failure, failure_reason="pdf_unsupported", error="PDF uses an unsupported feature")
    except UnicodeDecodeError:
        return dict(failure, failure_reason="pdf_invalid_encoding", error="PDF text encoding could not be decoded")
    except (*_IMAGE_DECODE_ERRORS, OSError) as error:
        if not isinstance(error, _IMAGE_DECODE_ERRORS) and not _is_truncated_pillow_image(error):
            raise
        return dict(failure, failure_reason="pdf_invalid_image", error="An embedded PDF image could not be decoded")
    except ImportError as error:
        # pypdf loads Pillow only when it needs to extract images.
        if error.name != "PIL" and getattr(error.__cause__, "name", None) != "PIL":
            raise
        return dict(failure, failure_reason="pdf_decoder_unavailable", error="A PDF decoder is unavailable")
    except (pdf_errors.PdfReadError, pdf_errors.ParseError):
        return dict(failure, failure_reason="pdf_unreadable", error="PDF is unreadable")

    is_scanned = total_text_length < 50 and any(p["images"] for p in pages)

    return {
        "path": str(pdf_path),
        "sha256": file_sha256,
        "page_count": len(pages),
        "is_scanned_raster": is_scanned,
        "total_text_length": total_text_length,
        "pages": pages,
    }


def parse_decree_table(text: str) -> Dict[str, Any]:
    """Parse tabular fuel pricing figures from raw Arabic text."""
    norm_text = "".join(str(int(c)) if c.isdecimal() else c for c in normalize_arabic(text))
    norm_text = norm_text.replace("٬", ",")
    products = {}
    for product_key, label in PRODUCT_PATTERNS.items():
        pattern = label + (r"\s+" + AMOUNT) * 3
        candidates = set()
        for match in re.finditer(pattern, norm_text):
            first, tax, last = (int(value.replace(",", "")) for value in match.groups())
            orientations = {(first, tax, last), (last, tax, first)}
            # A unique accounting identity can disambiguate the two extraction directions.
            candidates.update((base, charge, total) for base, charge, total in orientations
                              if 0 < base <= total and abs(base + charge - total) <= 10)
        if len(candidates) == 1:
            (pretax, tax, total), = candidates
            sum_check = pretax + tax
            diff = abs(sum_check - total)
            products[product_key] = {
                "pretax_lbp_20l": pretax,
                "tax_and_fees_lbp_20l": tax,
                "consumer_price_lbp_20l": total,
                "recomputed_sum_lbp_20l": sum_check,
                "rounding_discrepancy_lbp_20l": diff,
                "arithmetic_valid": diff <= 10,
            }

    decree_date = parse_arabic_date(text)
    decision_num = parse_decision_number(text)

    return {
        "date": decree_date,
        "decision_number": decision_num,
        "products": products,
        "gasoline_95_found": "gasoline_95" in products,
    }


def parse_official_pdf(pdf_path: Path, source_url: Optional[str] = None) -> Dict[str, Any]:
    """End-to-end parser extracting official pricing decree data from a PDF."""
    pdf_path = Path(pdf_path)
    content = extract_pdf_content(pdf_path)

    full_text = "\n\n".join(p["text"] for p in content["pages"])
    parsed = parse_decree_table(full_text)

    result = {
        "file_sha256": content["sha256"],
        "file_path": str(pdf_path),
        "source_url": source_url,
        "page_count": content["page_count"],
        "is_scanned_raster": content["is_scanned_raster"],
        "date": parsed["date"],
        "decision_number": parsed["decision_number"],
        "products": parsed["products"],
    }
    if "error" in content:
        result.update(extraction_status="pdf_extraction_failed", failure_reason=content["failure_reason"],
                      error=content["error"])
    elif parsed["gasoline_95_found"]:
        result["extraction_status"] = "success_digital_text"
    elif content["is_scanned_raster"]:
        result["extraction_status"] = "scanned_raster_requires_ocr_or_visual_transcription"
    else:
        result["extraction_status"] = "no_pricing_table_matched"
    return result
