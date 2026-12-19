"""New conditional lag/latency experiments plus capture-strict issue-time comparisons."""

import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from history import ROOT, TZ, decorate, prices, read
from lebanon_fuel.forecasting.data import MarketFeatures, features_at
from lebanon_fuel.forecasting.pipeline import load_frozen_bundle
from lebanon_fuel.market.catalog import SERIES
from lebanon_fuel.market.store import close_availability
from lebanon_fuel.validation.live_score import update_records
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import ElasticNet, HuberRegressor

COST = 20 * 89700 * 1.11 / 158.987294928
CUT = "2026-06-01"
END = "2026-11-10"
TEST = "2026-09-01"


def market_data(c):
    m = pd.read_sql_query(
        """select o.*,min(s.capture_id) capture_id from market_observations o
        join market_sightings s on o.id=s.observation_id where observation_date>='2022-01-01'
        group by o.id order by observation_date,first_seen_at""",
        c,
    )
    # No simultaneous or revised values in the two core series.
    assert (
        not m[m.series_id.isin(["nyh_gasoline", "brent_spot"])]
        .duplicated(["series_id", "observation_date"])
        .any()
    )
    return m


def market(m, delay):
    config = json.loads((ROOT / "config/forecasting_research.json").read_text())
    config["target_statuses"] += ["supplier_observed", "provisional_corroborated"]
    mk = MarketFeatures.__new__(MarketFeatures)
    mk.config, mk.mode, mk.cache, mk.histories, mk.timestamps = (
        config,
        "as_of_close",
        {},
        {},
        {},
    )
    # At 03 Beirut, date d becomes usable at or before the d+delay origin.
    for sid in config["series"]:
        data = []
        subset = m[m.series_id == sid].drop_duplicates("observation_date", keep="last")
        for r in subset.to_dict("records"):
            dt = datetime.fromisoformat(
                close_availability(r["observation_date"], SERIES[sid])
            )
            if sid in ("nyh_gasoline", "brent_spot"):
                dt += timedelta(days=delay - 1)
            r["available_at"] = dt.isoformat()
            data.append(r)
        mk.histories[sid] = data
        mk.timestamps[sid] = np.array(
            [datetime.fromisoformat(r["available_at"]).timestamp() for r in data]
        )
    return mk


def bench(day, obs, at, delay, strict):
    sub = obs[obs.observation_date < day] if not strict else obs[obs.first_seen_at < at]
    if not strict:
        sub = sub[
            sub.observation_date
            <= (datetime.fromisoformat(day) - timedelta(days=delay)).date().isoformat()
        ]
    sub = sub[sub.observation_date < day]
    a = sub.value.to_numpy()
    if (
        len(a) < 22
        or (
            datetime.fromisoformat(day)
            - datetime.fromisoformat(sub.observation_date.iloc[-1])
        ).days
        > 10
    ):
        return None
    return a, sub.observation_date.iloc[-1]


def business(d):
    return np.datetime64(d, "D")


def costs(a, date, day, base):
    # Flat carry over unknown sessions. Compare benchmark averages through
    # the weekday before the base and the next calendar candidate.
    dt = datetime.fromisoformat(day)
    next_day = next(
        (dt + timedelta(days=i)).date().isoformat()
        for i in range(8)
        if (dt.weekday() + i) % 7 in (1, 4) and (i > 0 or day > base)
    )

    def average(k, endpoint):
        skip = max(
            0,
            np.busday_count(
                business(date) + np.timedelta64(1, "D"), business(endpoint)
            ),
        )
        past = (
            a
            if date < endpoint
            else a[
                : -max(
                    1,
                    np.busday_count(
                        business(endpoint), business(date) + np.timedelta64(1, "D")
                    ),
                )
            ]
        )
        return np.r_[past, np.repeat(a[-1], skip)][-k:].mean()

    return {
        k: COST * (average(k, next_day) - average(k, base)) for k in [4, 5, 10, 15, 20]
    }


