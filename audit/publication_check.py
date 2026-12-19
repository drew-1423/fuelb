"""Compare original public points with each visible Git report and the widget."""

import gzip
import json
import sqlite3
import subprocess
import sys
from datetime import datetime
from hashlib import sha256
from pathlib import Path

import pandas as pd
from history import ROOT, read
from lebanon_fuel.validation.runner import common_origins


def git(*args):
    return subprocess.check_output(
        ["git", "-C", ROOT, *args], stderr=subprocess.DEVNULL
    )


def run(base, out):
    folder = "reports/operations/"
    report = folder + "current_forecast_check.json"
    tag = "1686276fa2618b8db0342ea7fe03e1dacab1e5aa"
    checks = (
        git(
            "log",
            "--first-parent",
            "--format=%H %cI",
            tag,
            "--",
            report,
            folder + "published_storage.json",
        )
        .decode()
        .splitlines()
    )
    hist = pd.read_csv(out / "history.csv")
    active = hist[hist.book == "public"].set_index("id")
    rows = []

    def load(name):
        try:
            return json.loads(git("show", sha + ":" + name))
        except (subprocess.CalledProcessError, ValueError):
            return {}

    for line in reversed(checks):
        sha, at = line.split()
        x = load(report)
        manifest = load(folder + "published_storage.json")
        w = load(folder + "widget_snapshot.json")
        for q in x.get("forecasts", []):
            fid = q.get("forecast_id")
            p = q.get("predicted_price")
            correct = None
            if fid in active.index:
                a = active.loc[fid]
                correct = a.origin == x.get("origin") and (
                    (pd.isna(a.predicted) and p is None)
                    or (p is not None and abs(a.predicted - p) < 0.01)
                )
            widget = None
            if (
                w
                and isinstance(w, list)
                and q["horizon"] == "decision_1"
                and p is not None
            ):
                widget = (
                    w[:2] == [x["anchor"]["price_lbp_20l"], round(p)]
                    and round(datetime.fromisoformat(x["origin"]).timestamp()) == w[2]
                )
            rows.append(
                {
                    "commit": sha,
                    "git_date": at,
                    "release": manifest.get("tag"),
                    "id": fid,
                    "origin": x.get("origin"),
                    "horizon": q["horizon"],
                    "price": p,
                    "matches": correct,
                    "widget": widget,
                }
            )
    table = pd.DataFrame(rows)
    table.to_csv(out / "git_publication.csv", index=False)
    print(
        "History",
        len(checks),
        table.matches.value_counts(dropna=False),
        table.widget.value_counts(dropna=False),
    )
    print(table[table.matches != True].head(2))
    meta = json.loads((ROOT / "config/audited_baseline.json").read_text())
    arc = (ROOT / meta["legacy_archive"]).read_bytes()
    assert sha256(arc).hexdigest() == meta["legacy_archive_sha256"]
    raw = gzip.decompress(arc)
    assert sha256(raw).hexdigest() == meta["legacy_database_sha256"]
    legacy = sqlite3.connect(":memory:")
    legacy.deserialize(raw)
    now = read(base / "data/lebanon_fuel.sqlite")
    old_ids = {i for (i,) in legacy.execute("select id from decision_versions")}
    current = {i for (i,) in now.execute("select id from decision_versions")}
    anchors = set(active.anchor_revision.dropna().astype(int))
    print(
        "anchor references, legacy only, missing",
        len(anchors),
        len(anchors - current),
        len(anchors - current - old_ids),
    )
    q = pd.read_csv(
        ROOT / "reports/model_validation/research_walk_forward_predictions.csv"
    )
    protocol = json.loads((ROOT / "config/validation_protocol.json").read_text())
    core = protocol["quantitative_families"] + protocol["required_baselines"]
    support = []
    for hz, g in q.groupby("horizon"):
        ids = common_origins(g, core)
        for model, b in g.groupby("family"):
            r = b[b.origin.isin(ids)]
            support.append(
                {
                    "horizon": hz,
                    "model": model,
                    "selected_grid": len(ids),
                    "n": len(r),
                    "mae": abs(r.prediction - r.target_change_lbp_20l).mean(),
                }
            )
    pd.DataFrame(support).to_csv(out / "current_support.csv", index=False)
    print("storage manifests", table.release.nunique())


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
