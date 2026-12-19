from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from research.mediterranean_forecast.study import BRENT, CIF, FOB, NYH, association, diagnostics_at, feed_rows, vintages


def test_receipts_exclude_future_and_same_cutoff_revisions():
    early = datetime(2026, 11, 1, 11, tzinfo=timezone.utc)
    late = early + timedelta(hours=1)
    day = "2026-10-30"
    events = [(late, [[FOB, day, "102"]]), (early, [[FOB, day, "100"]])]
    state, first, revisions = vintages(events, cutoff=early)
    assert state[FOB] == {}
    state, first, revisions = vintages(events, cutoff=late)
    assert state[FOB][date.fromisoformat(day)] == Decimal("100")
    assert first[FOB, date.fromisoformat(day)] == early
    assert not revisions[FOB]
    state, first, revisions = vintages(events)
    assert state[FOB][date.fromisoformat(day)] == Decimal("102")
    assert first[FOB, date.fromisoformat(day)] == early
    assert revisions[FOB] == 1


def test_date_diagnostics_omit_same_day_and_require_exact_proxy_endpoints():
    start = date(2026, 10, 1)
    dates = [start + timedelta(days=n) for n in range(28)]
    med = {FOB: {d: 100 + i for i, d in enumerate(dates)},
           CIF: {d: 120 + i for i, d in enumerate(dates)}}
    cutoff = dates[25]
    spot = {NYH: {dates[19]: 100, dates[24]: 102}, BRENT: {dates[24]: 105}}
    features = diagnostics_at(cutoff, med, spot)
    assert features["fob"] == 124
    assert features["cif_mean20"] == 134.5
    assert features["cif_fob"] == 20
    assert "cif_minus_nyh_gasoline_r5" in features
    assert "cif_minus_brent_spot_r5" not in features


def test_duplicate_csv_is_rejected(tmp_path):
    path = tmp_path / "assessment.csv"
    row = f"{FOB},USD/mt,2026-10-31,100\n"
    path.write_text("series,unit,date,price\n" + row + row)
    with pytest.raises(ValueError, match="duplicate"):
        feed_rows(path)


def test_small_or_degenerate_associations_have_no_coefficient():
    assert association([dict(x=1, y=2)], "x", "y")["correlation"] is None
    rows = [dict(x=n, y=n, z=n) for n in range(20)]
    assert association(rows, "x", "y")["correlation"] == 1
    assert association(rows, "x", "y", ("z",))["correlation"] is None
