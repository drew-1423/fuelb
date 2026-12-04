"""Research replay of Lebanese next price decisions. No production writers."""
from __future__ import annotations

from bisect import bisect_left
from collections import Counter
from contextlib import closing
import csv
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from math import isfinite
from pathlib import Path
import sqlite3
from zipfile import ZipFile

import numpy as np
from sklearn.linear_model import Ridge
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from lebanon_fuel.domain import BEIRUT, beirut_wall_time
from lebanon_fuel.forecasting.data import MarketFeatures, features_at, known_at
from lebanon_fuel.forecasting.live import model_prediction
from lebanon_fuel.forecasting.pipeline import load_bundle
from lebanon_fuel.market.store import MarketStore
from lebanon_fuel.validation.live_score import protocol, record_supported, report, update_records
from lebanon_fuel.validation.scorecard import benchmark_prices

FOB, CIF = "CS-MED-MOG10", "CS-MED-MOG10-CIF"
SERIES = (FOB, CIF)
CONTROLS = ("G_hybrid", "A_no_change", "Z_repeat_one_change", "Z_horizon_scaled_change", "R_simple_ridge")
WINDOWS = (5, 10, 15, 20)
FIXED = tuple(f"cif_{w}" for w in WINDOWS) + ("fob_5", "cif_accumulated", "hybrid_med_basis", "hybrid_same_window_basis")
REFITS = ("legacy_distributed", "legacy_no_momentum", "legacy_recent_regime",
          "med_direct_ridge", "med_import_cost_ridge", "med_distributed_ridge")
MIN_TRAIN = 24
FISCAL_SPLIT = date(2026, 2, 17)
SEAL_SHA = "8d39be9096f30d4b07f2b404348a141d316cd33b07c149e7c98600760888f6e9"
FEATURES = ("x_nyh_gasoline_return5", "x_brent_spot_return5", "x_nyh_gasoline_return7",
            "x_structural_delta_lbp_20l", "x_domestic_change_lag1")
ARCHITECTURES = {
    "legacy_distributed": FEATURES,
    "legacy_no_momentum": FEATURES[:-1],
    "legacy_recent_regime": FEATURES,
    "med_direct_ridge": ("cif_return5",),
    "med_import_cost_ridge": ("cif_5",),
    "med_distributed_ridge": ("cif_5", "cif_15", "cif_minus_nyh_return", "x_domestic_change_lag1"),
}


def read_db(path):
    db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return closing(db)


def parse_time(value):
    at = datetime.fromisoformat(value)
    if at.utcoffset() is None:
        raise ValueError("Timestamps must supply a timezone")
    return at


def finite(value):
    return value is not None and isfinite(value)


def latest_vintage_csv(path):
    """Only descriptive date alignment unless a distinct receipt ledger supplies evidence."""
    data = {s: {} for s in SERIES}
    with path.open(newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)
        if reader.fieldnames != ["series", "unit", "date", "price"]:
            raise ValueError("Expected series,unit,date,price CSV")
        for row in reader:
            symbol, day = row["series"], date.fromisoformat(row["date"])
            val = float(row["price"])
            if (symbol not in data or row["unit"].strip().lower() != "usd/mt"
                    or day.isoformat() != row["date"] or not finite(val) or val <= 0
                    or day in data[symbol] or None in row):
                raise ValueError("Invalid or duplicate Mediterranean observation")
            data[symbol][day] = val
    if not all(data.values()):
        raise ValueError("Both Mediterranean series are required")
    return data


def observed_window(series, at, count, extra_days=0):
    """Research policy: d + 1 at 00:00 UTC; plus an explicit latency stress."""
    days = sorted(series)
    assumed = [datetime.combine(day + timedelta(days=1 + extra_days), time(), timezone.utc)
               for day in days]
    end = bisect_left(assumed, at)
    if end < count:
        return None
    chosen = days[end-count:end]
    if ((at.date() - chosen[-1]).days > 7 or
            any((b-a).days > 7 for a, b in zip(chosen, chosen[1:]))):
        return None
    return np.asarray([series[day] for day in chosen])


