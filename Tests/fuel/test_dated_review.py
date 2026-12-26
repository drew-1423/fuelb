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
