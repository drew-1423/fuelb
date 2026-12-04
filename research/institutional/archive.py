"""Read public, pinned FuelB inputs. Never opens a provider feed or reads a secret."""
import csv
from datetime import datetime, time, timedelta
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import numpy as np
import pandas as pd

from lebanon_fuel.automation import publication, release
from lebanon_fuel.domain import BEIRUT, beirut_wall_time
from lebanon_fuel.forecasting.data import MarketFeatures, features_at
from lebanon_fuel.forecasting.live import current_context, strict_feature_frame
from lebanon_fuel.forecasting.pipeline import load_bundle
from lebanon_fuel.market.store import MarketStore
from lebanon_fuel.validation.live_score import update_records
from research.mediterranean_reassessment.study import read_db

def save(path, obj):
    def encode(value):
        if isinstance(value, np.generic):
            return value.item()
        raise TypeError(type(value).__name__)
    path.write_text(json.dumps(obj, allow_nan=False, default=encode, separators=(",", ":")) + "\n")


def table(path, rows, columns):
    with path.open("w", newline="") as out:
        writer = csv.writer(out)
        writer.writerow(columns)
        writer.writerows(rows)


def leaf(row, tree):
    while "split_feature" in tree:
        assert tree["decision_type"] == "<="
        value = row[tree["split_feature"]]
        go_left = tree["default_left"] if np.isnan(value) else value <= float(tree["threshold"])
        tree = tree["left_child"] if go_left else tree["right_child"]
    return tree["leaf_value"]


def independent(model, frame):
    """Use the persisted numerical parameters directly, without estimator.predict."""
    imputer, scaler = model.transform.steps[0][1], model.transform.steps[1][1]
    raw = frame[model.columns].to_numpy(dtype=float)
    missing = np.isnan(raw)
    basis = np.where(missing, imputer.statistics_, raw)
    indicator = imputer.indicator_.features_
    expanded = np.column_stack((basis, missing[:, indicator]))
    x = (expanded - scaler.mean_) / scaler.scale_
    extra = model.extra
    terms = []
    for name in extra["structural_columns"]:
        col = frame[name].to_numpy(dtype=float)
        terms.append(np.where(np.isnan(col), extra["structural_fill_values"].get(name, np.nan), col))
    base = np.column_stack(terms) @ extra["structural_coefficients"] + extra["intercept_lbp"]
    names = model.columns + ["missing:" + model.columns[j] for j in indicator]
    registry = dict(columns=model.columns, expanded_columns=names, medians=imputer.statistics_.tolist(),
                    missing_indicators=indicator.tolist(), means=scaler.mean_.tolist(), scales=scaler.scale_.tolist(),
                    structural=extra["structural_coefficients"], intercept=extra["intercept_lbp"],
                    fill=extra["structural_fill_values"], training=extra)
    if hasattr(model.fitted, "booster_"):
        trees = [item["tree_structure"] for item in model.fitted.booster_.dump_model()["tree_info"]]
        remainder = np.array([sum(leaf(row, tree) for tree in trees) for row in x])
        registry.update(residual="tree", trees=trees, split_counts=model.fitted.booster_.feature_importance().tolist())
    else:
        remainder = x @ model.fitted.coef_ + model.fitted.intercept_
        registry.update(residual="ridge", residual_coef=model.fitted.coef_.tolist(),
                        residual_intercept=float(model.fitted.intercept_))
    return base, remainder, registry