def med_features(med, at, anchor_clock, previous_gap, extra_days, density=0.755, fx=89700, vat=1.11):
    result = {}
    conversion = density * 20 / 1000 * fx * vat
    for symbol, label, windows in ((CIF, "cif", WINDOWS), (FOB, "fob", (5,))):
        for window in windows:
            current = observed_window(med[symbol], at, window, extra_days)
            prior = observed_window(med[symbol], anchor_clock, window, extra_days)
            if current is not None and prior is not None:
                result[f"{label}_{window}"] = float((current.mean() - prior.mean()) * conversion)
    now = observed_window(med[CIF], at, 6, extra_days)
    if now is not None:
        result["cif_return5"] = float(now[-1] / now[0] - 1)
    previous = observed_window(med[CIF], anchor_clock - timedelta(days=min(previous_gap, 7)), 5, extra_days)
    current = observed_window(med[CIF], at, 5, extra_days)
    if current is not None and previous is not None:
        result["cif_accumulated"] = float((current.mean() - previous.mean()) * conversion)
    return result


def matched_basis(med, nyh, at, anchor_clock, extra_days):
    """Compare physical cost differences on the exact same available dates."""
    sessions = [
        (date.fromisoformat(row["observation_date"]), float(row["value"]), parse_time(row["available_at"]))
        for row in nyh if finite(row["value"]) and date.fromisoformat(row["observation_date"]) in med[CIF]
    ]

    def cost_basis(cutoff):
        chosen = [(day, value) for day, value, available in sessions
                  if max(available, datetime.combine(day + timedelta(days=1 + extra_days),
                                                    time(), timezone.utc)) < cutoff][-5:]
        if len(chosen) != 5 or (cutoff.date()-chosen[-1][0]).days > 7:
            return None
        if any((b[0]-a[0]).days > 7 for a, b in zip(chosen, chosen[1:])):
            return None
        # Both terms convert to LBP/20 L under one FX and VAT assumption.
        return 89700 * 1.11 * 20 * float(np.mean([
            med[CIF][day] * .755 / 1000 - value / 158.987294928 for day, value in chosen
        ]))

    current, prior = cost_basis(at), cost_basis(anchor_clock)
    return None if current is None or prior is None else current - prior


def supported(row, mode, strict_status):
    status = row.get("verification_status")
    if mode == "legacy":
        return record_supported(row) if not strict_status else status in {"document_verified", "archive_corroborated"}
    if status in {"document_verified", "archive_corroborated", "government_archive"}:
        return True
    return record_supported(row) if mode == "supplier_sensitivity" or not strict_status else False


def cases(records, mode, maximum_gap, start, end, origin_time):
    """Keep barriers in the source sequence. An archive row is never an official clock."""
    gates = Counter()
    result = []
    for i in range(1, len(records)-1):
        previous, anchor, target = records[i-1:i+2]
        previous_day, day, target_day = (date.fromisoformat(r["source_date"]) for r in (previous, anchor, target))
        if not start <= day <= end:
            continue
        gates["inside_window"] += 1
        p, a, t = (r.get("price_lbp_20l") for r in (previous, anchor, target))
        for role, row, value in (("previous", previous, p), ("anchor", anchor, a), ("target", target, t)):
            if not finite(value) or value <= 0 or not supported(row, mode, role == "target"):
                gates[f"{role}_excluded:{row.get('verification_status')}"] += 1
                break
        else:
            gap, horizon = (day-previous_day).days, (target_day-day).days
            if not (0 < gap <= maximum_gap and 0 < horizon <= maximum_gap):
                gates["gap_exceeds_protocol"] += 1
                continue
            origin = beirut_wall_time(day + timedelta(days=1), origin_time)
            maturity = known_at(target)
            if maturity <= origin:
                raise ValueError("Research label must mature after its origin")
            result.append(dict(index=i, origin=origin, maturity=maturity, day=day, target_day=target_day,
                               base=a, previous=p, actual=t-a, previous_gap=gap,
                               target_status=target["verification_status"]))
            gates["admitted"] += 1
    return result, gates


def fit_changes(train, test, kind):
    columns = ARCHITECTURES[kind]
    # The legacy momentum ablation shares exactly the full legacy training support.
    coverage_columns = FEATURES if kind.startswith("legacy") else columns
    matured = [row for row in train if row["maturity"] < test["origin"]
               and all(finite(row.get(k)) for k in coverage_columns)
               and (kind != "legacy_recent_regime" or
                    (row["target_day"] < FISCAL_SPLIT) == (test["day"] < FISCAL_SPLIT))]
    if len(matured) < MIN_TRAIN or not all(finite(test.get(k)) for k in coverage_columns):
        return None
    model = make_pipeline(StandardScaler(), Ridge(alpha=10))
    model.fit([[row[k] for k in columns] for row in matured], [row["actual"] for row in matured])
    return float(model.predict([[test[k] for k in columns]])[0])


