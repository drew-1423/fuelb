"""Prospective score selection from immutable issuance rows, independent of outcomes."""
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
import json
import math
from statistics import mean

from lebanon_fuel.domain import BEIRUT, PROVISIONAL_PRICE, VERIFIED, supplier_agreement, beirut_wall_time
from .decision_events import event_clocks, stamp
from .scorecard import BENCHMARKS, BENCHMARK_VERSION, benchmark_prices, prospective_summary

VERSION = "2026-live-score-v4"


def protocol(root, at=None):
    if at is not None:
        path = root / "config/live_score_v4.json"
        if path.is_file():
            policy = json.loads(path.read_text())
            if (at if isinstance(at, datetime) else stamp(at)) >= stamp(policy["starts_at"]):
                return policy
    path = root / "config/live_score_v3.json"
    return json.loads(path.read_text()) if path.is_file() else None


def record_supported(record):
    status = record.get("verification_status")
    return status in VERIFIED or (status == PROVISIONAL_PRICE and supplier_agreement(
        source["id"] for source in record.get("corroborating_sources", ())))


def update_records(records):
    """Drop only repeated supplementary quotes after an eligible price."""
    result = []
    for row in records:
        previous = result[-1] if result else None
        if (row.get("verification_status") == "supplementary_observed" and previous
                and record_supported(previous) and (previous.get("price_lbp_20l") or 0) > 0
                and previous["price_lbp_20l"] == row.get("price_lbp_20l")):
            continue
        result.append(row)
    return result


def previous_update(records, anchor):
    """Use the adjacent eligible update. An unsupported record remains a barrier."""
    last = update_records(records)
    if len(last) < 2 or last[-1]["revision_id"] != anchor["revision_id"]:
        return None
    previous = last[-2]
    gap = (date.fromisoformat(anchor["source_date"]) - date.fromisoformat(previous["source_date"])).days
    if not (record_supported(previous) and 0 < gap <= 7 and previous.get("price_lbp_20l")):
        return None
    return previous


def decision_entry_cutoff(anchor_day, days_after_anchor):
    """Exclusive Beirut midnight following the permitted decision entry dates."""
    return beirut_wall_time(date.fromisoformat(anchor_day) + timedelta(days=days_after_anchor + 1), time())


def issuance_protocol(policy, records, anchor, forecast, at, *, interval_median=None, model_version=None):
    if not policy or at < stamp(policy["starts_at"]) or forecast.get("pinned_family") != "G_hybrid":
        return None
    day = at.astimezone(BEIRUT).date()
    horizon = forecast["horizon"]
    if horizon.startswith("decision_"):
        if not anchor:
            return None
        target = date.fromisoformat(anchor["source_date"])
        deadline = decision_entry_cutoff(anchor["source_date"], policy["decision_entry_days_after_anchor"])
    else:
        target = stamp(forecast["endpoint"]).astimezone(BEIRUT).date()
        deadline = beirut_wall_time(day, time(policy["calendar_cutoff_hour"]))
    metadata = dict(version=policy["version"], key=f"{horizon}:{target}", target_key_date=target.isoformat(),
                    entry_cutoff=deadline.astimezone(timezone.utc).isoformat(), baselines={})
    if policy["version"] == VERSION:
        previous = previous_update(records, anchor) if anchor else None
        metadata.update(
            benchmark_version=BENCHMARK_VERSION, model_version=model_version,
            observation_cutoff=forecast["endpoint"] if horizon.startswith("day_") else None,
            prior_update_revision=previous["revision_id"] if previous else None,
            interval_median=interval_median,
            baselines=benchmark_prices(anchor["price_lbp_20l"] if anchor else None,
                                       previous["price_lbp_20l"] if previous else None, horizon, interval_median),
        )
    elif anchor and forecast["status"] == "issued":
        price = anchor["price_lbp_20l"]
        metadata["baselines"]["No change"] = price
        previous = previous_update(records, anchor)
        if previous and (last_price := 2 * price - previous["price_lbp_20l"]) > 0:
            metadata["baselines"]["Last change"] = last_price
    return metadata


