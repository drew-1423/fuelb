"""Measured prospective performance and operating alerts, without model promotion."""
from contextlib import closing
from datetime import datetime
from hashlib import sha256
import json
import sqlite3

import numpy as np
import pandas as pd
from bs4 import BeautifulSoup

from lebanon_fuel.dashboard.data import anchors, market_and_prices
from lebanon_fuel.domain import BEIRUT, utc_timestamp
from lebanon_fuel.market.catalog import SERIES
from lebanon_fuel.storage.baseline import BASELINE_CONFIG
from lebanon_fuel.validation.decision_tracking import protocol_start
from lebanon_fuel.validation.probabilities import DEADBAND_FIELD, finite_number, probability_sample
from .state import now


def alert(code, message, severity="warning"):
    return {"code": code, "severity": severity, "message": message}


def _decoded_json(payload):
    try:
        return json.loads(payload)
    except (TypeError, ValueError):
        return None


def _probability_rows(rows):
    for row in rows.itertuples():
        if pd.notna(row.probabilities_json):
            target = _decoded_json(row.target_json)
            # A missing key in valid metadata is legacy exact sign. Invalid metadata is unusable.
            tolerance = target.get(DEADBAND_FIELD, 0) if isinstance(target, dict) else None
            yield _decoded_json(row.probabilities_json), row.actual_change, tolerance


def _interval_nominal(payload):
    target = _decoded_json(payload)
    nominal = target.get('interval_nominal') if isinstance(target, dict) else None
    return nominal if finite_number(nominal) else None


def metric_group(rows):
    """Latest actual revisions only. All errors are forecast minus actual in LBP/20L."""
    observed = pd.to_numeric(rows.actual_change, errors='coerce').to_numpy(float, na_value=np.nan)
    prediction = pd.to_numeric(rows.predicted_change, errors='coerce').to_numpy(float, na_value=np.nan)
    points = np.isfinite(observed) & np.isfinite(prediction)
    actual, predicted = observed[points], prediction[points]
    errors = predicted - actual
    low = pd.to_numeric(rows.interval_low, errors='coerce').to_numpy(float, na_value=np.nan)
    high = pd.to_numeric(rows.interval_high, errors='coerce').to_numpy(float, na_value=np.nan)
    bounded = np.isfinite(low) & np.isfinite(high) & np.isfinite(observed)
    interval_n = int(bounded.sum())
    q, classes, excluded = probability_sample(_probability_rows(rows))
    y = classes + 1
    reliability = []
    if len(q):
        for k, label in enumerate(("decrease", "no_change", "increase")):
            for b in range(5):
                use = np.minimum((q[:, k] * 5).astype(int), 4) == b
                if use.any():
                    reliability.append(dict(event=label, bin=b, n=int(use.sum()),
                        predicted=float(q[use, k].mean()), observed=float((y[use] == k).mean())))
    ece = max((sum(r["n"] * abs(r["predicted"] - r["observed"]) for r in reliability
                   if r["event"] == label) / len(q) for label in ("decrease", "no_change", "increase")), default=None) if len(q) else None
    nominal = {_interval_nominal(t) for t in rows.loc[bounded, 'target_json']}
    return dict(n=len(rows), distinct_official_decisions=rows.decision_key.nunique(), point_n=len(errors),
        first_origin=rows.origin.min(), last_origin=rows.origin.max(),
        mae_lbp=float(np.abs(errors).mean()) if len(errors) else None,
        rmse_lbp=float(np.sqrt((errors**2).mean())) if len(errors) else None,
        bias_lbp=float(errors.mean()) if len(errors) else None,
        directional_accuracy=float((np.sign(actual) == np.sign(predicted)).mean()) if len(errors) else None,
        no_change_accuracy=float(((actual == 0) == (predicted == 0)).mean()) if len(errors) else None,
        no_change_baseline_mae_lbp=float(np.abs(actual).mean()) if len(errors) else None,
        interval_n=interval_n, interval_nominal=next(iter(nominal)) if len(nominal) == 1 else None,
        interval_coverage=float(((low[bounded] <= observed[bounded]) &
                                 (observed[bounded] <= high[bounded])).mean()) if interval_n else None,
        interval_width_lbp=float((high[bounded] - low[bounded]).mean()) if interval_n else None,
        probability_n=len(q), probability_excluded_n=sum(excluded.values()), probability_exclusion_reasons=excluded,
        brier_multiclass=float(((q - np.eye(3)[y])**2).sum(axis=1).mean()) if len(q) else None,
        maximum_class_ece=ece, probability_reliability=reliability)


