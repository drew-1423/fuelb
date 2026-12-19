"""Inventory public retail annexes without manufacturing benchmark inputs."""
from datetime import date
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from subprocess import run
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
from unicodedata import normalize
import re

from bs4 import BeautifulSoup
from pypdf import PdfReader

from lebanon_fuel.structural.pdf_parser import normalize_arabic, parse_arabic_date


MINISTRY_HOSTS = {"energyandwater.gov.lb", "www.energyandwater.gov.lb"}
DGO_HOSTS = {"dgo.gov.lb", "www.dgo.gov.lb", "en.dgo.gov.lb"}
DGO_PAGES = ("https://www.dgo.gov.lb/prices", "https://www.dgo.gov.lb/prices-station?years=2022",
             "https://www.dgo.gov.lb/prices-station?years=2021", "https://en.dgo.gov.lb/prices")
# Directly indexed official figures. These are discovery seeds, not reviewed fields.
SEED_DAYS = ("2023-02-01", "2023-02-24", "2023-03-15", "2023-03-18", "2023-03-25",
             "2023-06-09", "2023-05-12", "2024-01-05", "2024-01-12", "2024-02-13",
             "2024-02-20", "2024-09-13")
SEED_URLS = tuple(f"https://energyandwater.gov.lb/mediafiles/prices/1-{day}.pdf"
                  for day in SEED_DAYS)
DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
ARABIC = re.compile(r"[\u0621-\u064a]+")

FIELD_TERMS = {
    "goods_cost": ("ثمن البضاعة", "ثمن البضاعه"),
    "fx": ("سعر صرف الدولار",),
    "domestic_transport": ("اجرة النقل", "أجرة النقل"),
    "fees": ("الرسوم",),
    "banking": ("عمولة مصرفية",),
    "station_margin": ("عمولة صاحب المحطة", "عمولة صاحب المحطه"),
    "vat": ("القيمة المضافة", "القيمه المضافه"),
    "retail": ("للمستهلك",),
    "insurance": ("التأمين", "التامين"),
    "density": ("الكثافة", "الكثافه"),
}


def pdf_url(base, href):
    if not isinstance(href, str):
        return None
    target = urlsplit(urljoin(base, href.strip()))
    if (target.scheme != "https" or target.netloc not in MINISTRY_HOSTS | DGO_HOSTS or
            not target.path.lower().endswith(".pdf")):
        return None
    path = quote(target.path, safe="/%()_-.")
    return urlunsplit((target.scheme, target.netloc, path, target.query, ""))


def linked_pdfs(raw, base):
    soup = BeautifulSoup(raw, "html.parser")
    return {url for tag in soup.find_all(["a", "iframe", "object"], href=True)
            if (url := pdf_url(base, tag["href"]))} | {
        url for tag in soup.find_all(["iframe", "object", "embed"])
        if (url := pdf_url(base, tag.get("src") or tag.get("data")))}


def labelled_date(url):
    match = re.search(r"/1-(\d{4}-\d{2}-\d{2})\.pdf$", urlsplit(url).path)
    if match:
        try:
            return date.fromisoformat(match[1]).isoformat()
        except ValueError:
            pass
    return None


def raster_text(raw, page_limit):
    """Bound OCR work for scanned official annexes."""
    with TemporaryDirectory() as directory:
        root = Path(directory)
        pdf = root / "input.pdf"
        pdf.write_bytes(raw)
        run(["pdftoppm", "-f", "1", "-l", str(page_limit), "-scale-to", "2300",
             "-png", str(pdf), str(root / "page")],
            check=True, timeout=25, capture_output=True)
        return {int(page.stem.rsplit("-", 1)[-1]): run(
            ["tesseract", str(page), "stdout", "-l", "ara+eng", "--psm", "6"],
            check=True, timeout=15, capture_output=True,
        ).stdout.decode("utf-8") for page in sorted(root.glob("page-*.png"))}


def annex_pages(texts):
    pages = []
    for page_no, raw_text in sorted(texts.items()):
        text = normalize_arabic(normalize("NFKC", raw_text)).translate(DIGITS)
        text = re.sub(r"[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]", "", text)
        words = ARABIC.findall(text)
        alternatives = (" ".join(words), " ".join(x[::-1] for x in reversed(words)),
                        " ".join(x[::-1] for x in words), " ".join(reversed(words)))
        def seen(phrase):
            return any(phrase in variant for variant in alternatives)
        if all(seen(x) for x in ("جدول", "تركيب")) and (seen("المحروقات") or seen("الأسعار")):
            number = re.search(r"الملحق\s+بالقرار\s+رقم\s*[:،]?\s*([0-9]+)", text)
            pages.append({
                "page": page_no, "decision_number": number[1] if number else None,
                "printed_date_candidate": parse_arabic_date(text),
                "field_labels": sorted(field for field, terms in FIELD_TERMS.items() if any(map(seen, terms))),
            })
    return pages


def classify(raw, *, ocr=False):
    if not raw.startswith(b"%PDF") or len(raw) > 10_000_000:
        raise ValueError("Expected an official PDF under the analysis size limit")
    pdf = PdfReader(BytesIO(raw))
    page_count = len(pdf.pages)
    limit = min(page_count, 4)
    pages = annex_pages({i + 1: pdf.pages[i].extract_text() or "" for i in range(limit)})
    basis = "embedded_text"
    if not pages and ocr and limit:
        pages = annex_pages(raster_text(raw, limit))
        basis = "ocr_requires_manual_review"
    return {
        "classification": ("composition_worksheet_text" if pages and basis == "embedded_text"
                           else "composition_worksheet_ocr_candidate" if pages else "needs_manual_review"),
        "pages": pages, "page_count": page_count, "pages_examined": limit, "basis": basis,
        "publication_at": None, "forecast_eligible": False,
    }