def metrics(rows, name):
    if not rows:
        return {"n": 0, "mae": None, "rmse": None, "bias": None, "direction": None, "p90": None,
                "median_origin_to_origin_change": None}
    preds = np.asarray([row["predictions"][name] for row in rows])
    actual = np.asarray([row["actual"] for row in rows])
    error = preds - actual
    direction = lambda v: (v > 3000).astype(int) - (v < -3000).astype(int)
    return dict(n=len(rows), mae=float(np.mean(abs(error))), rmse=float(np.sqrt(np.mean(error**2))),
                bias=float(np.mean(error)), direction=float(np.mean(direction(preds) == direction(actual))),
                p90=float(np.quantile(abs(error), .9)),
                median_origin_to_origin_change=float(np.median(abs(np.diff(preds)))) if len(rows)>1 else None)


def block_result(rows, name, baseline, days):
    """Pairs are resampled as entire fixed calendar blocks, ignoring empty blocks."""
    if not rows:
        return {"blocks": 0, "lower": None, "upper": None}
    first = rows[0]["target_day"]
    groups = {}
    for row in rows:
        group = (row["target_day"] - first).days // days
        a = abs(row["predictions"][name] - row["actual"])
        b = abs(row["predictions"][baseline] - row["actual"])
        groups.setdefault(group, []).append((b-a, b))
    result = {"blocks": len(groups), "lower": None, "upper": None}
    if len(groups) < 5 or len(rows) < 20:
        return result
    blocks = np.asarray([np.asarray(pairs).sum(axis=0) for pairs in groups.values()])
    rng = np.random.default_rng(20261203)
    samples = blocks[rng.integers(0, len(blocks), size=(20000, len(blocks)))].sum(axis=1)
    legal = samples[:, 1] > 0
    if legal.sum() < 19000:
        return result
    # Familywise sensitivity across candidates, comparators, block widths and latency regimes.
    alpha = .05 / ((len(FIXED) + len(REFITS)) * 2 * 2 * 2)
    bounds = np.quantile(samples[legal, 0]/samples[legal, 1], [alpha/2, 1-alpha/2])
    return dict(result, lower=float(bounds[0]), upper=float(bounds[1]))


def paired(rows):
    result = {}
    for name in (*FIXED, *REFITS):
        matched = [row for row in rows if all(finite(row["predictions"].get(m)) for m in (*CONTROLS, name))]
        result[name] = dict(paired={m: metrics(matched, m) for m in (*CONTROLS, name)},
                            opportunities=len(rows), blocks={base: {str(d): block_result(matched, name, base, d)
                                                                   for d in (28, 56)}
                                                             for base in ("G_hybrid", "A_no_change")})
    return result


def evaluate(records, archive, training, med, market, cfg, bundle, seal, lag):
    results = []
    train = []
    archive_origins = {row["origin"] for row in archive}
    for row in training:
        origin = row["origin"]
        prefix = records[:row["index"]+1]
        point = features_at(prefix, len(prefix)-1, origin, market, cfg)
        if point is None:
            continue
        anchor_clock = beirut_wall_time(row["day"], origin.timetz().replace(tzinfo=None))
        med_values = med_features(med, origin, anchor_clock, row["previous_gap"], lag)
        if finite(point.get("x_nyh_gasoline_return5")) and "cif_return5" in med_values:
            med_values["cif_minus_nyh_return"] = med_values["cif_return5"] - point["x_nyh_gasoline_return5"]
        case = dict(row, **{key: point.get(key) for key in {*FEATURES, *seal["features"]}}, **med_values)
        if origin in archive_origins:
            import pandas as pd
            base = row["base"]
            predictions = {name: None if price is None else price-base
                           for name, price in benchmark_prices(base, row["previous"], "decision_1").items()}
            predictions["G_hybrid"] = (
                model_prediction(bundle, "G_hybrid", pd.DataFrame([point]))
                if parse_time(bundle["fit_cutoff"]) < origin
                and all(finite(point.get(key)) for key in ("x_structural_delta_lbp_20l", "x_domestic_change_lag1"))
                else None
            )
            predictions["R_simple_ridge"] = (
                seal["intercept"] + sum(point[key]*coef for key, coef in zip(seal["features"], seal["coefficients"], strict=True))
                if all(finite(point.get(key)) for key in seal["features"])
                else None
            )
            predictions.update({key: med_values.get(key) for key in FIXED if key != "hybrid_med_basis"})
            if finite(predictions.get("cif_5")) and finite(predictions["G_hybrid"]):
                predictions["hybrid_med_basis"] = predictions["G_hybrid"] + .5 * (
                    predictions["cif_5"] - point["x_structural_delta_lbp_20l"]
                )
            aligned_basis = matched_basis(med, market.histories.get("nyh_gasoline", ()),
                                           origin, anchor_clock, lag)
            if aligned_basis is not None and finite(predictions["G_hybrid"]):
                predictions["hybrid_same_window_basis"] = predictions["G_hybrid"] + .5 * aligned_basis
            predictions.update({name: fit_changes(train, case, name) for name in REFITS})
            for key, prediction in predictions.items():
                if prediction is not None and (not finite(prediction) or base + prediction <= 0):
                    predictions[key] = None
            results.append(dict(case, predictions=predictions))
        train.append(case)
    return results