def panel(rows, m, delay, live=None):
    ny = m[(m.series_id == "nyh_gasoline") & (m.valid == 1)]
    br = m[(m.series_id == "brent_spot") & (m.valid == 1)]
    strict = live is not None
    if not strict and delay:
        mk = market(m, delay)
    dataset = []
    if strict:
        anchors = {v.anchor: v for v in live.itertuples()}
    for i, b in enumerate(rows[:-1] if not strict else rows):
        base = b["source_date"]
        if base < "2023-05-12":
            continue
        if strict and base not in anchors:
            continue
        if not strict and (base > END or rows[i + 1]["source_date"] > END):
            continue
        price = b["price_lbp_20l"]
        if strict:
            r = anchors[base]
            now = datetime.fromisoformat(r.origin).astimezone(TZ)
            y = r.actual_step
            target = r.target
            assert price == r.base
        else:
            now = (datetime.fromisoformat(base) + timedelta(days=1, hours=3)).replace(
                tzinfo=TZ
            )
            target = rows[i + 1]["source_date"]
            if (
                target <= now.date().isoformat()
                or (datetime.fromisoformat(target) - datetime.fromisoformat(base)).days
                > 14
            ):
                continue
            if not price or not rows[i + 1]["price_lbp_20l"]:
                continue
            y = rows[i + 1]["price_lbp_20l"] - price
        prev = rows[i - 1]
        if (
            not prev["price_lbp_20l"]
            or (
                datetime.fromisoformat(base)
                - datetime.fromisoformat(prev["source_date"])
            ).days
            > 14
        ):
            continue
        day = now.date().isoformat()
        at = now.astimezone(ZoneInfo("UTC")).isoformat()
        pair = [bench(day, x, at, delay or 3, strict) for x in (ny, br)]
        if any(x is None for x in pair):
            continue
        (a, date), (oil, odate) = pair
        if strict:
            assert (
                r.nyh_gasoline_observation_date == date
                and r.brent_spot_observation_date == odate
            )
            assert abs(r.nyh_gasoline_value - a[-1]) < 1e-6
        lag = price - prev["price_lbp_20l"]
        costs_n = costs(a, date, day, base)
        costs_b = costs(oil, odate, day, base)
        row = dict(
            base_date=base,
            day=day,
            target=target,
            base=price,
            lag=lag,
            y=y,
            target_status=rows[i + 1]["verification_status"]
            if i + 1 < len(rows)
            else None,
            gap=(
                datetime.fromisoformat(base)
                - datetime.fromisoformat(prev["source_date"])
            ).days,
            age=(datetime.fromisoformat(day) - datetime.fromisoformat(date)).days,
            volatility=np.std(np.diff(a[-11:])) * COST,
            quote=date,
            **{"NY" + str(k): v for k, v in costs_n.items()},
            **{"Brent" + str(k): v for k, v in costs_b.items()},
            crack5=COST * ((a[-1] - a[-6]) - (oil[-1] - oil[-6]))
            if date == odate
            else np.nan,
            **{
                "block" + str(j): COST * (a[-1 - 5 * j] - a[-6 - 5 * j])
                for j in range(3)
            },
        )
        if delay == 0 and not strict:
            pass
        elif strict:
            row.update(G_hybrid=r.predicted_step, forecast_id=r.id)
        else:
            frame = features_at(rows, i, now, mk, mk.config)
            if frame is None:
                continue
            row["frame"] = frame
        dataset.append(row)
    return pd.DataFrame(dataset)


def ridge(x, y, test, alpha):
    mu = x.mean(0)
    s = x.std(0).clip(1)
    z = (x - mu) / s
    beta = np.linalg.solve(z.T @ z + alpha * np.eye(z.shape[1]), z.T @ (y - y.mean()))
    return y.mean() + ((test - mu) / s) @ beta


def tune(x, y, test):
    # Three non-overlapping validation blocks ending before the outer origin.
    losses = {}
    for alpha in (1, 10, 100, 1000):
        errors = []
        for i in range(len(y) - 30, len(y), 10):
            errors.extend(
                abs(y[i : i + 10] - ridge(x[:i], y[:i], x[i : i + 10], alpha))
            )
        losses[alpha] = np.mean(errors)
    a = min(losses, key=losses.get)
    return ridge(x, y, test, a), a


def state(y):
    mean, p = 0.0, 1.0
    for x in y:
        p += 0.04
        k = p / (1 + p)
        mean += k * (x - mean)
        p *= 1 - k
    return mean


def candidate(tr, r):
    features = ["lag", "block0", "block1", "block2", "age", "gap"]
    x = tr[features].values.astype(float)
    v = r[features].values.astype(float)
    y = tr.y.values.astype(float)
    pred, alpha = tune(x, y, v)
    roll, a2 = tune(x[-80:], y[-80:], v)
    u = x.mean(axis=0)
    scale = x.std(axis=0).clip(1.0)
    z = (x - u) / scale
    t = ((v - u) / scale)[None]

    def fit(model):
        return 1000 * model.fit(z, y / 1000).predict(t)[0]

    extra = ["lag", "NY5", "NY15", "Brent5", "crack5", "volatility", "gap", "age"]
    ex = tr.dropna(subset=extra)
    econ = (
        ridge(ex[extra].values, ex.y.values, r[extra].values.astype(float), 100)
        if pd.notna(r.crack5)
        else np.nan
    )
    models = dict(
        persistence=0,
        repeat=r.lag,
        drift=np.median(y[-12:]),
        kalman=state(y),
        nested=pred,
        rolling80=roll,
        half_ridge=pred * 0.5,
        robust=fit(HuberRegressor(epsilon=1.35, max_iter=400)),
        elastic=fit(ElasticNet(alpha=0.5, l1_ratio=0.25)),
        crack_ridge=econ,
        small_tree=fit(
            HistGradientBoostingRegressor(
                max_iter=35,
                max_leaf_nodes=4,
                min_samples_leaf=25,
                random_state=12,
                early_stopping=False,
                loss="absolute_error",
            )
        ),
        damped_lag=0.5 * r.lag,
        regime=0.5 * r.lag if abs(r.lag) > np.median(abs(y[-40:])) else 0,
        cost_pool=0.25 * r.NY15 + 0.25 * r.lag,
        **{k: r[k] for k in r.index if k.startswith(("NY", "Brent"))},
    )
    return models, alpha, a2


