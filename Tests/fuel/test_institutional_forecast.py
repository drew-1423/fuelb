"""Regression cases for historical replay policies. Inputs are deliberately synthetic."""
from datetime import date
from pathlib import Path
import numpy as np
import pandas as pd

from research.institutional.panel import Quotes, build
from research.institutional.walk import weighted_fit

def test_projection_does_not_read_the_next_realized_quote(tmp_path):
    p=tmp_path/"nyh_gasoline.csv"
    idx=pd.bdate_range("2026-01-01","2026-02-15")
    def prices(shock):
        rows=pd.DataFrame({"day":idx.strftime("%Y-%m-%d"),"assumed_available":idx.strftime("%Y-%m-%dT23:59:59Z"),
                           "value":np.arange(len(idx),dtype=float)+50})
        rows.loc[rows.day>="2026-01-20","value"]+=shock
        rows.to_csv(p,index=False)
        return Quotes(p)
    a,b=prices(0),prices(9000)
    now,endpoint=date(2026,1,20),date(2026,1,27)
    assert a.mean(now,15,endpoint)==b.mean(now,15,endpoint)
    assert a.mean(now,15)!=a.mean(now,15,endpoint)
    assert b.mean(endpoint,15)>a.mean(endpoint,15)

def test_nonnegative_lag_cannot_flip_to_fit_a_reversed_placebo():
    x=np.arange(50,dtype=float)
    t=pd.DataFrame({"anchor":[str(k) for k in x],"x":x,"truth":-x})
    raw=weighted_fit(t,["x"])
    constrained=weighted_fit(t,["x"],["x"])
    assert raw[1][0]<-.5
    assert 0<=constrained[1][0]<1e-8

def test_archive_gap_and_dispute_are_never_bridged(tmp_path):
    table=pd.DataFrame({"day":["2025-02-03","2025-02-06","2025-02-09","2025-02-12","2025-03-18"],
                       "price":[102,103,104,105,106],"status":["government_archive","conflict","government_archive","government_archive","government_archive"],
                       "index":range(5),"revision":range(5)})
    table.to_csv(tmp_path/"public_decisions.csv",index=False)
    idx=pd.bdate_range("2024-12-01","2025-03-19")
    prices=pd.DataFrame({"day":idx.strftime("%Y-%m-%d"),"assumed_available":idx.strftime("%Y-%m-%dT23:59:59Z"),"value":100.})
    for name in ["nyh_gasoline","brent_spot","eurusd","italy_gasoline_ex_tax","greece_gasoline_ex_tax"]:
        prices.to_csv(tmp_path/(name+".csv"),index=False)
    pd.DataFrame(columns=["horizon","origin","anchor","hybrid","structural","residual","sealed_ridge"]).to_csv(tmp_path/"archive_frozen.csv",index=False)
    _,audit,_=build(tmp_path)
    first=audit[(audit.anchor=="2025-02-03")&(audit.horizon=="decision_2")].iloc[0]
    gap=audit[(audit.anchor=="2025-02-12")&(audit.horizon=="decision_1")].iloc[0]
    assert first.reason=="conflict_or_unconfirmed_price_on_path"
    assert gap.reason=="path_gap_above_14_days"
