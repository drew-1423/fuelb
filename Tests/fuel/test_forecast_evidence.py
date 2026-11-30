"""Check descriptive statistics against the frozen observations and registrations."""
import csv
import json
from collections import defaultdict
from hashlib import sha256
from pathlib import Path
from statistics import mean

import pytest

from lebanon_fuel.forecasting.live import HORIZONS
from lebanon_fuel.validation import evidence


ROOT = Path(__file__).resolve().parents[2]


def test_live_pin_records_observed_development_metrics_for_all_artifacts():
    registry = json.loads((ROOT / "config/live_forecasting.json").read_text())
    cases = defaultdict(list)
    source = ROOT / "reports/forecasting/development_predictions.csv"
    with source.open() as stream:
        for row in csv.DictReader(stream):
            if row["family"] == "G_hybrid" and row["regime"] == "stabilized_fx_2023_2026":
                cases[row["horizon"]].append(row)
    registered = registry["quantitative_candidates"]
    assert tuple(row["horizon"] for row in registered) == HORIZONS
    assert registry["pinned_family"] == "G_hybrid"
    for row in registered:
        assert row["family"] == "G_hybrid" and row["selection_basis"] == "manual_research_pin"
        assert "performance" not in row
        sample = cases[row["horizon"]]
        dates = [case["origin"] for case in sample]
        errors = [abs(float(case["prediction"]) - float(case["target_change_lbp_20l"])) for case in sample]
        assert row["development_mae"] == pytest.approx(mean(errors))
        assert row["development_evidence"] == dict(classification="development_out_of_fold_latest_vintage_research",
            n=len(sample), first_origin=min(dates), last_origin=max(dates), source=str(source.relative_to(ROOT)))
        assert sha256((ROOT / row["path"] / "bundle.joblib").read_bytes()).hexdigest() == row["artifact_sha256"]


def test_all_origin_and_paired_metrics_use_different_origin_sets():
    all_origins, paired = evidence.next_decision_holdout(ROOT, "G_hybrid")
    assert all_origins["n"] == 4 and all_origins["first_origin"] == "2026-08-04"
    assert all_origins["mae"] == pytest.approx(18_951.178974679555)
    assert paired["G_hybrid"]["mae"] == pytest.approx(366.16826975414097)
    assert paired["Z_last_change"]["mae"] == 15_500
    for result in paired.values():
        assert result["n"] == 2 and result["first_origin"] == "2026-08-08"
        assert result["last_origin"] == "2026-11-07"


def test_retrospective_benchmark_tradeoffs_and_historical_ranges_reconcile():
    scores, dates = evidence.retrospective_comparison(ROOT)
    source = json.loads((ROOT / "reports/trust_phase1/evaluation.json").read_text())
    assert dates == tuple(source["dates"])
    saved = {row["family"]: row for row in source["shared_origin_comparisons"]}
    assert len(scores) == len(saved) == 3
    for score in scores:
        original = saved[score["family"]]
        assert score["n"] == original["n"] == 20
        assert score["mae"] == pytest.approx(original["mae_lbp"])
        assert score["rmse"] == pytest.approx(original["rmse_lbp"])
        assert score["direction_hits"] == original["direction_hits"]
    scores = {row["family"]: row for row in scores}
    assert scores["G_hybrid"]["mae"] < scores["Z_last_change"]["mae"]
    assert scores["Z_last_change"]["rmse"] < scores["G_hybrid"]["rmse"]
    ranges = evidence.historical_ranges(ROOT)
    assert ranges
    for row in ranges:
        original = source["historical_saved_holdout_by_horizon"][row["Horizon"]]["intervals"][row["Nominal research range"][:-1]]
        assert row["Model"] == "G_hybrid"
        assert row["Measured cases"] == original["interval_n"]
        assert row["Coverage"] == f'{original["interval_coverage"]:.1%}'
        assert row["Average width · LBP"] == pytest.approx(original["interval_mean_width_lbp"])
