"""Produce and execute a review-only diff in memory. Never issue a prediction."""

import json
import sys
from copy import deepcopy
from difflib import unified_diff
from pathlib import Path
from types import ModuleType

from history import ROOT
from lebanon_fuel.validation import decision_tracking as dt
from lebanon_fuel.validation import review_journal as review
from lebanon_fuel.validation.live_score import protocol


def patch(module, file, fragments):
    name = str(Path(module.__file__).relative_to(ROOT))
    original = (ROOT / name).read_text()
    modified = original
    for src, dst in fragments:
        assert modified.count(src) == 1
        modified = modified.replace(src, dst)
    file.writelines(
        unified_diff(
            original.splitlines(True),
            modified.splitlines(True),
            "a/" + name,
            "b/" + name,
            n=2,
        )
    )
    test = ModuleType(module.__name__)
    test.__package__ = module.__package__
    exec(compile(modified, name, "exec"), test.__dict__)  # noqa: S102 - local audited modules only
    return test


def main(base, out):
    ledger = base.resolve() / "data/forecast_ledger.sqlite"
    case = json.loads(
        (ROOT / "reports/operations/current_forecast_check.json").read_bytes()
    )
    at = case["origin"]
    policy = [("policy = protocol(root)", "policy = protocol(root, at)")]
    with (out / "align_protocol.patch").open("w") as f:
        new = patch(dt, f, policy)
        revised = patch(
            review,
            f,
            policy
            + [
                (
                    'entry["baseline_prices"].items()}',
                    'entry["baseline_prices"].items() if price is not None}',
                ),
                (
                    'if "Last change" in baselines and baselines["Last change"]["absolute_error"] < abs(error):',
                    'if any(baselines[k]["absolute_error"] < abs(error) for k in ("Last change", "Z_repeat_one_change") if k in baselines):',
                ),
            ],
        )
    assert protocol(ROOT, "2026-11-29T18:00:00+00:00")["version"].endswith("v3")
    assert protocol(ROOT, at)["version"].endswith("v4")
    for label, tracker, journal in [
        ("original", dt, review),
        ("aligned", new, revised),
    ]:
        forecasts = deepcopy(case["forecasts"])
        tracker.apply_live_calibration(ROOT, ledger, forecasts, at)
        for row in forecasts:
            if row.get("tier") == 2:
                assert row.get("interval") is None and row.get("probabilities") is None
        m = forecasts[0]["public_calibration"]
        report = journal.load(ROOT, ledger, "decision_1", at)
        print(
            label,
            report["protocol"],
            report["counts"],
            m["evidence_strata"]["provisional_match"]["raw_distinct_targets"],
            m["calibration_n"],
            m["evaluation_n"],
        )
        if label == "aligned":
            assert (
                report["counts"]["matched"] == 5
                and m["calibration_n"] == 3
                and m["evaluation_n"] == 0
            )


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