def prospective_performance(path, thresholds, *, start=""):
    with closing(sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        rows = pd.read_sql_query("""
            SELECT f.*, e.actual_change, e.prediction_error, o.decision_key
            FROM forecasts f JOIN evaluations e ON e.forecast_id=f.id
            JOIN outcomes o ON o.id=e.outcome_id
            WHERE f.mode IN ('prospective','prospective_research') AND e.kind='official_match'
            AND f.origin >= ? AND f.created_at >= ?
            AND e.id=(SELECT MAX(id) FROM evaluations WHERE forecast_id=f.id AND kind='official_match')
            ORDER BY f.origin,f.id
        """, db, params=(start, start))
    groups, alerts = [], []
    for (mode, model, horizon), group in rows.groupby(["mode", "model_version", "horizon"]):
        # Monitoring decision uses one latest issuance per observed official decision,
        # not an inflated count from hourly reissues or multiple calendar endpoints.
        recent = group.drop_duplicates("decision_key", keep="last").tail(thresholds["window_outcomes"])
        metrics = metric_group(recent)
        groups.append(dict(mode=mode, model_version=model, horizon=horizon,
                           all_issuances=metric_group(group), monitoring_window=metrics))
        if metrics["distinct_official_decisions"] < thresholds["minimum_outcomes"]:
            alerts.append(alert("insufficient_outcomes", f"{model}/{horizon} has too few distinct official outcomes for monitoring conclusions."))
            continue
        reasons = []
        if metrics["point_n"]:
            if metrics["mae_lbp"] > thresholds["mae_review_lbp"]:
                reasons.append("absolute error exceeds operating limit")
            if metrics["mae_lbp"] > metrics["no_change_baseline_mae_lbp"] * 1.10:
                reasons.append("MAE exceeds the no-change baseline by more than 10%")
            if abs(metrics["bias_lbp"]) > thresholds["absolute_bias_review_lbp"]:
                reasons.append("persistent signed bias exceeds operating limit")
            if metrics["directional_accuracy"] < thresholds["direction_review_below"]:
                reasons.append("directional accuracy below review threshold")
        if metrics["interval_n"] >= thresholds["minimum_outcomes"]:
            nominal = metrics["interval_nominal"]
            if nominal is None or abs(metrics["interval_coverage"] - nominal) > thresholds["coverage_tolerance"]:
                reasons.append("interval calibration needs review")
        if metrics["probability_n"] >= thresholds["minimum_outcomes"] and metrics["maximum_class_ece"] > thresholds["probability_ece_review_above"]:
            reasons.append("direction probabilities need recalibration review")
        if reasons:
            alerts.append(alert("model_review_required", f"{model}/{horizon}: " + "; ".join(reasons)))
    return dict(evaluated_forecasts=len(rows), groups=groups, alerts=alerts,
                automatic_retraining=False, automatic_model_replacement=False)


def policy_headlines(root, db_path):
    """Inspect captured official landing-page headlines. Never infer enacted law."""
    with closing(sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)) as db:
        row = db.execute("""SELECT raw_path,retrieved_at FROM captures WHERE source_id='ministry'
            AND url='https://energyandwater.gov.lb/ar/prices' AND http_status=200 ORDER BY id DESC LIMIT 1""").fetchone()
    if not row:
        return {"status": "unavailable", "items": []}
    try:
        raw = (root / row[0]).read_bytes()
    except OSError:
        return {"status": "capture_unavailable", "items": [], "retrieved_at": row[1]}
    soup = BeautifulSoup(raw, "html.parser", from_encoding="utf-8")
    words = ("محروقات", "بنزين", "رسوم", "رسم", "ضريب", "نفط", "fuel", "tax", "gasoline")
    items = sorted({(a.get("href", ""), a.get_text(" ", strip=True)) for a in soup.select("a[href]")
                    if "/details/" in a["href"] and any(w in a.get_text(" ", strip=True).lower() for w in words)})
    return dict(status="captured_headlines_only", retrieved_at=row[1],
                items=[dict(url=u, title=t, publication_timestamp=None) for u, t in items],
                note="Changes require original-document review. This is not complete policy surveillance.")


def read_review(path):
    try:
        raw = path.read_bytes()
    except OSError:
        return {}, None
    try:
        parsed = json.loads(raw)
    except (ValueError, UnicodeError):
        parsed = None
    return parsed if isinstance(parsed, dict) else {}, sha256(raw).hexdigest()


