"""Read-only next-decision scorecard for the forecasts actually issued live."""
from contextlib import closing
import json
from math import isfinite, sqrt
from pathlib import Path
import sqlite3
from statistics import mean, median

from lebanon_fuel.domain import BEIRUT, PROVISIONAL_PRICE, VERIFIED
from .decision_events import event_clocks, stamp

HORIZONS = ("decision_1", "decision_2", "decision_4", "day_1",
            "day_3", "day_7", "day_14", "day_30")
COHORTS = ("Government-backed price", "Provisional source agreement", "Other or undocumented price")
METHODS = {"forecast": "Issued forecast", "no_change": "No change", "last_change": "Repeat last observed change"}

QUERY = """
WITH live AS (
    SELECT * FROM forecasts
    WHERE mode IN ('prospective', 'prospective_research')
      AND origin >= :start AND created_at >= :start
), batches AS (
    SELECT run_id, origin,
           COUNT(*) = :count AND COUNT(DISTINCT horizon) = :count
             AND SUM(horizon IN ({horizons})) = :count
             AND (SUM(status = 'issued' AND predicted_price IS NOT NULL) = :count
                  OR SUM(status = 'abstained') = :count) AS complete
    FROM live GROUP BY run_id, origin
)
SELECT f.id, f.origin, f.created_at, f.status, f.base_price, f.predicted_price, f.model_version,
       b.complete, json_extract(f.target_json, '$.anchor_verification') AS anchor_status,
       json_extract(m.metadata_json, '$.family') AS family,
       json_extract(s.payload_json, '$.inputs.anchor') AS saved_anchor,
       o.decision_key, o.price AS actual, o.publication_timestamp, o.effective_timestamp,
       o.payload_json, o.verification_status, o.source_url
FROM live f
JOIN batches b USING (run_id, origin)
JOIN models m ON m.id = f.model_version
JOIN snapshots s ON s.id = f.snapshot_id
LEFT JOIN evaluations e ON e.id = (
    SELECT MAX(id) FROM evaluations WHERE forecast_id = f.id AND kind = 'official_match'
)
LEFT JOIN outcomes o ON o.id = e.outcome_id
WHERE f.horizon = 'decision_1'
ORDER BY f.created_at, f.origin, f.id
"""


def _case(row):
    if row["verification_status"] != "document_verified":
        return None
    publication, effective = event_clocks(row)
    if not publication or not effective or not publication.after(max(stamp(row["origin"]), stamp(row["created_at"]))):
        return None
    anchor = json.loads(row["saved_anchor"] or "{}") or {}
    status = row["anchor_status"] or anchor.get("verification_status")
    if status == PROVISIONAL_PRICE:
        cohort = COHORTS[1]
    elif status in VERIFIED:
        cohort = COHORTS[0]
    else:
        cohort = COHORTS[2]
    base = row["base_price"]
    previous = anchor.get("previous_verified_price") if anchor.get("price_lbp_20l") == base else None
    last_change = 2 * base - previous if isinstance(previous, (int, float)) and 0 < previous < 2 * base else None
    return dict(cohort=cohort, decision_key=row["decision_key"],
                decision_date=publication.lower.astimezone(BEIRUT).date().isoformat(),
                issued_at=row["created_at"], forecast_id=row["id"], family=row["family"] or row["model_version"],
                anchor=base, forecast=row["predicted_price"], actual=row["actual"], no_change=base,
                last_change=last_change, source_url=row["source_url"])


def _direction(change):
    return (change > 3000) - (change < -3000)


def _metrics(cases, method):
    count = len(cases)
    return dict(method=METHODS[method], n=count,
                mae=mean(abs(r[method] - r["actual"]) for r in cases) if count else None,
                direction=mean(_direction(r[method] - r["anchor"]) == _direction(r["actual"] - r["anchor"])
                               for r in cases) if count else None)


def load_scorecard(ledger_path, protocol_path):
    protocol = json.loads(Path(protocol_path).read_text())
    start = max(stamp(protocol["prospective_start"]), stamp(protocol["sealed_at"])).isoformat()
    horizons = {f"h{i}": horizon for i, horizon in enumerate(HORIZONS)}
    query = QUERY.format(horizons=", ".join(f":{key}" for key in horizons))
    uri = Path(ledger_path).resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute(query, dict(start=start, count=len(horizons), **horizons)).fetchall()

    complete = [row for row in rows if row["complete"]]
    issued = [row for row in complete if row["status"] == "issued"]
    matched = [case for row in issued if (case := _case(row)) is not None]
    # Re-issues can share an outcome. Select by actual issuance time and a stable
    # tie-breaker, before examining any errors. Each cohort has its own sample.
    selected = {(case["cohort"], case["decision_key"]): case for case in matched}
    groups = {}
    for cohort in COHORTS:
        cases = sorted(
            (case for case in selected.values() if case["cohort"] == cohort),
            key=lambda case: (case["decision_date"], case["issued_at"], case["forecast_id"]),
            reverse=True,
        )
        paired = [case for case in cases if case["last_change"] is not None]
        groups[cohort] = dict(
            cases=cases, primary=[_metrics(cases, method) for method in ("forecast", "no_change")],
            three_way=[_metrics(paired, method) for method in METHODS],
        )
    return dict(start=start, issued=len(issued), abstained=len(complete) - len(issued),
                incomplete=len(rows) - len(complete), matched_issues=len(matched),
                settled_decisions=len({case["decision_key"] for case in matched}), groups=groups)