def run(base, out):
    c = read(base / "data/lebanon_fuel.sqlite")
    rows, _ = prices(c)
    m = market_data(c)
    h = pd.read_csv(out / "history.csv")
    live = h[
        (h.book == "public")
        & (h.horizon == "decision_1")
        & h.version.str.startswith("part3-fbd")
        & ((h.timely == True) | (h.anchor == "2026-12-18"))
    ].drop_duplicates("anchor")
    live = pd.concat([live[live.anchor < "2026-12-18"], h[h.id == 46188]])
    actual = panel(rows, m, 3, live)
    # Historical training file obtainable before the first tested issue. Do
    # not let later MOEW corrections or backfilled status filter its sample.
    ipt = [
        dict(x)
        for x in c.execute(
            """select source_date,case when count(distinct price_lbp_20l)=1
            then max(price_lbp_20l) end price_lbp_20l,'supplier' verification_status
            from observations where source_id='ipt' and first_retrieved_at<? and is_valid=1
            and source_date<=? group by source_date order by source_date""",
            (live.origin.min(), END),
        )
    ]
    strict_tr = panel(ipt, m[m.first_seen_at < live.origin.min()], 0)
    strict_tr.to_csv(out / "training_available.csv", index=False)
    for r in actual.itertuples():
        inputs = json.loads(
            read(base / "data/forecast_ledger.sqlite")
            .execute(
                "select payload_json from snapshots s join forecasts f on s.id=f.snapshot_id where f.id=?",
                (r.forecast_id,),
            )
            .fetchone()[0]
        )["inputs"]
        prior = update_records(inputs["prior_domestic_records"])
        assert prior[-1]["price_lbp_20l"] - prior[-2]["price_lbp_20l"] == r.lag
        assert (
            datetime.fromisoformat(prior[-1]["source_date"])
            - datetime.fromisoformat(prior[-2]["source_date"])
        ).days == r.gap
        assert all(
            x["version_known_at"] < live[live.id == r.forecast_id].origin.iloc[0]
            for x in prior
            if x.get("version_known_at")
        )
    frozen = load_frozen_bundle(
        ROOT, ROOT / "data/models/part5/stabilized_fx_2023_2026/decision_1"
    )
    rec = []
    for delay in [3, 1, 6]:
        hist = panel(rows, m, delay)
        print(delay, len(hist), flush=True)
        ev = hist[hist.day >= CUT].copy()
        fr = pd.DataFrame(ev.frame.tolist()).assign(horizon="decision_1")
        for f, model in frozen["models"].items():
            try:
                ev[f] = model.predict(fr)
            except (KeyError, ValueError) as e:
                print(f, str(e)[:120])
        assert "G_hybrid" in ev
        hist.drop(columns="frame").to_csv(out / f"design{delay}.csv", index=False)
        for window, block in [("conditional", ev), ("issued_inputs", actual)]:
            if window == "issued_inputs" and delay != 3:
                continue
            past = []
            for _, r in block.iterrows():
                # Last label available next midnight. Strict use freezes fitting before deployment.
                tr = (
                    strict_tr
                    if window == "issued_inputs"
                    else hist[hist.target < r.day]
                )
                assert tr.target.max() < r.day
                preds, a, b = candidate(tr, r)
                if window == "conditional":
                    for f in frozen["models"]:
                        if f in ev:
                            preds[f] = r[f]
                preds["G_hybrid"] = r.G_hybrid
                residual = [v["y"] - v["G_hybrid"] for v in past if v["target"] < r.day]
                preds["G_bias"] = r.G_hybrid + (
                    np.median(residual[-12:]) if len(residual) >= 5 else 0
                )
                for name, delta in preds.items():
                    rec.append(
                        {
                            "sample": window,
                            "delay": delay,
                            "base_date": r.base_date,
                            "day": r.day,
                            "target": r.target,
                            "period": (
                                "live"
                                if window == "issued_inputs"
                                else "test"
                                if r.day >= TEST
                                else "development"
                            ),
                            "model": name,
                            "base": r.base,
                            "predicted": r.base + delta,
                            "actual": r.base + r.y,
                            "quote": r.quote,
                            "target_status": r.target_status,
                            "train_n": len(tr),
                            "max_mature": tr.target.max(),
                            "alpha": a,
                            "rolling_alpha": b,
                            "volatility": r.volatility,
                            "age": r.age,
                            "active": r.base + r.G_hybrid,
                        }
                    )
                past.append(r)
    result = decorate(pd.DataFrame(rec))
    result.to_csv(out / "experiments.csv", index=False)
    print(
        result[(result.delay == 3)]
        .groupby(["model", "period"])
        .absolute_error.mean()
        .unstack()
        .round()
        .to_string()
    )


if __name__ == "__main__":
    run(*map(Path, sys.argv[1:]))