def build(root, settings, operations, previous=None):
    cfg = settings
    db_path = root / cfg["storage"]["database"]
    at = now()
    snap = market_and_prices(root, db_path, at=at)
    limits = operations["monitoring"]
    prices = snap["prices"]
    latest, _ = anchors(prices)
    alerts = []
    conflicts = sum(r["verification_status"] == "conflict" for r in prices)
    quality = dict(conflict_dates=conflicts, missing_publication_clocks=snap["missing_clocks"][0],
                   missing_effective_dates=snap["missing_clocks"][1], candidate_dates=len(prices),
                   suspicious_dates=sum(any("suspicious" in i for i in r["issues"]) for r in prices))
    if conflicts:
        alerts.append(alert("conflicting_prices", f"{conflicts} source dates remain quarantined for conflicting prices."))
    if previous:
        if conflicts > previous.get("data_quality", {}).get("conflict_dates", 0):
            alerts.append(alert("quality_deterioration", "The number of unresolved source conflicts increased."))
    try:
        age = (at.astimezone(BEIRUT).date() - datetime.fromisoformat(latest["source_date"]).date()).days
    except (TypeError, KeyError, ValueError):
        age = None
    if age is None or not 0 <= age <= limits["verified_anchor_maximum_age_days"]:
        alerts.append(alert("stale_verified_anchor", "The latest corroborated price is too old for a current-price assumption."))
    for row in snap["runs"].itertuples():
        if row.status != "success":
            alerts.append(alert("source_failure", f"{row.source_id}: last collection is {row.status}."))
    for sid, row in snap["market"]["series"].items():
        if row["status"] != "available":
            alerts.append(alert("market_unavailable", f"{SERIES[sid].title}: {row['status']}."))
        if abs(row.get("return_7_calendar_days") or 0) >= limits["weekly_market_move_review"]:
            alerts.append(alert("unusual_market_move", f"{sid}: absolute seven-day move exceeds the configured review threshold."))
    policy_path = root / "config/policy_review.json"
    policy, policy_hash = read_review(policy_path)
    if policy_hash and not policy:
        alerts.append(alert("policy_review_unreadable", "The policy review is empty or is not a valid JSON object."))
    try:
        reviewed = datetime.fromisoformat(utc_timestamp(policy.get("reviewed_at")))
    except ValueError:
        reviewed = None
    valid_review = (reviewed is not None and reviewed <= at and
                    (at - reviewed).days <= limits["policy_review_maximum_age_days"] and
                    policy.get("status") == "reviewed" and policy.get("reviewer") and policy.get("evidence_urls"))
    if not valid_review:
        alerts.append(alert("policy_review_required", "Current pricing policy needs a dated, evidence-backed human review."))
    if previous and previous.get("policy_review_sha256") != policy_hash:
        alerts.append(alert("policy_parameters_changed", "The policy review file changed. Revalidation is required before issuance."))
    headlines = policy_headlines(root, db_path)
    if headlines["status"] == "capture_unavailable":
        alerts.append(alert("policy_capture_unavailable", "The saved Ministry policy capture could not be read."))
    previous_urls = {item["url"] for item in (previous or {}).get("policy_headlines", {}).get("items", [])}
    if previous and any(item["url"] not in previous_urls for item in headlines["items"]):
        alerts.append(alert("new_policy_headline", "New fuel/tax headlines appeared on the captured ministry page. Review the original instruments."))
    start = protocol_start(root) if (root / BASELINE_CONFIG).is_file() else ""
    performance = prospective_performance(root / cfg["validation"]["forecast_ledger"], limits, start=start)
    alerts.extend(performance["alerts"])
    if performance["evaluated_forecasts"] == 0:
        alerts.append(alert("no_prospective_accuracy", "No numerical prospective forecasts have verified settled outcomes. Live accuracy is unavailable."))
    decision, _ = read_review(root / cfg["validation"]["decision_file"])
    if not decision:
        alerts.append(alert("validation_decision_unavailable", "The validation decision is missing or unreadable."))
    approved = decision.get("production_approved") is True
    if not approved:
        alerts.append(alert("production_withheld", "Part 6 rejects production approval for all selected horizons."))
    return dict(generated_at=at.isoformat(), data_quality=quality, alerts=alerts,
                latest_verified_record=latest, market=snap["market"], performance=performance,
                policy_review_sha256=policy_hash, policy_review=policy, policy_headlines=headlines,
                production_approved=approved,
                thresholds=limits, threshold_status="operating_review_rules_not_statistical_certification")
