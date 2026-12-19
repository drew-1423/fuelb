import numpy as np
import pandas as pd
import pytest
from controls import comparable
from experiment import costs, tune
from history import decorate, observed
from score import blocks, holm, stat


def test_boundary():
    rows = [
        {
            "source_date": "2026-12-04",
            "price_lbp_20l": 200,
            "verification_status": "provisional_corroborated",
            "source_url": "test",
            "revision_id": 2,
        }
    ]
    r = {
        "anchor": "2026-12-01",
        "receipt": None,
        "issued": "2026-12-03T21:59:59+00:00",
        "horizon": "decision_1",
    }
    assert observed(rows, r)["timely"]
    assert not observed(rows, dict(r, receipt="2026-12-03T22:00:00+00:00"))["timely"]
    assert not observed(rows, dict(r, horizon="decision_2"))
    assert not observed(
        rows, dict(r, horizon="day_1", endpoint="2026-12-04T22:00:00+02:00")
    )


def test_sparse_family():
    z = pd.DataFrame(
        {"origin": [1, 2, 2], "family": ["a", "a", "b"], "prediction": [1.0, 2.0, 1.0]}
    )
    same, diagnostic = comparable(z, ["a", "b"])
    assert list(same.index) == [2] and diagnostic["removed"] == [1]
    assert comparable(z, ["a", "missing"])[0].empty
    with pytest.raises(ValueError):
        comparable(pd.concat([z, z]), ["a"])


def test_scoring():
    z = decorate(
        pd.DataFrame(
            {
                "target": ["a", "b"],
                "base": [1e5] * 2,
                "actual": [103000, 96000],
                "predicted": [101000, 90000],
            }
        )
    )
    assert (
        list(z.direction) == [0, -1]
        and stat(z)["mae"] == 4000
        and stat(z)["bias"] == -4000
    )
    assert np.isnan(blocks([1, 2], 4)[0])
    assert np.allclose(holm(pd.Series([0.04, 0.01, 0.03])), [0.06, 0.03, 0.06])


def test_future_excluded():
    values = np.arange(200.0).reshape(100, 2)
    y = values[:, 1]
    val = tune(values[:80], y[:80], values[80])[0]
    values[81:] = 1e9
    assert tune(values[:80], y[:80], values[80])[0] == val
    assert costs(np.ones(24), "2026-12-14", "2026-12-15", "2026-12-15")[15] == 0
