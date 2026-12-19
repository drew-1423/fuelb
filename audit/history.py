"""Read-only ledger reconciliation. All matches are conditional diagnostics."""

import json
import sqlite3
import sys
from collections import Counter
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
from bs4 import BeautifulSoup
from lebanon_fuel.validation.ledger import ForecastLedger, hashed
from lebanon_fuel.validation.live_score import update_records

ROOT = Path(__file__).resolve().parents[1]
TZ = ZoneInfo("Asia/Beirut")
ASOF = "2026-12-19T20:48:59+00:00"


def read(p):
    c = sqlite3.connect(p.resolve().as_uri() + "?immutable=1", uri=True)
    c.row_factory = sqlite3.Row
    assert c.execute("pragma integrity_check").fetchone()[0] == "ok"
    return c


def prices(c):
    vs = [
        dict(json.loads(r["payload_json"]), revision_id=r["id"], known=r["created_at"])
        for r in c.execute("select * from decision_versions order by source_date,id")
    ]
    latest = {x["source_date"]: x for x in vs}
    return update_records(list(latest.values())), vs


def direction(v):
    return np.where(np.abs(v) <= 3000, 0, np.sign(v))


def decorate(df):
    df = df.copy()
    df["error"] = df.predicted - df.actual
    df["absolute_error"] = abs(df.error)
    df["absolute_pct"] = 100 * df.absolute_error / df.actual
    df["predicted_step"] = df.predicted - df.base
    df["actual_step"] = df.actual - df.base
    df["direction"] = direction(df.actual_step)
    df["call"] = direction(df.predicted_step)
    df["persistence_error"] = abs(df.actual_step)
    df["large"] = df.persistence_error >= 40000
    return df


def observed(rows, r):
    # Calendar proxy only after another dated observation witnesses passage.
    if not r["anchor"]:
        return {}
    day = r["anchor"]
    future = [x for x in rows if x["source_date"] > day]
    clock = datetime.fromisoformat(r["receipt"] or r["issued"]).astimezone(TZ)
    isday = r["horizon"].startswith("day")
    if isday:
        if not r["endpoint"]:
            return {}
        end = datetime.fromisoformat(r["endpoint"]).astimezone(TZ)
        if end <= clock or end >= datetime.fromisoformat(ASOF):
            return {}
        target = end.date().isoformat()
        if not future or future[-1]["source_date"] <= target:
            return {}
        value = next(x for x in reversed(rows) if x["source_date"] <= target)
    else:
        k = int(r["horizon"].split("_")[-1])
        if len(future) < k:
            return {}
        value = future[k - 1]
        target = value["source_date"]
    ok = clock.date().isoformat() < (future[0]["source_date"] if future else target)
    data = {
        "target": target,
        "price_date": value["source_date"],
        "actual": value["price_lbp_20l"],
        "evidence": value["verification_status"],
        "source": value["source_url"],
        "actual_revision": value["revision_id"],
        "official_number": "|".join(map(str, value.get("decision_numbers", []))),
        "timely": ok,
        "days": (datetime.fromisoformat(target).date() - clock.date()).days,
        "basis": "calendar EOD proxy" if isday else "record sequence",
    }
    return data


def audit_ledger(file, kind, out, known):
    ledger = ForecastLedger(file, readonly=True)
    c = ledger.db
    print(kind, ledger.integrity())
    ev = pd.read_sql_query(
        """select e.*,o.decision_key,o.available_at,o.price,o.source_revision_id,o.source_url,
                        o.verification_status from evaluations e join outcomes o on e.outcome_id=o.id
                        where kind!='research_replay' order by e.id""",
        c,
    )
    ev.to_csv(out / (kind + "_evaluations.csv"), index=False)
    match = pd.read_sql_query("select * from match_attempts order by id", c)
    match.to_csv(out / (kind + "_attempts.csv"), index=False)
    last = {int(x.forecast_id): x.status for x in match.itertuples()}
    evals = {k: v for k, v in ev.groupby("forecast_id")}
    snap = {}
    for row in c.execute(
        "select * from snapshots where mode!='retrospective_research'"
    ):
        s = json.loads(row["payload_json"])
        assert hashed(s) == row["id"]
        z = s["inputs"]
        a = z.get("anchor") or {}
        o = s["origin"]
        times = [a.get("version_known_at") or a.get("retrieved_at")]
        info = {
            "anchor_known": times[0],
            "anchor_status": a.get("verification_status"),
            "anchor_revision": a.get("revision_id"),
        }
        for name, v in (z.get("available_market_inputs") or {}).items():
            if not isinstance(v, dict):
                continue
            times.extend(
                v.get(k) for k in ("available_at", "first_seen_at", "retrieved_at")
            )
            if name in ("brent_spot", "nyh_gasoline"):
                info.update(
                    {
                        name + "_" + k: v.get(k)
                        for k in (
                            "observation_date",
                            "first_seen_at",
                            "value",
                            "unit",
                            "capture_id",
                        )
                    }
                )
        ids = z.get("market_observation_ids", {})
        if isinstance(ids, dict):
            flat = {n for v in ids.values() for n in (v or [])}
            info["market_ids_unresolved"] = len(flat - known.keys())
            times.extend(known[n] for n in flat if n in known)
        prior = z.get("prior_domestic_records", [])
        times.extend(x.get("version_known_at") for x in prior)
        info["prior_revisions"] = "|".join(str(x.get("revision_id")) for x in prior)
        info["checked_clock_violations"] = sum(
            datetime.fromisoformat(t) > datetime.fromisoformat(o) for t in times if t
        )
        snap[row["id"]] = info
    for x in c.execute(
        "select * from forecasts where mode!='retrospective_research' order by id"
    ):
        t = json.loads(x["target_json"])
        a = t.get("base_source_date") or t.get("conditional_anchor_source_date")
        model = t.get("family") or (
            x["model_version"][65:] if kind == "competition" else x["model_version"]
        )
        v = evals.get(x["id"])
        yield dict(
            book=kind,
            id=x["id"],
            run=x["run_id"],
            model=model,
            version=x["model_version"],
            snapshot=x["snapshot_id"],
            issued=x["created_at"],
            origin=x["origin"],
            receipt=None,
            horizon=x["horizon"],
            anchor=a,
            expected=t.get("decision_date"),
            endpoint=t.get("endpoint"),
            base=x["base_price"],
            status=x["status"],
            predicted=x["predicted_price"],
            reason=x["reason_json"],
            last_attempt=last.get(x["id"]),
            evaluations=0 if v is None else len(v),
            settled=None if v is None else v.price.iloc[-1],
            interval_low=x["interval_low"],
            interval_high=x["interval_high"],
            probabilities=x["probabilities_json"],
            **snap[x["snapshot_id"]],
            **{
                k: u
                for k, u in (t.get("driver_contributions") or {}).items()
                if isinstance(u, (int, float))
            },
        )
    ledger.close()


