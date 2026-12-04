"""Read-only refit audit using the exact original development file and frozen configuration."""
import gzip
import hashlib
import io
import json
from pathlib import Path
import sys

import numpy as np
import pandas as pd

from lebanon_fuel.forecasting.models import fit_model
from lebanon_fuel.forecasting.pipeline import load_bundle
from research.institutional.archive import save


def structural_solution(frame):
    names = ["x_structural_delta_lbp_20l", "x_domestic_change_lag1", "x_fiscal_shock_lag1"]
    rows = frame.loc[np.isfinite(frame[names[0]])].copy()
    raw = rows[names].copy()
    lag = raw[names[1]].median()
    raw[names[1]] = raw[names[1]].fillna(lag if np.isfinite(lag) else 0)
    raw[names[2]] = raw[names[2]].fillna(0)
    scale = np.maximum(raw.std(ddof=0).to_numpy(), 1.0)
    weight = 1 / np.sqrt(rows.groupby("base_revision_id").base_revision_id.transform("size").to_numpy())
    design = np.column_stack([raw.to_numpy() / scale, np.ones(len(rows))])
    design = np.vstack((design * weight[:, None], np.diag([1., 1., 1., 0.])))
    response = np.r_[rows.target_change_lbp_20l * weight, np.zeros(4)]
    beta = np.linalg.lstsq(design, response, rcond=None)[0]
    if beta[0] < 0:
        beta[0] = 0
        beta[1:] = np.linalg.lstsq(design[:, 1:], response, rcond=None)[0]
    return np.r_[beta[:3] / scale, beta[3]]


def run(out):
    root = Path.cwd()
    design_path = root / "research/evidence/frozen_design/development_design.csv.gz"
    with gzip.open(design_path, "rb") as stream:
        raw = stream.read()
    digest = hashlib.sha256(raw).hexdigest()
    data = pd.read_csv(io.BytesIO(raw))
    assert data.partition.eq("development").all()
    policy = json.loads((root / "config/live_forecasting.json").read_text())
    evidence = []
    for candidate in policy["quantitative_candidates"]:
        h = candidate["horizon"]
        bundle = load_bundle(root / candidate["path"], expected_sha256=candidate["artifact_sha256"])
        assert bundle["input_manifest"]["design_sha256"] == digest
        cutoff = pd.Timestamp(bundle["fit_cutoff"])
        train = data[(data.horizon == h) & (data.regime == bundle["regime"]) &
                     (pd.to_datetime(data.origin, utc=True) < cutoff) &
                     (pd.to_datetime(data.label_end, utc=True) < cutoff)].sort_values("origin")
        incumbent = bundle["models"]["G_hybrid"]
        assert len(train) == incumbent.extra["train_rows"]
        refit = fit_model("G_hybrid", train, bundle["config"])
        structural = structural_solution(train)
        target = np.r_[incumbent.extra["structural_coefficients"], incumbent.extra["intercept_lbp"]]
        direct_error = float(np.max(np.abs(structural - target)))
        sealed = np.asarray(incumbent.predict(train))
        rebuilt = np.asarray(refit.predict(train))
        mask = np.isfinite(sealed) & np.isfinite(rebuilt)
        assert np.array_equal(np.isfinite(sealed), np.isfinite(rebuilt)) and mask.any()
        gap = np.abs(sealed[mask] - rebuilt[mask])
        # A version-sensitive numerical difference is evidence and remains visible.
        counts = []
        if hasattr(incumbent.fitted, "booster_"):
            importance = incumbent.fitted.booster_.feature_importance(importance_type="split")
            names = incumbent.columns + ["missing:" + incumbent.columns[i]
                    for i in incumbent.transform.steps[0][1].indicator_.features_]
            counts = sorted([(name, int(n)) for name, n in zip(names, importance) if n],
                            key=lambda row: (-row[1], row[0]))
        evidence.append(dict(horizon=h, training_rows=len(train), bases=train.base_revision_id.nunique(),
            scored=int(mask.sum()), structural_error=direct_error, mean_point_difference=float(gap.mean()),
            maximum_point_difference=float(gap.max()), within_one_lbp=bool(gap.max()<1),
            within_one_lbp_fraction=float((gap<1).mean()), last_maturity=train.label_end.max(),
            coefficient_or_tree_refit=refit.extra["residual_model"], split_usage=counts))
    save(out / "refit_audit.json", dict(design_sha256=digest, horizons=evidence))

if __name__ == "__main__":
    run(Path(sys.argv[1]))
