import datetime
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

import collector
from collector import Failure, History, SERIES
from journal import Journal, digest

HERE = Path(__file__).parent
AT = datetime.datetime(2026, 3, 4, 12, tzinfo=datetime.timezone.utc)
DAY = "2026-03-03"


def fixture(series, rows=None, unit="USD/mt"):
    return json.dumps({
        "metadata": {"series": series, "unit": unit},
        "observations": rows if rows is not None else [{"date": DAY, "price": 123.45}],
    }).encode()


class AcquisitionTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.journal = Journal(self.root, lambda files: None)
        self.journal.append({"kind": "genesis", "format": 1})
        self.mapping = collector.load_mapping(HERE / "schema.example.json")

    def run_collect(self, send, at=AT, mapping=True):
        collector.collect(self.journal, "synthetic-test-value", self.mapping if mapping else None,
                          "test-checkout", send=send, current_time=lambda: at, sleep=lambda _: None)

    def test_two_series_retrieval_and_exact_duplicate_sightings(self):
        send = Mock(side_effect=lambda series, key: (200, None, fixture(series)))
        self.run_collect(send)
        self.run_collect(send, AT + datetime.timedelta(hours=6))
        restored = Journal(self.root, lambda files: None)
        history = History(restored.events)
        self.assertEqual([call.args[0] for call in send.call_args_list], [*SERIES, *SERIES])
        self.assertEqual(history.first_seen[(SERIES[0], DAY)], AT.isoformat())
        self.assertEqual(history.current[(SERIES[1], DAY)], "123.45")
        self.assertEqual(history.revisions, [])
        self.assertEqual(len(list((restored.root / "evidence").iterdir())), 2)
        self.assertEqual(len([event for event in restored.events if event["kind"] == "api"]), 4)

    def test_revision_reversion_and_csv_does_not_replace_api(self):
        for offset, price in enumerate(("123.4500", "124.01", "123.45")):
            self.run_collect(lambda series, _: (200, None, fixture(series, [{"date": DAY, "price": price}])),
                             AT + datetime.timedelta(hours=offset))
        raw = (f"series,unit,date,price\n{SERIES[0]},USD/mt,2026-02-03,99.21\n"
               f"{SERIES[0]},USD/mt,{DAY},100.2\n").encode()
        rows, duplicates = collector.csv_rows(raw, AT.date())
        imported = AT + datetime.timedelta(hours=4)
        collector.ingest(self.journal, "csv", raw, rows, duplicates, imported)
        state = History(self.journal.events)
        self.assertEqual(state.first_seen[(SERIES[0], DAY)], AT.isoformat())
        self.assertEqual(state.first_seen[(SERIES[0], "2026-02-03")], imported.isoformat())
        self.assertEqual(state.current[(SERIES[0], DAY)], "123.45")
        self.assertEqual([r["price"] for r in state.revisions if r["series"] == SERIES[0]],
                         ["124.01", "123.45"])
        self.assertEqual(state.coverage()[SERIES[0]]["count"], 2)

    def test_rolling_feed_retains_expired_observations(self):
        for offset in range(8):
            end = AT.date() - datetime.timedelta(days=7 - offset)
            rows = [{"date": (end - datetime.timedelta(days=day)).isoformat(), "price": 123.45}
                    for day in range(45)]
            self.run_collect(lambda series, _: (200, None, fixture(series, rows)),
                             AT + datetime.timedelta(hours=4 * offset))
        summary = History(self.journal.events).coverage()
        self.assertEqual([summary[series]["count"] for series in SERIES], [52, 52])

    def test_malformed_rows_fail_closed_and_other_series_is_saved(self):
        bad_payloads = [
            b"not-json",
            fixture(SERIES[1]),
            fixture(SERIES[0], unit="USD/bbl"),
            fixture(SERIES[0], [{"date": "2026-02-30", "price": 100}]),
            fixture(SERIES[0], [{"date": "2026-03-05", "price": 100}]),
            fixture(SERIES[0], [{"date": DAY, "price": True}]),
            fixture(SERIES[0], [{"date": DAY, "price": "-0.01"}]),
            fixture(SERIES[0], [{"date": DAY, "price": "NaN"}]),
            fixture(SERIES[0], [{"date": DAY, "price": None}]),
            fixture(SERIES[0], [{"date": DAY, "price": 100}, {"date": DAY, "price": 101}]),
            fixture(SERIES[0], []),
            fixture(SERIES[0], [{"date": DAY, "price": 100}] * 46),
        ]
        for raw in bad_payloads:
            with self.subTest(synthetic_case=digest(raw)[:8]):
                with self.assertRaisesRegex(Failure, "payload_validation_failed"):
                    self.run_collect(lambda series, _: (200, None, raw if series == SERIES[0] else fixture(series)))
        self.assertNotIn((SERIES[0], DAY), History(self.journal.events).current)
        self.assertIn((SERIES[1], DAY), History(self.journal.events).current)

    def test_duplicate_missing_and_weekday_gap_candidates(self):
        rows = [
            {"date": "2026-02-26", "price": "101.00"},
            {"date": "2026-02-26", "price": "101"},
            {"date": "2026-03-02", "price": None},
            {"date": DAY, "price": "102"},
        ]
        self.run_collect(lambda series, _: (200, None, fixture(series, rows)))
        receipt = self.journal.events[-1]
        self.assertEqual(receipt["explicit_missing"], 1)
        self.assertEqual(receipt["duplicate_rows"], 1)
        self.assertEqual(receipt["weekday_gap_candidates"], ["2026-02-27", "2026-03-02"])

    def test_authentication_failure_quarantines_body_and_stops(self):
        for status in (401, 403):
            send = Mock(return_value=(status, None, b"synthetic error body"))
            with self.assertRaisesRegex(Failure, "authentication_rejected"):
                self.run_collect(send)
            self.assertEqual(send.call_count, 1)
        self.assertFalse((self.journal.root / "evidence").exists())

    def test_http_uses_fixed_tls_host_and_never_follows_redirect(self):
        with patch("collector.http.client.HTTPSConnection") as factory:
            connection = factory.return_value
            response = connection.getresponse.return_value
            response.status = 302
            response.getheader.return_value = None
            self.assertEqual(collector.request(SERIES[0], "synthetic-test-value"), (302, None, None))
            factory.assert_called_once_with("commodityscope.com", timeout=10)
            connection.request.assert_called_once_with("GET", "/desk/api/feed/CS-MED-MOG10",
                headers={"X-Api-Key": "synthetic-test-value", "Accept": "application/json",
                         "Accept-Encoding": "identity"})
            response.read.assert_not_called()
            connection.close.assert_called_once()

    def test_transient_network_and_server_failures_retry_within_bounds(self):
        send = Mock(side_effect=[
            TimeoutError(), (503, None, None), (200, None, fixture(SERIES[0])),
            (200, None, fixture(SERIES[1])),
        ])
        sleep = Mock()
        collector.collect(self.journal, "synthetic-test-value", self.mapping, "test-checkout",
                          send=send, current_time=lambda: AT, sleep=sleep)
        self.assertEqual(send.call_count, 4)
        self.assertEqual([call.args for call in sleep.call_args_list], [(1,), (2,)])

    def test_retry_after_persists_and_rolling_budget_counts_failed_attempts(self):
        send = Mock(return_value=(429, "21600", None))
        with self.assertRaisesRegex(Failure, "provider_rate_limited"):
            self.run_collect(send)
        self.journal = Journal(self.root, lambda files: None)
        with self.assertRaisesRegex(Failure, "provider_cooldown_active"):
            self.run_collect(send, AT + datetime.timedelta(hours=2))
        self.assertEqual(send.call_count, 1)
        self.assertEqual(collector.wait_until(None, AT), AT + collector.WINDOW)
        self.assertEqual(collector.wait_until("Wed, 04 Mar 2026 13:00:00 GMT", AT),
                         AT + datetime.timedelta(hours=1))
        later = AT + datetime.timedelta(hours=7)
        for _ in range(collector.BUDGET - 1):
            collector.reserve(self.journal, SERIES[0], later)
        with self.assertRaisesRegex(Failure, "rolling_request_budget_exhausted"):
            collector.reserve(self.journal, SERIES[0], later)
        collector.reserve(self.journal, SERIES[0], AT + collector.WINDOW)

    def test_interrupted_fetch_leaves_durable_budget_reservation(self):
        with self.assertRaises(KeyboardInterrupt):
            self.run_collect(Mock(side_effect=KeyboardInterrupt()))
        restored = Journal(self.root, lambda files: None)
        self.assertEqual([event["kind"] for event in restored.events], ["genesis", "reserve"])

    def test_probe_retains_unknown_json_without_materializing_prices(self):
        send = Mock(return_value=(200, None, b'{"synthetic_unknown":{"field":1}}'))
        self.run_collect(send, mapping=False)
        self.assertEqual(send.call_count, 2)
        self.assertEqual(len(list((self.journal.root / "evidence").iterdir())), 1)
        self.assertEqual(History(self.journal.events).current, {})

    def test_probe_rejects_escaped_credential_echo(self):
        response = b'{"echo":"synthetic-test-\\u0076alue"}'
        with self.assertRaisesRegex(Failure, "payload_validation_failed"):
            self.run_collect(Mock(return_value=(200, None, response)), mapping=False)
        self.assertFalse((self.journal.root / "evidence").exists())


if __name__ == "__main__":
    unittest.main()
