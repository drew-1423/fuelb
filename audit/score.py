"""Paired comparisons. Significance tests diagnostic only on the 45-decision panel."""

import json
import sys
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
from history import ROOT, TZ, decorate, direction
from scipy.stats import norm


def blocks(x, k, draws=10000):
    x = np.asarray(x)
    n = len(x)
    if n < 2 * k:
        return (np.nan, np.nan)
    # Circular moving blocks retain equal weights for boundary observations.
    index = np.random.default_rng(8129).integers(n, size=(draws, (n + k - 1) // k))
    v = x[(index[:, :, None] + np.arange(k)) % n].reshape(draws, -1)[:, :n].mean(axis=1)
    return np.quantile(v, [0.025, 0.975])


def dm(x, k):
    x = np.asarray(x)
    z = x - x.mean()
    n = len(x)
    if n < 40 or np.std(x) < 1e-8:
        return np.nan
    var = z @ z / n + sum(
        2 * (1 - i / (k + 1)) * (z[i:] @ z[:-i]) / n for i in range(1, k + 1)
    )
    return norm.sf(x.mean() / np.sqrt(var / n)) if var > 0 else np.nan


def holm(vals):
    p = vals.fillna(1).sort_values()
    return (
        (p * np.arange(len(p), 0, -1))
        .cummax()
        .clip(upper=1)
        .reindex(vals.index)
        .where(vals.notna())
    )


def stat(d, paired=False):
    d = d.dropna(subset=["actual", "predicted"])
    if not len(d):
        return {"n": 0}
    a = d.absolute_error
    result = {
        "n": len(d),
        "targets": d.target.nunique(),
        "mae": a.mean(),
        "rmse": np.sqrt((a**2).mean()),
        "median": a.median(),
        "p90": np.quantile(a, 0.9),
        "worst": a.max(),
        "mape_pct": d.absolute_pct.mean(),
        "bias": d.error.mean(),
        "dir_pct": 100 * (d.direction == d.call).mean(),
        "sign_pct": 100 * (np.sign(d.actual_step) == np.sign(d.predicted_step)).mean(),
        "change_within_5k_pct": 100 * (a <= 5000).mean(),
        "change_within_10k_pct": 100 * (a <= 10000).mean(),
        "magnitude_mae": (abs(d.predicted_step) - abs(d.actual_step)).abs().mean(),
        "persistence_mae": d.persistence_error.mean(),
    }
    for name, mask in [
        ("large", d.large),
        ("rising", d.direction > 0),
        ("falling", d.direction < 0),
        ("stable", d.direction == 0),
    ]:
        result[name + "_n"] = int(mask.sum())
        result[name + "_mae"] = a[mask].mean()
    for name, loss in [
        ("persistence", d.persistence_error),
        ("active", (d.active - d.actual).abs() if "active" in d else None),
    ]:
        if loss is None:
            continue
        assert loss.notna().all()
        gain = loss - a
        result["gain_" + name + "_pct"] = (
            100 * gain.mean() / loss.mean() if loss.mean() else np.nan
        )
        result["gain_" + name + "_lbp"] = gain.mean()
        if paired:
            if len(a) > 1:
                leave = (gain.sum() - gain) / (len(a) - 1)
                result["omit_one_min_" + name] = leave.min()
                result["omit_one_max_" + name] = leave.max()
            for k in [4, 8]:
                key = name + str(k)
                result[key + "_lo"], result[key + "_hi"] = blocks(gain, k)
                result[key + "_p"] = dm(gain, k)
    return result


def evaluation(d):
    s = []
    for (source, lag), part in d.groupby(["sample", "delay"]):
        for period in (
            ["live"]
            if source == "issued_inputs"
            else ["development", "test", "combined"]
        ):
            x = part if period == "combined" else part[part.period == period]
            for name, g in x.groupby("model"):
                s.append(
                    dict(
                        sample=source,
                        delay=lag,
                        period=period,
                        model=name,
                        feasible="needs captured EIA"
                        if name
                        not in [
                            "persistence",
                            "damped_lag",
                            "regime",
                            "repeat",
                            "drift",
                            "kalman",
                        ]
                        else "domestic only",
                        production_eligible=False,
                        **stat(g.sort_values("day"), True),
                    )
                )
    t = pd.DataFrame(s)
    pcols = [c for c in t if c.endswith("_p")]
    # One family across all windows with n>=40, both references and bandwidths.
    t[[c + "_holm" for c in pcols]] = (
        holm(t[pcols].stack()).unstack().reindex(index=t.index, columns=pcols)
    )
    return t


def cases(out):
    h = pd.read_csv(out / "history.csv")
    active = h[
        (h.book == "public")
        & (h.model == "G_hybrid")
        & (h.timely == True)
        & h.actual.notna()
    ].copy()
    d = active[active.horizon == "decision_1"].drop_duplicates("target").copy()
    d["age"] = (
        pd.to_datetime(d.issued, utc=True)
        .dt.tz_convert(TZ)
        .dt.tz_localize(None)
        .dt.normalize()
        - pd.to_datetime(d.nyh_gasoline_observation_date)
    ).dt.days
    d["previous_step"] = d.base.diff()
    d.loc[d.index[0], "previous_step"] = d.base.iloc[0] - 2445000
    d["rolling4"] = d.absolute_error.rolling(4).mean()
    d["rolling4_persistence"] = d.persistence_error.rolling(4).mean()
    d["date_hit"] = d.expected == d.target
    d.to_csv(out / "first.csv", index=False)
    # Keep every material miss, including repeatedly refreshed points in the appendix.
    fail = h[(h.timely == True) & (h.absolute_error >= 20000)].copy()
    fail["pattern"] = np.select(
        [fail.call != fail.direction, abs(fail.predicted_step) < abs(fail.actual_step)],
        ["direction or band miss", "underreaction"],
        default="overshoot",
    )
    fail.to_csv(out / "material.csv", index=False)
    v4 = json.loads((ROOT / "reports/operations/live_scorecard.json").read_text())
    items = []
    for hz, v in v4.items():
        for x in v["entries"]:
            if x["status"] != "matched":
                continue
            a = h[(h.book == "public") & (h.id == x["forecast_id"])].iloc[0]
            assert abs(x["actual"] - a.actual) < 0.01
            for name, p in {"G_hybrid": x["forecast"], **x["baseline_prices"]}.items():
                items.append(
                    {
                        "horizon": hz,
                        "model": name,
                        "active": x["forecast"],
                        "predicted": p,
                        "actual": x["actual"],
                        "base": x["base_price"],
                        "target": a.target,
                        "id": a.id,
                    }
                )
    locked = decorate(pd.DataFrame(items))
    locked.to_csv(out / "v4.csv", index=False)
    summary = []
    for name, g in locked.groupby(["horizon", "model"]):
        summary.append(
            dict(scope="v4 provisional", horizon=name[0], model=name[1], **stat(g))
        )
    for hz, g in active.groupby("horizon"):
        first = g.drop_duplicates("target")
        nonoverlap = []
        prev = ""
        for r in first.itertuples():
            day = datetime.fromisoformat(r.issued).astimezone(TZ).date().isoformat()
            if day > prev:
                nonoverlap.append(r.Index)
                prev = r.target
        for label, q in [
            ("first per target", first),
            ("disjoint dates", first.loc[nonoverlap]),
            ("refresh weighted", g),
            ("supplier settled rows", g[g.settled.notna()]),
            ("last prior day", g.drop_duplicates("target", keep="last")),
        ]:
            summary.append(dict(scope=label, horizon=hz, model="G_hybrid", **stat(q)))
    for label, q in [
        ("government listed", d[d.evidence == "archive_corroborated"]),
        ("provisional", d[d.evidence == "provisional_corroborated"]),
        ("lagged >7d", d[d.age > 7]),
        ("fresh <=7d", d[d.age <= 7]),
        ("large", d[d.large]),
        ("smaller", d[~d.large]),
    ]:
        summary.append(
            dict(scope=label, horizon="decision_1", model="G_hybrid", **stat(q, True))
        )
    for name, g in h[(h.book == "public") & (h.timely == True)].groupby(
        ["horizon", "version"]
    ):
        summary.append(
            dict(scope="by version", horizon=name[0], model=name[1], **stat(g))
        )
    for label, x in [
        ("public competition", h[(h.book == "competition") & (h.timely == True)]),
        (
            "private",
            pd.read_csv(out / "private_history.csv")
            if (out / "private_history.csv").exists()
            else pd.DataFrame(),
        ),
    ]:
        if x.empty:
            continue
        if label == "private":
            x = x[x.selected & (x.timely == True)]
        # One common issue per base, then matched controls. No second chances.
        x = x[x.anchor.notna() & x.actual.notna()]
        for hz, g in x.groupby("horizon"):
            ids = g.drop_duplicates("anchor").snapshot
            q = g[g.snapshot.isin(ids)].copy()
            q["active"] = q.snapshot.map(
                q[q.model == "G_hybrid"].set_index("snapshot").predicted
            )
            for model, v in q.groupby("model"):
                summary.append(
                    dict(
                        scope=label,
                        horizon=hz,
                        model=model,
                        available=len(v),
                        **stat(v[v.active.notna()], True),
                    )
                )
    res = pd.DataFrame(summary)
    res.to_csv(out / "prospective.csv", index=False)
    return d


def intervals(e, out):
    rows = []
    for model in [
        "G_hybrid",
        "robust",
        "nested",
        "half_ridge",
        "repeat",
        "persistence",
    ]:
        g = e[
            (e.model == model) & (e.delay == 3) & (e["sample"] == "conditional")
        ].sort_values("day")
        for r in g[g.period == "test"].itertuples():
            prior = g[(g.target < r.day) & g.error.notna()].tail(60)
            if len(prior) < 20 or pd.isna(r.error):
                continue
            radius = np.sort(abs(prior.error))[int(np.ceil(0.9 * (len(prior) + 1))) - 1]
            # Discrete empirical probabilities with add-one smoothing. Diagnostic only.
            sims = direction(r.predicted_step - prior.error.values)
            p = np.array(
                [(1 + (sims == k).sum()) / (len(sims) + 3) for k in [-1, 0, 1]]
            )
            one = np.array([r.direction == k for k in [-1, 0, 1]])
            rows.append(
                {
                    "model": model,
                    "day": r.day,
                    "target": r.target,
                    "n_prior": len(prior),
                    "width": 2 * radius,
                    "hit": abs(r.error) <= radius,
                    "high_vol": r.volatility > prior.volatility.median(),
                    "large": r.large,
                    "brier": sum((p - one) ** 2),
                    "confidence": max(p),
                    "correct": one[p.argmax()],
                    "p_down": p[0],
                    "p_flat": p[1],
                    "p_up": p[2],
                    "outcome": r.direction,
                }
            )
    table = pd.DataFrame(rows)
    table.to_csv(out / "uncertainty_cases.csv", index=False)
    scores = []
    for model, g in table.groupby("model"):
        for bucket, b in [
            ("all", g),
            ("high_vol", g[g.high_vol]),
            ("large", g[g.large]),
        ]:
            if b.empty:
                continue
            bins = b.groupby(pd.cut(b.confidence, [0, 0.5, 0.7, 1]), observed=True)
            ece = sum(
                len(t) * abs(t.correct.mean() - t.confidence.mean()) for _, t in bins
            ) / len(b)
            scores.append(
                {
                    "model": model,
                    "subset": bucket,
                    "n": len(b),
                    "coverage": b.hit.mean(),
                    "coverage_gap": b.hit.mean() - 0.9,
                    "width": b.width.mean(),
                    "Brier": b.brier.mean(),
                    "ECE": ece,
                }
            )
    pd.DataFrame(scores).to_csv(out / "uncertainty.csv", index=False)


def old(out):
    d = pd.read_csv(
        ROOT / "reports/model_validation/research_walk_forward_predictions.csv"
    )
    x = d[d.family == "G_hybrid"].copy()
    x["ae"] = abs(x.prediction - x.target_change_lbp_20l)
    x["hit90"] = x.target_change_lbp_20l.between(x.interval_low, x.interval_high)
    x["hit80"] = x.target_change_lbp_20l.between(x.interval_80_low, x.interval_80_high)
    x["width"] = x.interval_high - x.interval_low
    x["brier"] = sum(
        (x[k] - (direction(x.target_change_lbp_20l) == v).astype(int)) ** 2
        for v, k in [(-1, "p_decrease"), (0, "p_unchanged_price"), (1, "p_increase")]
    )
    x.groupby("horizon").agg(
        n=("ae", "size"),
        mae=("ae", "mean"),
        coverage90=("hit90", "mean"),
        coverage80=("hit80", "mean"),
        width90=("width", "mean"),
        brier=("brier", "mean"),
    ).to_csv(out / "consumed.csv")
    x[
        [
            "origin",
            "horizon",
            "target_source_date",
            "prediction",
            "target_change_lbp_20l",
            "ae",
            "hit90",
            "hit80",
            "maximum_training_label_end",
        ]
    ].to_csv(out / "consumed_cases.csv", index=False)


if __name__ == "__main__":
    out = Path(sys.argv[1])
    e = pd.read_csv(out / "experiments.csv")
    evaluation(e).to_csv(out / "leaderboard.csv", index=False)
    cases(out)
    intervals(e, out)
    old(out)