def snapshot(root, archive_root, dest):
    manifest = json.loads((archive_root/"reports/operations/published_storage.json").read_text())
    current = json.loads((archive_root/"reports/operations/current_forecast_check.json").read_text())
    cfg = json.loads((root/"config/forecasting_research.json").read_text())
    cfg["target_statuses"] = sorted(set(cfg["target_statuses"]) | {"provisional_corroborated"})
    policy = json.loads((root/"config/live_forecasting.json").read_text())
    release_record = json.loads((archive_root/"reports/releases/current.json").read_text())
    hashes = release.models(root)
    assert hashes == release_record["model_sha256"] and len(hashes) == 164
    assert not release_record["production_approved"]
    with ZipFile(root/"research/prospective_shadow/seed.zip") as archive:
        experiment = json.loads(archive.read("experiment.json"))
    dest.mkdir(parents=True, exist_ok=True)
    save(dest/"ridge_seal.json", {k:experiment[k] for k in ("ridge","frozen_at","rule")})
    with TemporaryDirectory() as td:
        scratch = Path(td)
        publication.hydrate(manifest,scratch,database_only=True)
        at = datetime.fromisoformat(current["origin"])
        settings = {"storage":{"database":"data/lebanon_fuel.sqlite"},
                    "validation":{"forecast_ledger":"data/forecast_ledger.sqlite"}}
        actual_records, actual_hist = current_context(scratch, settings, at)
        actual = strict_feature_frame(root, actual_records, actual_hist, at, "decision_1")
        with read_db(scratch/"data/lebanon_fuel.sqlite") as db:
            records = [dict(json.loads(row["payload_json"]), source_date=row["source_date"], revision_id=row["id"])
                       for row in db.execute("SELECT * FROM current_decisions ORDER BY source_date")]
            store = MarketStore.__new__(MarketStore)
            store.db = db
            market = MarketFeatures(store, cfg)
        events = update_records(records)
        seq = {r["source_date"]:i for i,r in enumerate(events)}
        table(dest/"public_decisions.csv", ((r["source_date"],r["revision_id"],r.get("price_lbp_20l"),
              r["verification_status"],r.get("publication_timestamp"),r.get("effective_timestamp"),
              seq.get(r["source_date"],""),r.get("previous_verified_price_lbp_20l"))
              for r in records),["day","revision","price","status","publication","effective","index","previous_verified"])
        permitted = ("nyh_gasoline","brent_spot","italy_gasoline_ex_tax","greece_gasoline_ex_tax","eurusd")
        for series in permitted:
            rows = market.histories[series]
            table(dest/(series+".csv"),((r["observation_date"],r["value"],r["available_at"]) for r in rows
                   if r["observation_date"] >= "2007-01-01"),["day","value","assumed_available"])
        results, audit = [], {}
        models = policy["quantitative_candidates"]
        start = min(datetime.fromisoformat(load_bundle(root/m["path"],expected_sha256=m["artifact_sha256"])["fit_cutoff"])
                    for m in models)
        eligible = []
        for i, rec in enumerate(events):
            source = datetime.fromisoformat(rec["source_date"]).date()
            next_date = datetime.fromisoformat(events[i+1]["source_date"]).date() if i+1 < len(events) else at.astimezone(BEIRUT).date()
            if next_date < start.date():
                continue
            for lead in range(1,min(14,(next_date-source).days)+1):
                origin = beirut_wall_time(source+timedelta(days=lead),time(3))
                if not start < origin <= at:
                    continue
                point = features_at(events[:i+1],i,origin,market,cfg)
                if point is not None and all(np.isfinite(point.get(k,np.nan)) for k in
                        ("x_domestic_change_lag1","x_structural_delta_lbp_20l","x_nyh_gasoline_value","x_brent_spot_value")):
                    point.update(origin=origin.isoformat(),anchor=rec["source_date"],offset=lead)
                    eligible.append(point)
        frame = pd.DataFrame(eligible)
        rows = []
        for candidate in models:
            h = candidate["horizon"]
            bundle = load_bundle(root/candidate["path"], expected_sha256=candidate["artifact_sha256"])
            model = bundle["models"]["G_hybrid"]
            inputs = pd.concat([actual,frame],ignore_index=True)
            base, residual, registry = independent(model,inputs)
            predictions = np.asarray(model.predict(inputs))
            mismatch = float(np.nanmax(np.abs(base+residual-predictions)))
            live = next(r for r in current["forecasts"] if r["horizon"]==h)
            assert mismatch < .00001 and abs(predictions[0]-live["predicted_change"]) < .00001
            assert live["interval"] is None and live["probabilities"] is None
            registry.update(bundle_sha=candidate["artifact_sha256"],fit_cutoff=bundle["fit_cutoff"],
                            max_label_end=bundle.get("training_maximum_label_end"))
            save(dest/(h+"_coefficients.json"),registry)
            results.append(dict(horizon=h,original=float(predictions[0]),rebuilt=float(base[0]+residual[0]),
                 base=float(base[0]),residual=float(residual[0]),maximum_replay_difference=mismatch,
                 feature_count=len(registry["columns"]),transformed_count=len(registry["means"]),
                 trees=len(registry.get("trees",[])), rows_checked=len(inputs),
                 residual_type=registry["residual"], structural=registry["structural"],intercept=registry["intercept"],
                 train_rows=model.extra["train_rows"],train_anchors=model.extra["train_base_decisions"]))
            for j,point in enumerate(eligible,1):
                if h.startswith("decision") and point["offset"] != 1:
                    continue
                ridge = experiment["ridge"]
                simple = (ridge["intercept"] + sum(point.get(k,np.nan)*v for k,v in zip(ridge["features"],ridge["coefficients"]))) if h=="decision_1" else np.nan
                rows.append((h,point["origin"][:10],point["anchor"],predictions[j],base[j],residual[j],
                             simple if np.isfinite(simple) else ""))
        table(dest/"archive_frozen.csv", rows, ["horizon","origin","anchor","hybrid","structural","residual","sealed_ridge"])
        with read_db(scratch/"data/forecast_ledger.sqlite") as db:
            audit["ledger_forecasts"]=db.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0]
            audit["official_clocked_outcomes"]=db.execute("SELECT COUNT(*) FROM outcomes WHERE verification_status='document_verified' AND publication_timestamp IS NOT NULL AND effective_timestamp IS NOT NULL").fetchone()[0]
        save(dest/"first_round.json",dict(publication=manifest["tag"],pub_sha=manifest["databases"],
             model_identity=release.identity(hashes),frozen_files=len(hashes),horizons=results,
             raw_dates=len(records),clean_dates=len(events),status_counts=pd.Series([r["verification_status"] for r in records]).value_counts().to_dict(),
             governance=release_record["production_approved"],ledger=audit,live_origin=current["origin"]))


if __name__ == "__main__":
    snapshot(Path.cwd(),Path(sys.argv[1]).resolve(),Path(sys.argv[2]))
