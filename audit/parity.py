"""Independently test frozen-model counterfactuals at the actual public cutoffs."""

import json
import sys
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import pandas as pd
from history import ROOT, decorate, read
from lebanon_fuel.forecasting.live import model_prediction, strict_feature_frame
from lebanon_fuel.forecasting.pipeline import load_frozen_bundle
from score import stat


def replay(base, out):
    m = read(base / "data/lebanon_fuel.sqlite")
    f = read(base / "data/forecast_ledger.sqlite")
    pins = json.loads((ROOT / "config/model_artifact_hashes.json").read_text())
    inventory = []
    for p in (ROOT / "data/models").rglob("manifest.json"):
        spec = json.loads(p.read_bytes())
        for filename, checksum in spec.get("files", {}).items():
            loc = p.parent / filename
            name = str(loc.relative_to(ROOT))
            sha = sha256(loc.read_bytes()).hexdigest()
            inventory.append(
                {
                    "file": name,
                    "sha256": sha,
                    "verified": sha == checksum,
                    "allowlist": pins.get(name),
                    "fit_cutoff": spec.get("fit_cutoff"),
                    "last_label": spec.get("training_maximum_label_end"),
                }
            )
            assert sha == checksum and pins.get(name, sha) == sha
    pd.DataFrame(inventory).to_csv(out / "artifacts.csv", index=False)
    assert all(
        sha256((ROOT / k).read_bytes()).hexdigest() == v for k, v in pins.items()
    )
    print("verified", len(inventory), len(pins))
    data = {
        r["id"]: dict(r, available_at=r["first_seen_at"], capture_id=-1)
        for r in m.execute("select * from market_observations")
    }
    bundle = load_frozen_bundle(
        ROOT, ROOT / "data/models/part5/stabilized_fx_2023_2026/decision_1"
    )
    table = pd.read_csv(out / "history.csv")
    hy = table[table.version.str.startswith("part3-fbd")].sort_values("issued")
    history = []
    for x in hy.itertuples():
        s = json.loads(
            f.execute(
                "select payload_json from snapshots where id=?", (x.snapshot,)
            ).fetchone()[0]
        )["inputs"]
        hist = {
            k: [data[i] for i in ids[-350:]]
            for k, ids in s["market_observation_ids"].items()
        }
        assert all(
            t["first_seen_at"] < x.origin for records in hist.values() for t in records
        )
        z = strict_feature_frame(
            ROOT,
            s["prior_domestic_records"],
            hist,
            datetime.fromisoformat(x.origin),
            "decision_1",
        )
        recorded = x.predicted_step
        replay = model_prediction(bundle, "G_hybrid", z)
        raw = z.iloc[0]
        assert abs(recorded - replay) < 0.1, (x.id, recorded, replay)
        alts = {
            k: model_prediction(bundle, k, z) for k in [*bundle["models"], "H_ensemble"]
        }
        alts["zero_momentum"] = model_prediction(
            bundle, "G_hybrid", z.assign(x_domestic_change_lag1=0.0)
        )
        alts["zero_structural"] = model_prediction(
            bundle, "G_hybrid", z.assign(x_structural_delta_lbp_20l=0.0)
        )
        for k, y in alts.items():
            history.append(
                {
                    "id": x.id,
                    "target": x.target,
                    "base": x.base,
                    "model": k,
                    "anchor": x.anchor,
                    "origin": x.origin,
                    "actual": x.actual,
                    "predicted": y + x.base,
                    "active": x.predicted,
                    "timely": x.timely,
                    "delta": raw.x_structural_delta_lbp_20l,
                    "lag": raw.x_domestic_change_lag1,
                    "parity_gap": replay - recorded,
                }
            )
    g = decorate(pd.DataFrame(history))
    g.to_csv(out / "replay.csv", index=False)
    print("points", len(hy), "max gap", g.parity_gap.abs().max())
    v = g[g.timely == True].drop_duplicates(["model", "anchor"])
    results = pd.DataFrame(
        [dict(model=k, **stat(t, True)) for k, t in v.groupby("model")]
    )
    results.to_csv(out / "frozen_comparison.csv", index=False)
    print(
        results[["model", "n", "mae", "rmse", "dir_pct", "bias"]]
        .round()
        .to_string(index=False)
    )


if __name__ == "__main__":
    replay(*map(Path, sys.argv[1:]))