def finish(records, rows):
    result = []
    for r in records:
        v = observed(rows, r)
        result.append(dict(r, **v))
    d = decorate(pd.DataFrame(result)).sort_values("issued")
    # Later refreshes retain their own IDs. They do not overwrite earlier calls.
    groups = d.groupby(["book", "horizon", "anchor", "model"], dropna=False)
    d["next_issue"] = groups.issued.shift(-1)
    d["revision_lbp"] = groups.predicted.shift(-1) - d.predicted
    d["certified"] = False
    return d


def main(base, out):
    out.mkdir(exist_ok=True, parents=True)
    c = read(base / "data/lebanon_fuel.sqlite")
    rows, vs = prices(c)
    pd.DataFrame(vs).to_csv(out / "price_versions.csv", index=False)
    obs = pd.read_sql_query("select * from observations", c)
    obs[obs.source_date >= "2026-11-01"].to_csv(out / "recent_sources.csv", index=False)
    for table in ("market_observations", "collection_runs"):
        d = pd.read_sql_query("select * from " + table, c)
        if table == "market_observations":
            known = dict(zip(d.id, d.first_seen_at))
            d["delay_days"] = (
                pd.to_datetime(d.first_seen_at, utc=True, format="mixed")
                - pd.to_datetime(d.observation_date, utc=True)
            ).dt.total_seconds() / 86400
            d[d.duplicated(["series_id", "observation_date"], keep=False)].to_csv(
                out / "vintages.csv", index=False
            )
            d = d.groupby("series_id").agg(
                rows=("id", "size"),
                dates=("observation_date", "nunique"),
                valid=("valid", "sum"),
                latest=("observation_date", "max"),
                last_first_seen=("first_seen_at", "max"),
                clock=("publication_timestamp", "count"),
                unit=("unit", "last"),
            )
            d.to_csv(out / "markets.csv")
        else:
            d.groupby(["source_id", "status"]).size().to_csv(out / "collections.csv")
    checks = []
    for r in c.execute("select distinct raw_path,sha256 from captures"):
        p = base / r[0]
        checks.append(
            [r[0], r[1], p.is_file() and sha256(p.read_bytes()).hexdigest() == r[1]]
        )
    pd.DataFrame(checks, columns=["path", "digest", "matched"]).to_csv(
        out / "capture_checks.csv", index=False
    )
    print("captures", Counter(x[-1] for x in checks))
    path = c.execute(
        "select raw_path from captures where source_id='ministry' and url like '%pricesCtrl.php' order by id desc limit 1"
    ).fetchone()[0]
    soup = BeautifulSoup(
        json.loads((base / path).read_text(encoding="utf-8-sig"))["html"], "html.parser"
    )
    pd.DataFrame(
        [
            [td.get_text(strip=True) for td in tr.select("td")[:4]]
            for tr in soup.select("tbody tr")
        ],
        columns=["date_ar", "decision", "grade95", "grade98"],
    ).to_csv(out / "ministry_latest.csv", index=False)
    books = [
        ("public", base / "data/forecast_ledger.sqlite"),
        ("competition", base / "competition.sqlite"),
    ]
    d = finish([r for k, f in books for r in audit_ledger(f, k, out, known)], rows)
    assert not ((d.settled - d.actual).abs() > 0).any()
    d.to_csv(out / "history.csv", index=False)
    print(
        d.groupby(["book", "status"]).size(),
        d.checked_clock_violations.value_counts(),
        d.market_ids_unresolved.describe(),
    )
    print(
        d[(d.horizon == "decision_1") & (d.book == "public") & d.predicted.notna()]
        .drop_duplicates("anchor")[
            [
                "anchor",
                "id",
                "model",
                "predicted_step",
                "actual_step",
                "error",
                "commodity_pass_through",
                "lagged_domestic_momentum",
            ]
        ]
        .round()
        .to_string(index=False)
    )


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))