def selections(db, policy, at):
    """Earliest eligible ledger insertion per key wins forever, even if it never matches."""
    from .decision_tracking import BATCH

    rows = db.execute(BATCH + """
        SELECT f.* FROM live f JOIN complete c USING (run_id, origin)
        WHERE json_extract(f.target_json, '$.score_protocol.version') = :version
          AND f.created_at < :cutoff ORDER BY f.id
    """, dict(start=stamp(policy["starts_at"]).isoformat(), cutoff=stamp(at.isoformat() if isinstance(at, datetime) else at).isoformat(),
              version=policy["version"]))
    chosen, seen = {}, {}
    for row in rows:
        spec = json.loads(row["target_json"])
        marker = spec["score_protocol"]
        key = marker["key"]
        seen.setdefault(key, (row, spec))
        if key in chosen:
            continue
        if policy["version"] == VERSION:
            if stamp(row["created_at"]) < stamp(marker["entry_cutoff"]):
                chosen[key] = (row, spec)
            continue
        if (row["status"] == "issued" and spec.get("family") == "G_hybrid"
                and stamp(row["created_at"]) < stamp(marker["entry_cutoff"])
                and marker["baselines"].get("No change") == row["base_price"]):
            chosen[key] = (row, spec)
    return chosen, seen


def _metrics(cases, model, deadband):
    signed = [case["prices"][model] - case["actual"] for case in cases]
    direction = lambda change: (change > deadband) - (change < -deadband)
    hits = sum(direction(case["prices"][model] - case["base"]) == direction(case["actual"] - case["base"])
               for case in cases)
    return dict(model=model, n=len(cases), mae=mean(map(abs, signed)), rmse=math.sqrt(mean(e*e for e in signed)),
                bias=mean(signed), direction_hits=hits)


def _outcomes_for_abstentions(db, primary, at):
    """Recover validated outcome evidence without inventing a numerical evaluation."""
    for fid, (row, spec) in primary.items():
        if row["status"] != "abstained":
            continue
        for channel, status, kind in (
            ("official_outcome_for_abstention", "matched_verified_outcome", "official_match"),
            ("supplier_next_update", "supplier_match", "provisional_match"),
        ):
            attempt = db.execute("""SELECT * FROM match_attempts WHERE forecast_id=? AND created_at<?
                AND json_extract(details_json,'$.channel')=? ORDER BY id DESC LIMIT 1""",
                (fid, at, channel)).fetchone()
            if attempt is None or attempt["status"] != status:
                continue
            oid = json.loads(attempt["details_json"]).get("outcome_id")
            outcome = db.execute("SELECT * FROM outcomes WHERE id=? AND created_at<? AND available_at<?",
                                 (oid, at, at)).fetchone()
            if outcome is None:
                continue
            if spec.get("endpoint"):
                day = stamp(spec["endpoint"]).astimezone(BEIRUT).date().isoformat()
            elif kind == "official_match":
                day = event_clocks(outcome)[0].lower.astimezone(BEIRUT).date().isoformat()
            else:
                day = json.loads(outcome["payload_json"])["source_date"]
            yield fid, dict(kind=kind, day=day, decision_key=outcome["decision_key"], outcome_id=outcome["id"],
                            actual=outcome["price"], base=row["base_price"], forecast=None,
                            source_url=outcome["source_url"], known=stamp(attempt["created_at"]))


