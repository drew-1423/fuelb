from datetime import date
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
import sqlite3

from lebanon_fuel.storage.database import Store

from . import comext, worksheets
from .collect import SCHEMA, record
from .eligibility import screen


HEADER = b"DATAFLOW,LAST UPDATE,freq,reporter,partner,product,flow,indicators,TIME_PERIOD,OBS_VALUE\n"
VALUE = b"ESTAT:DS-045409(1.0),14/02/23,M,IT,WORLD,27101245,1,VALUE_IN_EUROS,2023-01,23000\n"
MASS = b"ESTAT:DS-045409(1.0),14/02/23,M,IT,WORLD,27101245,1,QUANTITY_IN_100KG,2023-01,200\n"
CAPTURE = "2026-12-01T12:00:00+00:00"


class AcquisitionTest(TestCase):
    def parse(self, raw):
        rows, tags = comext.parse(HEADER + raw, retrieved_at=CAPTURE)
        return next(row for row in rows if row["reporter"] == "IT" and row["partner"] == "WORLD"
                    and row["flow"] == "1"), tags

    def test_eur_per_tonne(self):
        row, tags = self.parse(VALUE + MASS)
        self.assertEqual(row["eur_per_tonne"], "1150")
        self.assertEqual(tags, ["14/02/23"])

    def test_no_fill_and_zero_mass(self):
        self.assertIsNone(self.parse(VALUE)[0]["eur_per_tonne"])
        row, _ = self.parse(VALUE + MASS.replace(b",200", b",0"))
        self.assertEqual(row["status"], "zero_value_or_mass")
        self.assertIsNone(row["eur_per_tonne"])

    def test_duplicate_negative_and_future(self):
        for raw in (VALUE + VALUE, VALUE.replace(b",23000", b",-1"),
                    VALUE.replace(b"2023-01", b"2026-12"), VALUE.replace(b"2023-01", b"2023-19")):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                self.parse(raw)

    def test_pdf_discovery_is_official_and_deduplicates(self):
        base = "https://www.dgo.gov.lb/prices"
        page = b'<a href="/upload/a b.pdf#page=3">A</a><a href="/upload/a%20b.pdf">B</a><a href="https://example.com/a.pdf">C</a>'
        self.assertEqual(worksheets.linked_pdfs(page, base), {"https://www.dgo.gov.lb/upload/a%20b.pdf"})
        self.assertIsNone(worksheets.labelled_date("https://energyandwater.gov.lb/mediafiles/prices/1-2024-02-31.pdf"))
        self.assertEqual(worksheets.labelled_date(worksheets.SEED_URLS[0]), date(2023, 2, 1).isoformat())

    def test_first_capture_controls_visibility(self):
        rows = [("2026-11-30", CAPTURE)]
        self.assertEqual(screen(["2026-12-01T11:00:00+00:00", CAPTURE], rows, 2), 1)
        self.assertEqual(screen(["2026-12-07T12:00:00+00:00"], rows, 2), 0)

    def test_capture_append_only_and_same_capture_idempotence(self):
        with TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            self.addCleanup(store.close)
            store.db.executescript(SCHEMA)
            first = store.capture("ministry", worksheets.SEED_URLS[0], b"test", "text/plain", retrieved_at=CAPTURE)
            second = store.capture("ministry", worksheets.SEED_URLS[0], b"test revision", "text/plain", retrieved_at=CAPTURE)
            with store.db:
                record(store, first, "worksheet", "source", {"label": "first"}, "rights")
                record(store, first, "worksheet", "source", {"label": "first"}, "rights")
                record(store, second, "worksheet", "source", {"label": "revised"}, "rights")
                with self.assertRaises(ValueError):
                    record(store, second, "worksheet", "source", {}, "rights")
            with self.assertRaises(sqlite3.IntegrityError):
                store.db.execute("DELETE FROM med_records")
            self.assertEqual(store.db.execute("SELECT count(*) FROM med_records").fetchone()[0], 2)
            self.assertEqual(store.db.execute("SELECT sha256 FROM captures WHERE id=?", (first,)).fetchone()[0],
                             sha256(b"test").hexdigest())

    def test_annex_title_is_required_for_candidate_fields(self):
        self.assertEqual(worksheets.annex_pages({1: "سعر صرف الدولار في السوق الموازي"}), [])
        pages = worksheets.annex_pages({2: "جدول تركيب أسعار مبيع المحروقات السائلة\nالملحق بالقرار رقم ١٩٥ تاريخ ٢٥/٣/٢٠٢٣\nسعر صرف الدولار"})
        self.assertEqual(pages, [{"page": 2, "decision_number": "195", "printed_date_candidate": "2023-03-25",
                                  "field_labels": ["fx"]}])