def consecutive_sensitivity(records):
    """Remove corroborated supplementary repeats even after a dated government record."""
    result = []
    for row in records:
        previous = result[-1] if result else None
        if (row.get("verification_status") == "supplementary_observed" and previous
                and supported(previous, "archive", False)
                and row.get("price_lbp_20l") == previous.get("price_lbp_20l")
                and (previous.get("price_lbp_20l") or 0) > 0):
            continue
        result.append(row)
    return result


def inventory(db):
    return dict(
        retail={row["status"]: dict(n=row["n"], first=row["first"], last=row["last"], clocks=row["clocks"])
                for row in db.execute("""SELECT verification_status status, COUNT(*) n, MIN(source_date) first,
                                      MAX(source_date) last, COUNT(publication_timestamp) clocks
                                      FROM price_history GROUP BY verification_status""")},
        market={row["series_id"]: dict(n=row["n"], first=row["first"], last=row["last"],
                                        original_vintages=row["vintages"])
                for row in db.execute("""SELECT series_id, COUNT(DISTINCT observation_date) n,
                                      MIN(observation_date) first, MAX(observation_date) last,
                                      COUNT(vintage_timestamp) vintages FROM market_observations WHERE valid=1
                                      GROUP BY series_id""")},
    )


def release_lag_sensitivity(base, delayed, methods):
    by_date = {row["target_day"]: row for row in delayed}
    result = {}
    for name in methods:
        early = [row for row in base if row["target_day"] in by_date
                 and all(finite(row["predictions"].get(m)) and
                         finite(by_date[row["target_day"]]["predictions"].get(m))
                         for m in (*CONTROLS, name))]
        late = [by_date[row["target_day"]] for row in early]
        result[name] = dict(base={m: metrics(early, m) for m in (*CONTROLS, name)},
                            delayed={m: metrics(late, m) for m in (*CONTROLS, name)})
    return result