def report(db, policy, at, *, horizon="decision_1"):
    from .decision_tracking import ATTEMPT, _matched

    at = at.isoformat() if isinstance(at, datetime) else at
    chosen, seen = selections(db, policy, at)
    primary = {row["id"]: (row, spec) for row, spec in chosen.values() if row["horizon"] == horizon}
    current_protocol = policy["version"] == VERSION
    by_id = {}
    for case in _matched(db, stamp(policy["starts_at"]).isoformat(), at, selected_ids=primary):
        by_id.setdefault(case["forecast_id"], {})[case["kind"]] = case
    conflicts = set()
    if current_protocol:
        cutoff = stamp(at).isoformat()
        for fid, case in _outcomes_for_abstentions(db, primary, cutoff):
            by_id.setdefault(fid, {})[case["kind"]] = case
        conflicts = {item[0] for item in db.execute("""SELECT decision_key FROM outcomes
            WHERE verification_status='document_verified' AND created_at<? AND available_at<?
            GROUP BY decision_key HAVING count(DISTINCT price)>1""", (cutoff, cutoff))}
    counts = Counter(selected=len(primary))
    for key, (row, spec) in seen.items():
        if row["horizon"] == horizon and key not in chosen:
            status = "missed_entry" if stamp(at) >= stamp(spec["score_protocol"]["entry_cutoff"]) else "awaiting_eligible"
            counts[status] += 1
    cases_by_day = {}
    entries = []
    attempts = {}
    for fid, (row, spec) in primary.items():
        attempt = db.execute(ATTEMPT, {"id": fid, "cutoff": stamp(at).isoformat()}).fetchone()
        evidence = by_id.get(fid, {})
        # The summary has one entry per issuance, with official evidence preferred.
        outcome = evidence.get("official_match") or evidence.get("provisional_match")
        target = spec.get("endpoint") or spec.get("scheduled_effective") or spec["score_protocol"]["target_key_date"]
        target_day = (stamp(target).astimezone(BEIRUT).date() if "T" in target else date.fromisoformat(target))
        expired = stamp(at).astimezone(BEIRUT).date() > target_day + timedelta(days=policy["outcome_grace_days"])
        reason = attempt["status"] if attempt else "no_match_attempt"
        if current_protocol and row["status"] == "abstained":
            official = db.execute("""SELECT status FROM match_attempts WHERE forecast_id=? AND created_at<?
                AND json_extract(details_json,'$.channel')='official_outcome_for_abstention'
                ORDER BY id DESC LIMIT 1""", (fid, cutoff)).fetchone()
            if official and official["status"] in {"conflicting_official_editions", "base_anchor_disagrees_requires_review"}:
                outcome, reason = None, official["status"]
        if outcome and outcome["kind"] == "official_match" and outcome["decision_key"] in conflicts:
            outcome, reason = None, "conflicting_official_editions"
        marker = spec["score_protocol"]
        group = (marker.get("model_version") or row["model_version"],
                 spec.get("anchor_verification") or "no_eligible_anchor")
        if current_protocol:
            attempts.setdefault(group, []).append(dict(prices={"G_hybrid": row["predicted_price"] if spec.get("family") == "G_hybrid" else None,
                                                              **marker["baselines"]},
                                                       origin=row["origin"]))
        if outcome:
            status = "duplicate_target"
            for case in evidence.values() if current_protocol else (outcome,):
                key = (case["kind"], case["decision_key"]) if current_protocol else case["day"]
                if key not in cases_by_day:
                    prices = {"G_hybrid" if current_protocol else "Hybrid": case["forecast"], **marker["baselines"]}
                    cases_by_day[key] = dict(case, prices=prices, group=group)
                    if case is outcome:
                        status = "matched"
        elif reason in {"conflict", "anchor_revised", "conflicting_official_editions", "base_anchor_disagrees_requires_review"}:
            status = "disputed"
        elif current_protocol and row["status"] == "abstained":
            status = "abstained"
        elif reason in {"gap", "record_may_precede_forecast", "endpoint_not_observed_in_time"} or (
                expired and reason in {"missing_endpoint_observation", "missing_calendar_witness", "unconfirmed"}):
            status = "coverage_gap"
        else:
            status = "expired" if expired else "pending"
        counts[status] += 1
        entries.append(dict(forecast_id=fid, issued_at=row["created_at"], expected_date=target_day.isoformat(),
                            recorded_date=outcome["day"] if outcome else None, status=status, reason=reason,
                            model_version=row["model_version"], snapshot_id=row["snapshot_id"],
                            base_price=row["base_price"], forecast=row["predicted_price"],
                            actual=outcome["actual"] if outcome else None,
                            evidence=outcome["kind"] if outcome else None,
                            evidence_url=outcome["source_url"] if outcome else None,
                            outcome_id=outcome["outcome_id"] if outcome else None,
                            outcome_known_at=outcome["known"].isoformat() if outcome else None,
                            baseline_prices=spec["score_protocol"]["baselines"]))
    cases = list(cases_by_day.values())
    if current_protocol:
        cohorts = []
        for group, selected in attempts.items():
            versions = {"G_hybrid": group[0], **dict.fromkeys(BENCHMARKS, BENCHMARK_VERSION)}
            origins = [attempt["origin"] for attempt in selected]
            for evidence in ("official_match", "provisional_match"):
                cohort = prospective_summary(selected, [case for case in cases if case["group"] == group],
                    versions, evidence=evidence, horizon=horizon, deadband=policy["direction_deadband_lbp"])
                cohorts.append(dict(cohort, anchor_cohort=group[1], first_origin=min(origins), last_origin=max(origins)))
        return dict(version=policy["version"], starts_at=policy["starts_at"], counts=dict(counts),
                    comparisons=[], entries=entries, cohorts=cohorts)
    comparisons = []
    for evidence in ("official_match", "provisional_match"):
        for name in ("No change", "Last change"):
            sample = [case for case in cases if case["kind"] == evidence and name in case["prices"]]
            if sample:
                dates = [case["day"] for case in sample]
                comparisons.extend(dict(_metrics(sample, model, policy["direction_deadband_lbp"]),
                    comparison=name, evidence=evidence, horizon=horizon,
                    first_target=min(dates), last_target=max(dates)) for model in ("Hybrid", name))
    return dict(version=policy["version"], starts_at=policy["starts_at"], counts=dict(counts),
                comparisons=comparisons, entries=entries)
