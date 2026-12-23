"""Run against a matching, already hydrated release without changing it."""

import json
from copy import deepcopy
from pathlib import Path
import sys

from lebanon_fuel.validation import decision_tracking as dt
from lebanon_fuel.validation import review_journal as journal
from lebanon_fuel.validation.live_score import protocol


def verify(root, ledger):
    data = json.loads(
        (root / "reports/operations/current_forecast_check.json").read_bytes()
    )
    fs = deepcopy(data["forecasts"])
    t = data["origin"]
    dt.apply_live_calibration(root, ledger, fs, t)
    for before, after in zip(data["forecasts"], fs, strict=True):
        assert before["predicted_price"] == after["predicted_price"]
        if (
            after.get("tier") == 2
            and after.get("public_calibration", {}).get("evaluation_n", 0)
            < dt.MIN_COVERAGE_TEST
        ):
            assert after.get("interval") is None and after.get("probabilities") is None
    summary = journal.load(root, ledger, "decision_1", t)
    assert summary["protocol"] == protocol(root, t)["version"]
    m = fs[0]["public_calibration"]
    return {
        "version": summary["protocol"],
        "counts": summary["counts"],
        "calibration": m["calibration_n"],
        "evaluated": m["evaluation_n"],
    }


if __name__ == "__main__":
    print(json.dumps(verify(Path(__file__).resolve().parents[2], Path(sys.argv[1]))))
