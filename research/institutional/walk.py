"""Expanding quarterly, maturity-purged comparisons. All targets are changes in percent of anchor."""
from collections import Counter
from pathlib import Path
import json
import sys
import warnings
import numpy as np
import pandas as pd
from scipy.optimize import lsq_linear
from statsmodels.tsa.stattools import adfuller, coint
from research.institutional.panel import build, HORIZONS

DESIGNS = {
    "simple_ridge": (["delta","lag0","brent5","now5"], []),
    "direct5": (["now5"], ["now5"]),
    "roll15": (["roll15"], ["roll15"]),
    "distributed": (["delta","lag0","lag1","lag2"], ["lag0","lag1","lag2"]),
    "no_momentum": (["lag0","lag1","lag2"], ["lag0","lag1","lag2"]),
    "asymmetry": (["delta","up","down"], ["up","down"]),
    "local_regime": (["delta","roll15"], ["roll15"]),
    "ecm": (["delta","roll15","disequilibrium"], ["roll15"]),
    "regional": (["delta","roll15","it","gr","euro"], ["roll15"]),
    "event_size": (["delta","roll15"], ["roll15"]),
}
CANDIDATES = ["zero","last","scaled","simple_ridge","direct5","roll15","physical","distributed","no_momentum",
              "asymmetry","local_regime","adaptive","ecm","regional","event_model","equal_pool","hybrid","structural","sealed_ridge"]

def weighted_fit(train, cols, positive=(), negative=()):
    subset=train.dropna(subset=cols+["truth"]).copy()
    if subset.anchor.nunique()<32:
        return None
    # Only already matured observations may affect the weight of an anchor.
    weight=1/subset.groupby("anchor").anchor.transform("size").to_numpy(float)
    x=subset[cols].to_numpy(float)
    center=np.average(x,axis=0,weights=weight)
    scale=np.sqrt(np.average((x-center)**2,axis=0,weights=weight))
    scale=np.where(scale<1e-7,1.,scale)
    z=np.column_stack((np.ones(len(x)),(x-center)/scale))
    width=len(cols)+1
    design=np.vstack((z*np.sqrt(weight)[:,None],np.diag([0]+[np.sqrt(5)]*len(cols))))
    target=np.r_[subset.truth.to_numpy()*np.sqrt(weight),np.zeros(width)]
    low=[-np.inf]+[0. if c in positive else -np.inf for c in cols]
    high=[np.inf]+[0. if c in negative else np.inf for c in cols]
    fit=lsq_linear(design,target,bounds=(low,high))
    if not fit.success:
        return None
    coef=fit.x[1:]/scale
    return float(fit.x[0]-center@coef),coef,subset.anchor.nunique()

def predict(fit, test, cols):
    if fit is None:
        return np.full(len(test),np.nan)
    return fit[0]+test[cols].to_numpy(float)@fit[1]

def adaptive_state(train,test):
    cols=["delta","roll15"]
    # A dynamic linear regression with covariance inflation. One fresh measurement per anchor.
    t=train.dropna(subset=cols).sort_values(["maturity","origin"]).drop_duplicates("anchor",keep="first")
    if len(t)<32:
        return np.full(len(test),np.nan)
    beta=np.array([0.,.4,.3])
    covariance=np.eye(3)*4
    for row in t.itertuples():
        observation=np.array([1.,row.delta,row.roll15])
        covariance=covariance/.98
        gain=covariance@observation/(1+observation@covariance@observation)
        beta=beta+gain*(row.truth-observation@beta)
        covariance=(np.eye(3)-np.outer(gain,observation))@covariance
    return beta[0]+test[cols].to_numpy()@beta[1:]

def equilibrium(train):
    # Only complete successive months of independent anchor levels from a single regime.
    t=train.dropna(subset=["base","price15"]).sort_values("origin").drop_duplicates("anchor")
    if t.empty:
        return None,dict(months=0,gate="empty")
    t=t.set_index(pd.to_datetime(t.anchor)).resample("ME")[["base","price15"]].last()
    missing=t.isna().any(axis=1)
    t=t[missing.cumsum()==missing.cumsum().iloc[-1]].dropna()
    result={"months":len(t),"gate":"fewer_than_36_contiguous_months"}
    if len(t)<36:
        return None,result
    p,x=np.log(t.base.to_numpy()),np.log(t.price15.to_numpy())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        try:
            level=[adfuller(v,maxlag=1,autolag=None)[1] for v in (p,x)]
            diff=[adfuller(np.diff(v),maxlag=1,autolag=None)[1] for v in (p,x)]
            pc=float(coint(p,x,maxlag=1,autolag=None)[1])
        except (ValueError,np.linalg.LinAlgError):
            return None,dict(months=len(t),gate="degenerate_level_series")
    ok=min(level)>.05 and max(diff)<.05 and pc<.05
    result.update(level_adf=level,diff_adf=diff,cointegration_p=pc,gate="passed" if ok else "no_stable_I1_equilibrium")
    return (np.polyfit(x,p,1) if ok else None),result

