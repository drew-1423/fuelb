"""Read-only coverage screen before any forecast fit or loss comparison."""
from argparse import ArgumentParser
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
import json
import sqlite3

from lebanon_fuel.automation.publication import hydrate
from lebanon_fuel.market.catalog import SERIES

BASELINES = ("nyh_gasoline", "italy_gasoline_ex_tax", "greece_gasoline_ex_tax")


def connect(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def screen(origins, source_rows, stale_days):
    count = 0
    for clock in origins:
        origin = datetime.fromisoformat(clock)
        if origin.tzinfo is None:
            raise ValueError("Forecast origin must include a timezone")
        start = (origin.date() - timedelta(days=stale_days)).isoformat()
        if any(start <= period <= origin.date().isoformat() and
               datetime.fromisoformat(available) <= origin for period, available in source_rows):
            count += 1
    return count


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    parser.add_argument("--acquisition", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_bytes())
    hydrate(manifest, args.scratch, database_only=True)
    with closing(connect(args.scratch / "data/forecast_ledger.sqlite")) as ledger:
        origins = [r[0] for r in ledger.execute("""SELECT DISTINCT origin FROM forecasts
            WHERE horizon='decision_1' AND mode LIKE 'prospective%' ORDER BY origin""")]
    with closing(connect(args.scratch / "data/lebanon_fuel.sqlite")) as history:
        sources = {}
        for sid in BASELINES:
            rows = history.execute("""SELECT o.observation_date,min(max(ms.available_at,c.retrieved_at))
               FROM market_observations o JOIN market_sightings ms ON o.id=ms.observation_id
               JOIN captures c ON c.id=ms.capture_id WHERE o.valid=1 AND o.series_id=?
               GROUP BY o.observation_date ORDER BY o.observation_date""", (sid,)).fetchall()
            sources[sid] = {
                "dates_2023_forward": sum(day >= "2023-01-01" for day, _ in rows),
                "first_observation": rows[0][0] if rows else None,
                "last_observation": rows[-1][0] if rows else None,
                "first_retained_sighting": min((x[1] for x in rows), default=None),
                "origins_with_fresh_captured_value": screen(origins, rows, SERIES[sid].stale_days),
            }
    trade = json.loads((args.acquisition / "comext_latest.json").read_bytes())
    first_capture = min((r["first_seen_at"] for r in trade), default=None)
    # Any origin at or after the first capture requires a full revision-aware,
    # same-target study. We do not treat this necessary screen as a scorecard.
    possible = sum(datetime.fromisoformat(t) >= datetime.fromisoformat(first_capture)
                   for t in origins) if first_capture else 0
    result = {
        "fuel_publication": manifest["tag"], "horizon": "decision_1",
        "cohort": "distinct origins of recorded prospective forecast ledger rows",
        "origins": len(origins), "first_origin": origins[0] if origins else None,
        "last_origin": origins[-1] if origins else None,
        "baseline_source_sighting_coverage_upper_bound": sources,
        "comext_first_seen": first_capture, "origins_at_or_after_first_seen": possible,
        "released_pairwise_scores": None,
        "decision": ("no chronological overlap with first observed Comext vintage" if not possible
                     else "requires matured certified labels and same-origin model evaluation"),
    }
    encoded = json.dumps(result, sort_keys=True, indent=2) + "\n"
    (args.acquisition / "decision_1_eligibility.json").write_text(encoded)
    print("ELIGIBILITY", encoded, flush=True)


if __name__ == "__main__":
    main()
