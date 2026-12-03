"""Retrospective replay with independently dated reporting. Never edits source records."""
from datetime import date, datetime, time, timedelta
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from zipfile import ZipFile
import numpy as np
import pandas as pd
from research.institutional.archive import table
from lebanon_fuel.automation import publication
from lebanon_fuel.domain import beirut_wall_time
from lebanon_fuel.forecasting.data import MarketFeatures, features_at
from lebanon_fuel.forecasting.pipeline import load_bundle
from lebanon_fuel.market.store import MarketStore
from lebanon_fuel.validation.live_score import update_records
from research.mediterranean_reassessment.study import read_db

def main(public, out):
    root=Path.cwd()
    cfg=json.loads((root/"config/forecasting_research.json").read_text())
    cfg["target_statuses"] += ["provisional_corroborated","research_press_agreement"]
    refs=pd.read_csv(Path(__file__).with_name("press_references.csv")).set_index("day")
    with TemporaryDirectory() as tmp:
        base=Path(tmp)
        manifest=json.loads((public/"reports/operations/published_storage.json").read_text())
        publication.hydrate(manifest,base,database_only=True)
        with read_db(base/"data/lebanon_fuel.sqlite") as db:
            records=[dict(json.loads(row["payload_json"]),source_date=row["source_date"],revision_id=row["id"])
                     for row in db.execute("SELECT * FROM current_decisions ORDER BY source_date")]
            s=MarketStore.__new__(MarketStore)
            s.db=db
            market=MarketFeatures(s,cfg)
    events=update_records(records)
    for r in events:
        key=r["source_date"]
        if key in refs.index:
            ext=refs.loc[key]
            assert r["price_lbp_20l"]==ext["price"]
            if ext.reference_status=="matched_date_only" and r["verification_status"] in {"supplier_observed","provisional_corroborated"}:
                r["verification_status"]="research_press_agreement"
    points=[]
    for i,r in enumerate(events[:-1]):
        day=date.fromisoformat(r["source_date"])
        if day<date(2026,9,29):
            continue
        gap=(date.fromisoformat(events[i+1]["source_date"])-day).days
        for t in range(1,min(14,gap)+1):
            origin=beirut_wall_time(day+timedelta(days=t),time(3))
            point=features_at(events[:i+1],i,origin,market,cfg)
            if point and all(np.isfinite(point.get(k,np.nan)) for k in ("x_domestic_change_lag1","x_structural_delta_lbp_20l","x_nyh_gasoline_value","x_brent_spot_value")):
                points.append(dict(point,origin=origin.date().isoformat(),anchor=day.isoformat(),offset=t))
    frame=pd.DataFrame(points)
    with ZipFile(root/"research/prospective_shadow/seed.zip") as seed:
        simple=json.loads(seed.read("experiment.json"))["ridge"]
    policy=json.loads((root/"config/live_forecasting.json").read_text())
    rows=[]
    for c in policy["quantitative_candidates"]:
        h=c["horizon"]
        view=frame[frame.offset.eq(1)] if h.startswith("decision") else frame
        model=load_bundle(root/c["path"],expected_sha256=c["artifact_sha256"])["models"]["G_hybrid"]
        prediction=model.predict(view)
        ridge=simple["intercept"]+view[simple["features"]].to_numpy()@np.array(simple["coefficients"])
        rows.extend((h,o,a,p,s if h=="decision_1" and np.isfinite(s) else "") for o,a,p,s
                    in zip(view.origin,view.anchor,prediction,ridge))
    table(out/"press_frozen.csv",rows,["horizon","origin","anchor","hybrid","sealed_ridge"])

if __name__=="__main__":
    main(Path(sys.argv[1]),Path(sys.argv[2]))