def run(public_root, database_root, csv_path, first_receipt):
    cfg = json.loads((public_root / "config/forecasting_research.json").read_text())
    gov = set(cfg["target_statuses"])
    if "government_archive" not in gov:
        raise ValueError("Pinned archive eligibility policy changed")
    cfg["target_statuses"] = sorted(gov | {"provisional_corroborated"})
    date_start = date.fromisoformat(cfg["regimes"][1]["start"])
    domestic_origin = time.fromisoformat(cfg["origin_local_time"])
    policy = json.loads((public_root / "config/live_forecasting.json").read_text())
    model = next(c for c in policy["quantitative_candidates"] if
                 c["family"] == policy["pinned_family"] == "G_hybrid" and c["horizon"] == "decision_1")
    bundle = load_bundle(public_root / model["path"], expected_sha256=model["artifact_sha256"])
    with ZipFile(public_root / "research/prospective_shadow/seed.zip") as archive:
        seal_raw = archive.read("experiment.json")
    if sha256(seal_raw).hexdigest() != SEAL_SHA:
        raise ValueError("Unexpected sealed Ridge receipt")
    experiment = json.loads(seal_raw)
    if experiment["hybrid"]["artifact_sha256"] != model["artifact_sha256"]:
        raise ValueError("Shadow seal and current Hybrid pins differ")
    sealed_ridge = experiment["ridge"]
    med = latest_vintage_csv(csv_path)
    overlap = set(med[FOB]) & set(med[CIF])
    start, end = min(overlap), max(overlap)
    with read_db(database_root / "data/lebanon_fuel.sqlite") as db:
        source_inventory = inventory(db)
        record_rows = [
            dict(json.loads(row["payload_json"]), source_date=row["source_date"], revision_id=row["id"])
            for row in db.execute("SELECT id,source_date,payload_json FROM current_decisions ORDER BY source_date")
        ]
        market_store = MarketStore.__new__(MarketStore)
        market_store.db = db
        market = MarketFeatures(market_store, cfg)
    original = update_records(record_rows)
    records = consecutive_sensitivity(original)
    gap = cfg["maximum_gap_days"]
    _, legacy = cases(original, "legacy", gap, start, end, domestic_origin)
    archive, gov_gates = cases(records, "archive", gap, start, end, domestic_origin)
    inclusive, inclusive_gates = cases(records, "supplier_sensitivity", gap, start, end, domestic_origin)
    all_research, _ = cases(records, "archive", gap, date_start, end, domestic_origin)
    # Use exactly the same domestic archive and frozen reference features for both
    # Mediterranean latency scenarios. The supplier expansion is descriptive only.
    standard = evaluate(records, archive, all_research, med, market, cfg, bundle, sealed_ridge, 0)
    delayed = evaluate(records, archive, all_research, med, market, cfg, bundle, sealed_ridge, 2)
    # A fair momentum ablation uses the same paired support and common training screen.
    momentum = [row for row in standard if all(finite(row["predictions"].get(name))
                                          for name in ("legacy_distributed", "legacy_no_momentum"))]
    manifest = json.loads((public_root / "reports/operations/published_storage.json").read_bytes())
    cutoff = parse_time(manifest["created_at"])
    strict = []
    with read_db(database_root / "data/forecast_ledger.sqlite") as db:
        if first_receipt is not None and first_receipt < cutoff:
            score = report(db, protocol(public_root, cutoff), cutoff)
            strict = [entry for entry in score["entries"] if parse_time(entry["issued_at"]) > first_receipt]
        issued_after = sum(
            first_receipt is not None and first_receipt < parse_time(row["origin"])
            and first_receipt < parse_time(row["created_at"]) <= cutoff
            for row in db.execute("""SELECT origin,created_at FROM forecasts WHERE horizon='decision_1'
                                  AND mode IN ('prospective','prospective_research') AND status='issued'""")
        )
    market_data = {
        symbol: dict(n=len(days), start=min(days).isoformat(), end=max(days).isoformat())
        for symbol, days in med.items()
    }
    return dict(
        publication=manifest["tag"], source_inventory=source_inventory,
        csv_sha256=sha256(csv_path.read_bytes()).hexdigest(), mediterranean=market_data,
        primary_gates=dict(legacy=dict(legacy), archive=dict(gov_gates), supplier=dict(inclusive_gates),
                           paired_date_window=len(overlap),
                           supplier_target_count=sum(r["target_status"] == "provisional_corroborated" for r in inclusive),
                           regime_archive_labels=len(all_research), repeat_rows_removed=len(original)-len(records)),
        retrospective=dict(rows=len(standard), delayed_rows=len(delayed), standard=paired(standard),
                           delayed=paired(delayed), matched_release_sensitivity=release_lag_sensitivity(standard, delayed, FIXED),
                           domestic_momentum={name: metrics(momentum, name)
                                              for name in ("legacy_distributed", "legacy_no_momentum")},
                           med_training_ceiling=max(sum(r["maturity"] < t["origin"] and r["day"] >= start
                                                        for r in all_research) for t in archive) if archive else 0,
                           per_origin=[dict(origin=row["origin"].isoformat(), outcome=row["target_day"].isoformat(),
                                            status=row["target_status"], actual_change=row["actual"],
                                            predictions=row["predictions"]) for row in standard],
                           error_correction="withheld: short single-regime Mediterranean levels without cointegration evidence"),
        prospective=dict(first_receipt=first_receipt.isoformat() if first_receipt else None,
                         issuance_count_after_receipt=issued_after,
                         verified_matches=sum(e["status"]=="matched" and e["evidence"]=="official_match" for e in strict),
                         certified_candidate_pairs=0, registered=[]),
        frozen=dict(hybrid_bundle=model["artifact_sha256"], ridge_seal=SEAL_SHA),
    )
