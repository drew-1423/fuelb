from pathlib import Path

import pandas as pd
import pytest

from lebanon_fuel.validation import decision_tracking, live_score, review_journal
from lebanon_fuel.validation.runner import comparison_grid

ROOT = Path(__file__).resolve().parents[2]


def test_dated_boundary():
    assert live_score.protocol(ROOT, "2026-11-29T21:59:59+00:00")["version"].endswith(
        "v3"
    )
    assert live_score.protocol(ROOT, "2026-11-29T22:00:00+00:00")["version"].endswith(
        "v4"
    )
    assert (decision_tracking.MIN_CALIBRATION, decision_tracking.MIN_COVERAGE_TEST) == (
        30,
        20,
    )


def test_sparse_rows():
    data = pd.DataFrame(
        dict(
            origin=[1, 2, 1],
            family=["G_hybrid", "G_hybrid", "repeat"],
            prediction=[0, 10, 4],
            target_change_lbp_20l=[3, 10, 3],
        )
    )
    required = ["G_hybrid", "repeat"]
    origins, support = comparison_grid(data, required)
    assert origins == {1}
    assert support["repeat"]["paired_hybrid_mae"] == 3
    assert support["repeat"]["paired_mae"] == 1
    assert not comparison_grid(data, required + ["absent"])[0]
    with pytest.raises(ValueError):
        comparison_grid(pd.concat([data, data]), required)
    data.loc[2, "target_change_lbp_20l"] = -1
    with pytest.raises(ValueError):
        comparison_grid(data, required)


def test_review_missing_baseline():
    case = dict(
        forecast=12000,
        actual=3000,
        base_price=5000,
        baseline_prices={"missing": None, "Z_repeat_one_change": 3100},
    )
    result = review_journal._review(
        case, dict(attribution={}, lagged_market_inputs=[]), 3000, decision=False
    )
    assert "Last change benchmark" in result["test_topics"]
    assert "missing" not in result["baselines"]


def test_support_includes_origins_where_every_model_abstained():
    data = pd.DataFrame(dict(origin=[1, 1, 2], family=["G_hybrid", "repeat", "repeat"],
                             prediction=[1., 2., float("inf")], target_change_lbp_20l=[0, 0, 1]))
    required = ["G_hybrid", "repeat"]
    ids, support = comparison_grid(data, required, [1, 2, 3])
    assert ids == {1}
    for row in support.values():
        assert row["unavailable_origins"] == '["2", "3"]'
        assert row["paired_hybrid_n"] == 1
        assert row["predictions_n"] == 1
    ids, support = comparison_grid(pd.DataFrame(), required, [1, 2])
    assert not ids and support["repeat"]["unavailable_origins"] == '["1", "2"]'
    assert support["G_hybrid"]["paired_hybrid_n"] == 0
    for origins in ([1], [1, 1, 2], [1, 2, None]):
        with pytest.raises(ValueError):
            comparison_grid(data, required, origins)


def test_calendar_change_benchmarks_do_not_share_an_identity():
    from lebanon_fuel.validation.scorecard import benchmark_prices
    prices = benchmark_prices(20000, 19000, "day_7", 3.5)
    assert prices["Z_repeat_one_change"] == 21000
    assert prices["Z_horizon_scaled_change"] == 22000
    case = dict(forecast=19000, actual=22000, base_price=20000,
                baseline_prices={"Z_repeat_one_change": None, "Z_horizon_scaled_change": 22000})
    review = review_journal._review(case, dict(attribution={}, lagged_market_inputs=[]),
                                    3000, decision=False)
    assert "Last change benchmark" not in review["test_topics"]


@pytest.mark.parametrize("clock", ["2026-11-29T23:59:59+02:00", "2026-11-29T21:59:59Z"])
def test_beirut_before_midnight_and_missing_offset(clock):
    assert live_score.protocol(ROOT, clock)["version"].endswith("v3")
    assert live_score.protocol(ROOT, "2026-11-30T00:00:00+02:00")["version"].endswith("v4")
    with pytest.raises(ValueError):
        live_score.protocol(ROOT, "2026-11-29T22:00:00")