def predict_fold(train,test,h,cutoff,receipts):
    pred=pd.DataFrame(index=test.index)
    local=test.regime.iloc[0]
    old=train[train.regime==local]
    ec,screen=equilibrium(old)
    receipts["ecm"].append(dict(h=h,regime=local,cutoff=cutoff,**screen))
    pred["zero"]=0.
    pred["last"]=test["last"]
    pred["scaled"]=test["scaled"]
    pred["physical"]=test.physical*(1 if h.startswith("decision") else test.timing)
    for k,(cols,pos) in DESIGNS.items():
        t=train
        v=test
        if k=="local_regime" or k=="ecm":
            t=old
        if k=="event_size":
            t=train[train.events>0]
        if k=="ecm":
            if ec is None:
                pred[k]=np.nan
                continue
            t=t.assign(disequilibrium=100*(np.log(t.base)-(ec[1]+ec[0]*np.log(t.price15))))
            v=v.assign(disequilibrium=100*(np.log(v.base)-(ec[1]+ec[0]*np.log(v.price15))))
        fit=weighted_fit(t,cols,pos,["disequilibrium"] if k=="ecm" else [])
        values=predict(fit,v,cols)
        if k=="event_size":
            pred["event_model"]=values*(1 if h.startswith("decision") else test.timing)
        else:
            pred[k]=values
        if k in ("roll15","local_regime") and fit is not None and cutoff>="2026-04":
            receipts["coefficients"].append(dict(horizon=h,cutoff=cutoff,regime=local,model=k,columns=cols,
                intercept=fit[0],coef=list(fit[1]),training_anchors=fit[2],last_maturity=t.maturity.max()))
    pred["adaptive"]=adaptive_state(train,test)
    pred["equal_pool"]=(pred["event_model"]+pred["distributed"])/2
    for k in ("hybrid","structural","sealed_ridge"):
        pred[k]=test[k]
    return pred

def walk(frame,cohort):
    # Broader training/evaluation is expressly a dated supplier-sensitivity experiment.
    mask=frame.cohort.eq("primary") if cohort=="primary" else np.ones(len(frame),dtype=bool)
    t=frame[mask].sort_values("origin").copy()
    t["quarter"]=pd.to_datetime(t.origin).dt.to_period("Q").dt.start_time.dt.strftime("%Y-%m-%d")
    t["up"]=t.roll15.clip(lower=0)
    t["down"]=t.roll15.clip(upper=0)
    receipts={"ecm":[],"coefficients":[]}
    parts=[]
    for h,g in t.groupby("horizon",sort=False):
        for (quarter,regime),test in g.groupby(["quarter","regime"],sort=True):
            cutoff=test.origin.min()
            train=g[(g.maturity<cutoff)&(g.origin<cutoff)]
            assert train.empty or train.maturity.max()<cutoff
            pred=predict_fold(train,test,h,cutoff,receipts)
            obs=test[["horizon","origin","anchor","target","regime","cohort","maturity","base","truth","delta",
                      "events","age","timing","cross_break","prev_strict"]].copy()
            obs["train_anchors"]=train.anchor.nunique()
            parts.append(pd.concat([obs,pred],axis=1))
    return pd.concat(parts,ignore_index=True),receipts

def score(df,k):
    a=df.dropna(subset=[k,"truth"])
    if a.empty:
        return {"n":0}
    truth=a.truth.to_numpy()
    point=a[k].to_numpy()
    factor=a.base.to_numpy()/100
    err=(point-truth)*factor
    deadband=3000
    direction=lambda x:np.where(x>deadband,1,np.where(x < -deadband,-1,0))
    return dict(n=len(a),anchors=a.anchor.nunique(),mae_pct=float(np.abs(point-truth).mean()),mae=float(np.abs(err).mean()),
                rmse=float(np.sqrt(np.mean(err**2))),bias=float(err.mean()),p90=float(np.quantile(np.abs(err),.9)),
                direction=float(np.mean(direction(point*factor)==direction(truth*factor))),
                median_step=float(np.median(np.abs(np.diff(point*factor)))) if len(a)>1 else None)

def summarize(rows):
    out=[]
    for h,g in rows.groupby("horizon"):
        # Keep the full counted cohort and distinguish each comparator-specific support.
        for scope,sub in [("all",g),*g.groupby("regime")]:
            for k in CANDIDATES:
                if k not in sub:
                    continue
                for comparator in (["zero"] if k=="hybrid" else ["zero","hybrid"]):
                    pair=sub.dropna(subset=[k,comparator]).sort_values("origin")
                    m=score(pair,k)
                    other=score(pair,comparator)
                    out.append(dict(h=h,scope=scope,model=k,control=comparator,opportunities=len(sub),
                        gain=(1-m["mae_pct"]/other["mae_pct"] if other.get("mae_pct",0)>0 else None),
                        gain_lbp=(1-m["mae"]/other["mae"] if other.get("mae",0)>0 else None),**m))
    return out

def main(dest):
    frame, audit, raw=build(dest)
    audit.to_csv(dest/"every_opportunity.csv.gz",index=False,compression={"method":"gzip","mtime":0})
    for cohort in ("primary","supplier_sensitivity"):
        rows,book=walk(frame,cohort)
        rows.to_csv(dest/(cohort+"_predictions.csv.gz"),index=False,compression={"method":"gzip","mtime":0})
        (dest/(cohort+"_scores.json")).write_text(json.dumps(summarize(rows),allow_nan=False,separators=(",",":")))
        (dest/(cohort+"_fits.json")).write_text(json.dumps(book,allow_nan=False,separators=(",",":")))
    counts=audit.fillna("none").groupby(["horizon","reason","cohort"]).size().reset_index(name="n")
    counts.to_csv(dest/"eligibility.csv",index=False)
    frame[frame.origin>="2026-09-01"].to_csv(dest/"recent_panel.csv",index=False)
    print(f"{len(raw)} revisions, {len(audit)} opportunities and {len(frame)} supported retrospective outcomes")

if __name__=="__main__":
    main(Path(sys.argv[1]))
