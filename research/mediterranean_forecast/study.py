"""Read-only Mediterranean feature diagnostics on an isolated research runner."""
from __future__ import annotations

import csv
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
import json
from math import log
from pathlib import Path
import sqlite3

import numpy as np

FOB = "CS-MED-MOG10"
CIF = "CS-MED-MOG10-CIF"
SERIES = (FOB, CIF)
NYH = "nyh_gasoline"
BRENT = "brent_spot"
WINDOWS = (5, 10, 15, 20)
BASELINES = ("G_hybrid", "A_no_change", "Z_repeat_one_change", "Z_horizon_scaled_change", "R_simple_ridge")
CANDIDATES = ("cif_replace_nyh_5", "fob_replace_nyh_5", "cif_5_mean_change_15")
MIN_DIAGNOSTIC = 12


def timestamp(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError("An observation or decision has no timezone")
    return at


def feed_rows(path):
    result = {series: {} for series in SERIES}
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != ["series", "unit", "date", "price"]:
            raise ValueError("Unexpected CSV columns")
        for row in reader:
            series, day = row["series"], date.fromisoformat(row["date"])
            value = Decimal(row["price"])
            if (series not in SERIES or row["unit"].casefold() != "usd/mt" or not value.is_finite()
                    or value <= 0 or day.isoformat() != row["date"] or day in result[series]):
                raise ValueError("Invalid or duplicate CSV observation")
            result[series][day] = value
    if not all(result.values()):
        raise ValueError("Both benchmarks are required")
    return result


def vintages(events, *, cutoff=None):
    """Use retrieval time, including a verified probe, as the earliest safe clock."""
    values = {series: {} for series in SERIES}
    first_seen = {}
    revisions = Counter()
    for at, rows in sorted(events, key=lambda item: item[0]):
        if cutoff is not None and at >= cutoff:
            break
        for series, day, value in rows:
            if value is None:
                continue
            day, value = date.fromisoformat(day), Decimal(value)
            previous = values[series].get(day)
            if previous is not None and previous != value:
                revisions[series] += 1
            first_seen.setdefault((series, day), at)
            values[series][day] = value
    return values, first_seen, revisions


def diagnostics_at(day, med, spot):
    """Date-only retrospective. Uses prior joint assessment dates and no forward fill."""
    common = sorted(d for d in set(med[FOB]) & set(med[CIF]) if d < day)
    if not common or (day - common[-1]).days > 7:
        return {}
    features = {}
    for series, alias in ((FOB, "fob"), (CIF, "cif")):
        vals = [float(med[series][d]) for d in common]
        features[alias] = vals[-1]
        for sessions in (1, 5):
            if len(vals) > sessions:
                features[f"{alias}_r{sessions}"] = log(vals[-1] / vals[-1 - sessions])
        for width in WINDOWS:
            if len(vals) >= width:
                avg = sum(vals[-width:]) / width
                features[f"{alias}_mean{width}"] = avg
                if len(vals) >= width + 5:
                    previous = sum(vals[-width - 5:-5]) / width
                    features[f"{alias}_mean{width}_r5"] = log(avg / previous)
    features["cif_fob"] = features["cif"] - features["fob"]
    if len(common) > 5:
        for series in (NYH, BRENT):
            now, prior = common[-1], common[-6]
            if now in spot[series] and prior in spot[series]:
                features[f"{series}_r5"] = log(spot[series][now] / spot[series][prior])
                for alias in ("fob", "cif"):
                    features[f"{alias}_minus_{series}_r5"] = (
                        features[f"{alias}_r5"] - features[f"{series}_r5"]
                    )
    return features


def association(rows, feature, target, controls=(), minimum=MIN_DIAGNOSTIC):
    """Pearson correlation after an in-sample projection, strictly descriptive."""
    names = [feature, target, *controls]
    matrix = np.asarray([[row[name] for name in names] for row in rows if all(name in row for name in names)])
    result = {"n": len(matrix), "correlation": None, "signal_variance_share_after_controls": None}
    if len(matrix) < minimum:
        return result
    projected = matrix[:, :2] - matrix[:, :2].mean(axis=0)
    original_norm = np.linalg.norm(projected, axis=0)
    if controls:
        predictors = np.column_stack((np.ones(len(matrix)), matrix[:, 2:]))
        coef, _, rank, _ = np.linalg.lstsq(predictors, projected, rcond=None)
        if rank < predictors.shape[1]:
            return result
        projected -= predictors @ coef
    norm = np.linalg.norm(projected, axis=0)
    if (norm > 1e-10).all():
        result["correlation"] = round(float((projected[:, 0] @ projected[:, 1]) / np.prod(norm)), 6)
        result["signal_variance_share_after_controls"] = round(float((norm[0] / original_norm[0]) ** 2), 6)
    return result


def read_db(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return closing(db)


def run(private_root, public_root, database_root, observed):
    from lebanon_fuel.domain import VERIFIED
    from lebanon_fuel.validation.live_score import protocol, record_supported, report, update_records

    csv_path = private_root / "exports/commodityscope_observations.csv"
    med = feed_rows(csv_path)
    latest, first_seen, revisions = vintages(observed)
    if any(latest[s].get(d) != value for s in SERIES for d, value in med[s].items()):
        raise ValueError("Pinned CSV and captured latest prices disagree")
    quality = {}
    for series, dates in med.items():
        first, last = min(dates), max(dates)
        weekdays = [first + timedelta(days=i) for i in range((last-first).days+1)
                    if (first + timedelta(days=i)).weekday() < 5]
        quality[series] = dict(rows=len(dates), earliest=first.isoformat(), latest=last.isoformat(),
                               missing_weekdays=[day.isoformat() for day in weekdays if day not in dates],
                               recorded_revisions=revisions[series],
                               first_receipt=min(first_seen[series, day] for day in dates).isoformat(),
                               original_publication_timestamps=0)
    earliest = min(first_seen.values())
    frozen_check = json.loads((public_root / "reports/operations/current_forecast_check.json").read_bytes())
    manifest = json.loads((public_root / "reports/operations/published_storage.json").read_bytes())
    with read_db(database_root / "data/lebanon_fuel.sqlite") as db:
        spot = {series: {} for series in (NYH, BRENT)}
        for row in db.execute("""SELECT series_id, observation_date, unit, value FROM market_observations
                              WHERE series_id IN (?, ?) AND valid = 1 AND value > 0
                                AND observation_date >= ? AND observation_date <= ? ORDER BY id""",
                              (NYH, BRENT, min(min(d) for d in med.values()).isoformat(),
                               max(max(d) for d in med.values()).isoformat())):
            if row["unit"] != "USD/bbl":
                raise ValueError("Unexpected spot normalization")
            spot[row["series_id"]][date.fromisoformat(row["observation_date"])] = row["value"]
        records = update_records([
            dict(json.loads(row["payload_json"]), source_date=row["source_date"], revision_id=row["id"])
            for row in db.execute("SELECT id, source_date, payload_json FROM current_decisions ORDER BY source_date")
        ])
    ledger = database_root / "data/forecast_ledger.sqlite"
    with read_db(ledger) as db:
        batches = db.execute("""SELECT origin, created_at FROM forecasts WHERE horizon = 'decision_1'
                                AND mode IN ('prospective', 'prospective_research') AND status = 'issued'""").fetchall()
    after_receipt = [row for row in batches if timestamp(row["origin"]) > earliest
                     and timestamp(row["created_at"]) > earliest]
    as_of = timestamp(manifest["created_at"])
    with read_db(ledger) as db:
        scorecard = report(db, protocol(public_root, as_of), as_of)
    matched_after_receipt = {
        case["outcome_id"] for case in scorecard["entries"]
        if case["evidence"] == "official_match" and case["status"] == "matched"
        and timestamp(case["issued_at"]) > earliest
    }
    common_dates = sorted(set(med[FOB]) & set(med[CIF]))
    # Use the day after each date only to label a descriptive market-to-market comparison.
    market_rows = [diagnostics_at(day + timedelta(days=1), med, spot) for day in common_dates]
    diagnostic_rows = []
    for previous, anchor, target in zip(records, records[1:], records[2:]):
        if (not record_supported(previous) or not record_supported(anchor)
                or target.get("verification_status") not in VERIFIED
                or any(not r.get("price_lbp_20l") for r in (previous, anchor, target))):
            continue
        day = date.fromisoformat(anchor["source_date"])
        if not common_dates[0] <= day <= common_dates[-1]:
            continue
        values = diagnostics_at(day, med, spot)
        if not values:
            continue
        values.update(actual_change=target["price_lbp_20l"] - anchor["price_lbp_20l"],
                      last_change=anchor["price_lbp_20l"] - previous["price_lbp_20l"])
        diagnostic_rows.append(values)

    controls = (f"{NYH}_r5", f"{BRENT}_r5")
    market_info = {
        "fob_cif_levels": association(market_rows, "fob", "cif"),
        "fob_cif_daily_changes": association(market_rows, "fob_r1", "cif_r1"),
        "fob_cif_weekly_changes": association(market_rows, "fob_r5", "cif_r5"),
        "cif_vs_nyh_weekly": association(market_rows, "cif_r5", controls[0]),
        "cif_vs_brent_weekly": association(market_rows, "cif_r5", controls[1]),
        "cif_weekly_net_of_nyh_brent": association(market_rows, "cif_r5", "fob_r5", controls),
        "spread_range": [min(row["cif_fob"] for row in market_rows), max(row["cif_fob"] for row in market_rows)],
    }
    features = sorted({feature for row in market_rows for feature in row}
                      - {*controls, "fob", "cif"})
    retail_info = {feature: association(diagnostic_rows, feature, "actual_change", (*controls, "last_change"))
                   for feature in features}
    # Strict paired metrics are deliberately null until a registered candidate has
    # settled on the same certified decisions as all four reference families.
    score_columns = ("mae", "rmse", "bias", "direction_accuracy", "paired_coverage",
                     "p90_abs_error", "interval_coverage", "forecast_stability", "block_ci", "p_value")
    return {
        "csv_sha256": sha256(csv_path.read_bytes()).hexdigest(),
        "publication": manifest["tag"], "last_published_origin": frozen_check["origin"],
        "market_freshness_at_receipt_days": {
            series: (first_seen[series, max(med[series])].date() - max(med[series])).days for series in SERIES
        },
        "quality": quality, "same_date_pairs": len(common_dates),
        "archive_diagnostics": {"market": market_info, "retail_eligible_origins": len(diagnostic_rows),
                                "retail_partial_associations": retail_info,
                                "interpretation": "Latest vintage by assessment date. No forecast inference."},
        "prospective": {
            "recorded_decision_1_issuances_after_first_receipt": len(after_receipt),
            "certified_comparator_decisions_after_first_receipt": len(matched_after_receipt),
            "paired_candidate_outcomes": 0,
            "performance": {name: dict.fromkeys(score_columns) for name in (*BASELINES, *CANDIDATES)},
            "candidate_registered": False,
        },
    }