PERSISTENCE = 'A_no_change'
REPEAT_CHANGE = 'Z_repeat_one_change'
SCALED_CHANGE = 'Z_horizon_scaled_change'
BENCHMARKS = (PERSISTENCE, REPEAT_CHANGE, SCALED_CHANGE)
BENCHMARK_VERSION = 'last-change-2026-v1'


def benchmark_prices(anchor, previous, horizon, interval_median=None):
    """Issue three price baselines from only the inputs available at origin."""
    prices = dict.fromkeys(BENCHMARKS)
    if anchor is None or not isfinite(anchor) or anchor <= 0:
        return prices
    prices[PERSISTENCE] = anchor
    if previous is None or not isfinite(previous) or previous <= 0:
        return prices
    change = anchor - previous
    repeat = anchor + change
    prices[REPEAT_CHANGE] = repeat if repeat > 0 and isfinite(repeat) else None
    kind, steps = horizon.split('_')
    factor = int(steps)
    if kind == 'day':
        if interval_median is None or not isfinite(interval_median) or interval_median <= 0:
            return prices
        factor /= max(1, interval_median)
    scaled = anchor + factor * change
    prices[SCALED_CHANGE] = scaled if scaled > 0 and isfinite(scaled) else None
    return prices


def prospective_metrics(cases, model, deadband):
    """Metrics on the explicitly supplied cohort and model's issued subset."""
    issued = [case for case in cases if case['prices'][model] is not None]
    errors = [case['prices'][model] - case['actual'] for case in issued]
    dates = [case['day'] for case in issued]
    direction = lambda change: (change > deadband) - (change < -deadband)
    hits = sum(direction(case['prices'][model] - case['base']) == direction(case['actual'] - case['base'])
               for case in issued)
    return dict(n=len(issued), first_target=min(dates, default=None), last_target=max(dates, default=None),
                mae=mean(map(abs, errors)) if errors else None,
                rmse=sqrt(mean(e * e for e in errors)) if errors else None,
                median_absolute_error=median(map(abs, errors)) if errors else None,
                bias=mean(errors) if errors else None, direction_hits=hits,
                direction_accuracy=hits / len(issued) if issued else None)


def prospective_summary(attempts, cases, model_versions, *, evidence, horizon, deadband):
    """Coverage uses preselected attempts. Accuracy uses settled, distinct cases."""
    cohort = [case for case in cases if case['kind'] == evidence]
    case_dates = [case['day'] for case in cohort]
    models, comparisons = {}, {}
    for model, version in model_versions.items():
        issued = [attempt for attempt in attempts if attempt['prices'][model] is not None]
        models[model] = dict(model=model, model_version=version,
            attempted=len(attempts), issued=len(issued), abstained=len(attempts)-len(issued),
            coverage=len(issued)/len(attempts) if attempts else None,
            abstention_rate=1-len(issued)/len(attempts) if attempts else None,
            **prospective_metrics(cohort, model, deadband))
        if model == PERSISTENCE:
            continue
        paired = [case for case in cohort if case['prices'][model] is not None
                  and case['prices'][PERSISTENCE] is not None]
        candidate, reference = (prospective_metrics(paired, family, deadband)
                                for family in (model, PERSISTENCE))
        differences = [abs(case['prices'][model] - case['actual']) -
                       abs(case['prices'][PERSISTENCE] - case['actual']) for case in paired]
        comparisons[model] = dict(model=model, model_version=version, n=len(paired),
            reference_version=model_versions[PERSISTENCE], candidate=candidate, reference=reference,
            relative_mae_improvement=1-candidate['mae']/reference['mae'] if reference['mae'] else None,
            mean_paired_absolute_loss_difference=mean(differences) if differences else None,
            paired_absolute_loss_differences=differences)
    common = [case for case in cohort if all(case['prices'][model] is not None for model in model_versions)]
    return dict(horizon=horizon, evidence=evidence, unit='LBP/20L',
                distinct_outcomes=len(cohort), first_target=min(case_dates, default=None),
                last_target=max(case_dates, default=None), models=models, comparisons=comparisons,
                common_origins=dict(n=len(common), models={model: prospective_metrics(common, model, deadband)
                                                           for model in model_versions}))
