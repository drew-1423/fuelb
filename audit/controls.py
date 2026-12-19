"""Independent promotion checks. This module cannot change any production decision."""

import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from history import ROOT, TZ
from score import stat


def comparable(predictions, required):
    """Enforce an explicit common grid and expose any loss of support."""
    p = predictions.pivot(
        index="origin", columns="family", values="prediction"
    ).reindex(columns=required)
    complete = p.dropna()
    return complete, {
        "origins": len(p),
        "common": len(complete),
        "missing": p.isna().sum().to_dict(),
        "removed": p.index.difference(complete.index).tolist(),
    }


def check(out):
    old = pd.read_csv(
        ROOT / "reports/model_validation/research_walk_forward_predictions.csv"
    )
    protocol = json.loads((ROOT / "config/validation_protocol.json").read_text())
    required = protocol["quantitative_families"] + protocol["required_baselines"]
    issue = {}
    for hz, g in old.groupby("horizon"):
        _, issue[hz] = comparable(g, required)
    (out / "grid_audit.json").write_text(json.dumps(issue, indent=2))
    data = pd.read_csv(out / "history.csv")
    public = data[data.book == "public"].copy()
    checks = pd.read_csv(out / "git_publication.csv").drop_duplicates("id")
    public = public.merge(
        checks[["id", "git_date", "commit", "release", "widget"]], how="left", on="id"
    )
    public["issue_beirut"] = pd.to_datetime(
        public.issued, utc=True, format="mixed"
    ).dt.tz_convert(TZ)
    public["official_listed_price"] = public.actual.where(
        public.evidence.isin(
            ["archive_corroborated", "government_archive", "document_verified"]
        )
    )
    public["actual_basis"] = np.select(
        [public.actual.isna(), public.timely != True, public.settled.notna()],
        ["unscored", "overlap risk excluded", "ledger provisional"],
        default="independent reconstruction",
    )
    public.to_csv(out / "public_history.csv", index=False)
    first = pd.read_csv(out / "first.csv")
    d = first.merge(checks[["id", "git_date"]], on="id")
    assert len(d) == len(first) == 10
    assert (
        pd.to_datetime(d.git_date, utc=True).dt.tz_convert(TZ).dt.strftime("%Y-%m-%d")
        < d.target
    ).all()
    # Describe simple pre-issuance quality screens without selecting any of them.
    options = []
    for age in (3, 5, 7, 10, 14):
        for band in (0, 3000, 10000):
            z = d[(d.age <= age) & (abs(d.predicted_step) >= band)]
            options.append(
                dict(max_age=age, min_signal=band, coverage=len(z) / len(d), **stat(z))
            )
    pd.DataFrame(options).to_csv(out / "abstention.csv", index=False)
    # Public releases can hold multiple versions of the shadow experiment.
    z = data[(data.book == "competition") & (data.timely == True)].copy()
    z["study"] = z.version.str[:64]
    rows = []
    for study, g in z.groupby("study"):
        x = g[g.snapshot.isin(g.drop_duplicates("anchor").snapshot)].copy()
        x["active"] = x.snapshot.map(
            x[x.model == "G_hybrid"].set_index("snapshot").predicted
        )
        for name, b in x.groupby("model"):
            rows.append(dict(study=study, model=name, **stat(b)))
    pd.DataFrame(rows).to_csv(out / "competition_by_study.csv", index=False)


if __name__ == "__main__":
    check(Path(sys.argv[1]))
