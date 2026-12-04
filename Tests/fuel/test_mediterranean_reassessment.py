from datetime import date, datetime, time, timedelta, timezone

from research.mediterranean_reassessment.study import (
    CIF, block_result, cases, fit_changes, matched_basis, observed_window, release_lag_sensitivity,
)


def test_government_archive_admission_keeps_conflict_barrier():
    archive = "government_archive"
    dates = ["2026-10-01", "2026-10-04", "2026-10-06"]
    rows = [dict(source_date=day, verification_status=archive, price_lbp_20l=2_150_000)
            for day in dates]
    start, end = date(2026, 10, 1), date(2026, 10, 12)
    expanded, _ = cases(rows, "archive", 14, start, end, time(3))
    assert len(expanded) == 1
    assert expanded[0]["origin"] < expanded[0]["maturity"]
    assert cases(rows, "legacy", 14, start, end, time(3))[0] == []
    rows[0]["verification_status"] = "conflict"
    assert cases(rows, "archive", 14, start, end, time(3))[0] == []


def test_late_window_and_equality_exclude_observation():
    start = date(2026, 10, 1)
    series = {start+timedelta(days=n): 100+n for n in range(10)}
    cutoff = datetime(2026, 10, 6, 0, tzinfo=timezone.utc)
    assert observed_window(series, cutoff, 2).tolist() == [102, 103]
    assert observed_window(series, cutoff, 2, extra_days=2).tolist() == [100, 101]
    assert observed_window(series, cutoff, 5) is None


def test_train_gate_excludes_labels_maturing_at_origin():
    origin = datetime(2026, 11, 1, tzinfo=timezone.utc)
    row = dict(cif_return5=.04, actual=5, maturity=origin-timedelta(days=1))
    test = dict(origin=origin, cif_return5=.03)
    assert fit_changes([row]*23 + [dict(row, maturity=origin)], test, "med_direct_ridge") is None
    assert fit_changes([row]*24, test, "med_direct_ridge") == 5


def test_tiny_dependent_samples_withhold_inference():
    rows = [dict(target_day=date(2026, 10, d), actual=10, predictions={"a": 8, "b": 0})
            for d in range(1, 10)]
    result = block_result(rows, "a", "b", 28)
    assert result == dict(blocks=1, lower=None, upper=None)


def test_no_release_sensitivity_scores_when_no_common_cases():
    assert release_lag_sensitivity([], [], ("cif_5",))["cif_5"]["base"]["cif_5"]["n"] == 0


def test_matched_window_ignores_different_observation_dates_and_units():
    start = date(2026, 10, 1)
    days = [start + timedelta(days=i) for i in range(9)]
    med = {CIF: {day: (100+i) / 158.987294928 * 1000 / .755 for i, day in enumerate(days)}}
    nyh = [dict(observation_date=day.isoformat(), value=100+i,
                available_at=datetime.combine(day, time(), timezone.utc).isoformat())
           for i, day in enumerate(days) if i != 2]
    anchor = datetime(2026, 10, 8, 5, tzinfo=timezone.utc)
    cutoff = datetime(2026, 10, 10, 5, tzinfo=timezone.utc)
    assert abs(matched_basis(med, nyh, cutoff, anchor, 0)) < 1e-8
    assert matched_basis(med, nyh, cutoff, anchor, 2) is None
