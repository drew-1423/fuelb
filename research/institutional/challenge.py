"""Third-round probes chosen after observing the long-history contest."""
import json
from pathlib import Path
import sys
import warnings
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy.stats import norm
from research.institutional.panel import build,HORIZONS
from research.institutional.walk import score

CORE=["zero","last","scaled","simple_ridge","roll15","distributed","no_momentum","asymmetry","event_model","adaptive","equal_pool"]
FIXED=["physical","event_model","distributed","timing_gate","past_selector"]
FAMILY=8*len(FIXED)*2

def fixed_support(df, models):
    return df.dropna(subset=models).sort_values("origin")

def fractional_gain(g,k,control):
    a=np.abs(g[k]-g.truth)
    b=np.abs(g[control]-g.truth)
    return None if b.mean()<=0 else 1-a.mean()/b.mean()

def block_inference(df,k,control,width):
    g=fixed_support(df,[k,control])
    if g.empty:
        return dict(n=0,blocks=0)
    # Equal total weight per base. Keep the entire anchor in one calendar block.
    b=np.abs(g[control]-g.truth)
    diff=b-np.abs(g[k]-g.truth)
    blocks=(pd.to_datetime(g.anchor)-pd.Timestamp("2000-01-01")).dt.days//width
    per=pd.DataFrame(dict(block=blocks,anchor=g.anchor,b=b,d=diff)).groupby(["block","anchor"]).mean()
    sums=per.groupby("block").sum().to_numpy()
    denominator=sums[:,0].sum()
    if denominator<=0:return dict(n=len(g),blocks=len(sums))
    gain=sums[:,1].sum()/denominator
    n=len(sums)
    ans=dict(n=len(g),anchors=g.anchor.nunique(),blocks=n,gain=gain)
    if n<6 or g.anchor.nunique()<20:return ans
    rng=np.random.default_rng(4213+width)
    boots=[]
    for _ in range(12):
        res=sums[rng.integers(0,n,size=(1000,n))].sum(axis=1)
        keep=res[:,0]>0
        boots.extend((res[keep,1]/res[keep,0]).tolist())
    lo,hi=np.quantile(boots,[.025,.975])
    # Simultaneous conservative normal interval and minimum effect for 80% power.
    se=np.sqrt(n/(n-1)*sum((sums[:,1]-gain*sums[:,0])**2))/denominator
    critical=norm.ppf(1-.025/FAMILY)
    ans.update(lo=lo,hi=hi,se=se,family_lo=gain-critical*se,family_hi=gain+critical*se,
               min_detectable_80=(critical+norm.ppf(.8))*se)
    return ans

def chooser(g):
    choices=["zero","physical","distributed","event_model","adaptive"]
    result=pd.Series(np.nan,index=g.index)
    history=[]
    for _,test in g.groupby(pd.to_datetime(g.origin).dt.to_period("Q")):
        cutoff=test.origin.min()
        t=g[(g.maturity<cutoff)&(g.origin>=(pd.Timestamp(cutoff)-pd.DateOffset(years=5)).date().isoformat())]
        t=fixed_support(t,choices)
        if t.anchor.nunique()<24:continue
        losses=t[choices].sub(t.truth,axis=0).abs().groupby(t.anchor).mean().mean()
        best=losses.idxmin()
        result.loc[test.index]=test[best]
        history.append(dict(cutoff=cutoff,best=best,n=t.anchor.nunique(),last_maturity=t.maturity.max()))
    return result,history

def calibration(g,k):
    # Only use errors fully matured before origin, one per nonoverlapping forecast interval.
    issued=fixed_support(g,[k])
    keep=[]
    previous_end=""
    for row in issued.itertuples():
        if row.origin>previous_end:
            keep.append((row.maturity,abs(getattr(row,k)-row.truth)))
            previous_end=row.maturity
    maturity=np.array([d for d,_ in keep],dtype=str)
    errors=np.array([v for _,v in keep])
    summary=[]
    for row in issued.itertuples():
        t=errors[maturity<row.origin][-60:]
        if len(t)<20:continue
        err=abs(getattr(row,k)-row.truth)
        for level in (.8,.9):
            rank=min(len(t),int(np.ceil((len(t)+1)*level)))
            radius=np.sort(t)[rank-1]
            summary.append((level,row.regime,err<=radius,2*radius,row.origin,row.anchor))
    if not summary:return []
    f=pd.DataFrame(summary,columns=["nominal","regime","covered","width","origin","anchor"])
    return [dict(level=float(l),regime=reg,n=len(x),anchors=x.anchor.nunique(),coverage=float(x.covered.mean()),
                 mean_width_pct=float(x.width.mean())) for (l,reg),x in f.groupby(["nominal","regime"])]

def coerce(obj):
    if isinstance(obj,np.generic):return obj.item()
    raise TypeError(type(obj).__name__)

def run(d):
    frame,_,_=build(d)
    features=frame[["horizon","origin","weekday_cadence","wait","lag0","roll15","physical","timing"]]
    results={"common":[],"challenges":[],"segments":[],"uncertainty":[],"selection":{},"power":[],"independent":[],
             "press_counts":{}}
    for cohort in ("primary","supplier_sensitivity"):
        preds=pd.read_csv(d/(cohort+"_predictions.csv.gz"))
        preds=preds.merge(features.drop(columns=["physical","timing"]),on=["horizon","origin"],validate="one_to_one")
        for h,raw in preds.groupby("horizon"):
            g=raw.sort_values("origin").copy()
            n=int(h.split("_")[1])
            calendar=h.startswith("day")
            g["timing_gate"]=g.event_model
            if calendar:
                # The origin is 03:00. Only days through the previous local date can enter the endpoint archive.
                days=pd.to_datetime(g.origin).dt.dayofweek.to_numpy()
                no_scheduled=np.array([not any((w+j)%7 in (1,4) for j in range(n)) for w in days])
                gate=g.weekday_cadence & no_scheduled
                g.loc[gate,"timing_gate"]=0.
            g["past_selector"],selection=chooser(g)
            results["selection"][cohort+":"+h]=selection
            g["wrong_sign"]=-g.physical
            daily=g[["origin","physical"]].set_index(pd.to_datetime(g.origin)).sort_index()
            stale=daily.physical.reindex(pd.to_datetime(g.origin)-pd.Timedelta(days=28),method="ffill",tolerance=pd.Timedelta(days=10))
            g["stale_month"]=stale.to_numpy()
            groups={"common_core":CORE, "common_physical":CORE+["physical","timing_gate"],
                    "frozen":["hybrid","structural","zero","last","scaled","simple_ridge","physical","event_model","distributed","timing_gate"]}
            if h=="decision_1":groups["frozen"]+=["sealed_ridge"]
            for pop,models in groups.items():
                t=fixed_support(g,models)
                for subname,v in [("all",t),*t.groupby("regime")]:
                    if v.empty:continue
                    base="hybrid" if pop=="frozen" else "zero"
                    for m in models:
                        stats=score(v,m)
                        results["common"].append(dict(cohort=cohort,h=h,group=pop,regime=subname,model=m,
                                gain=fractional_gain(v,m,base),**stats))
            for k,ctrl in [("physical","zero"),("event_model","zero"),("distributed","zero"),("timing_gate","zero"),("past_selector","zero"),
                           ("timing_gate","event_model"),("distributed","no_momentum"),("physical","stale_month"),
                           ("physical","wrong_sign"),("asymmetry","distributed"),("adaptive","simple_ridge"),
                           ("regional","simple_ridge"),("local_regime","simple_ridge"),("ecm","simple_ridge"),
                           ("hybrid","structural"),("physical","hybrid"),("event_model","hybrid")]:
                t=fixed_support(g,[k,ctrl])
                for reg,v in [("all",t),*t.groupby("regime")]:
                    if v.empty:continue
                    results["challenges"].append(dict(cohort=cohort,h=h,k=k,control=ctrl,regime=reg,
                           n=len(v),anchors=v.anchor.nunique(),gain=fractional_gain(v,k,ctrl),
                           candidate_mae=score(v,k)["mae"],control_mae=score(v,ctrl)["mae"]))
                if k in FIXED and ctrl in ("zero","hybrid"):
                    for w in (28,56):
                        results["power"].append(dict(cohort=cohort,h=h,k=k,control=ctrl,width=w,**block_inference(t,k,ctrl,w)))
            if cohort!="primary":continue
            # Future outcome direction is used solely for classifying evaluation errors.
            conditions={"turn":(g.delta*g.truth<0),"continuation":(g.delta*g.truth>0),"no_change":(g.truth==0),
                        "retail_up":g.truth>0,"retail_down":g.truth<0,"fiscal_crossing":g.cross_break}
            for label,idx in conditions.items():
                for k in ["zero","distributed","event_model","physical","hybrid"]:
                    t=fixed_support(g[idx],[k,"zero"])
                    if len(t):
                        results["segments"].append(dict(h=h,case=label,k=k,**score(t,k)))
            for k in ["zero","event_model","physical"]:
                results["uncertainty"] += [dict(h=h,k=k,**v) for v in calibration(g,k)]
            # Disjoint landing intervals remove both overlapping horizons and repeats from one base.
            t=fixed_support(g,["zero","event_model","distributed"])
            selected=[]
            last_end=""
            for x in t.itertuples():
                if x.origin>last_end:
                    selected.append(x.Index)
                    last_end=x.maturity
            chosen=g.loc[selected]
            for m in ("event_model","distributed"):
                results["independent"].append(dict(h=h,k=m,n=len(chosen),gain=fractional_gain(chosen,m,"zero") if len(chosen) else None))
    # Falsify calendar leakage by injecting a future quote into the physical projection tests separately.
    for k,v in results.items():
        (d/("challenge_"+k+".json")).write_text(json.dumps(v,allow_nan=False,default=coerce,separators=(",",":")))
    charts(d,results)

def charts(out,res):
    plt.rcParams.update({"font.size":10,"axes.spines.top":False,"axes.spines.right":False,"figure.dpi":145})
    common=pd.DataFrame(res["common"])
    t=common[(common.cohort=="primary")&(common.group=="common_physical")&(common.regime=="all")]
    names={"physical":"15-session physical cost","distributed":"Constrained lags","event_model":"Event probability × size"}
    fig,ax=plt.subplots(figsize=(9.4,4.2),layout="constrained")
    for name,label in names.items():
        a=t[t.model==name].set_index("h").reindex(HORIZONS)
        ax.plot(range(8),100*a.gain,marker="o",label=label)
    ax.axhline(0,color="#4b5563",lw=.8)
    ax.set(xticks=range(8),xticklabels=["D1","D2","D4","1 day","3 days","7 days","14 days","30 days"],
           ylabel="MAE reduction vs persistence (%)",title="Forecast architecture depends on the horizon")
    ax.legend(frameon=False,ncol=3,fontsize=9)
    fig.savefig(out/"horizon_comparison.png")
    plt.close(fig)
    power=pd.DataFrame(res["power"])
    p=power[(power.cohort=="primary")&(power.k=="event_model")&(power.control=="zero")&(power.width==56)].set_index("h").reindex(HORIZONS)
    fig,ax=plt.subplots(figsize=(9,4.3),layout="constrained")
    ax.errorbar(range(8),p.gain*100,yerr=np.vstack([(p.gain-p.lo).clip(lower=0),(p.hi-p.gain).clip(lower=0)])*100,fmt="o",color="#246553",capsize=4)
    ax.axhline(0,color="#4b5563",lw=.8)
    ax.set(xticks=range(8),xticklabels=["D1","D2","D4","1 day","3 days","7 days","14 days","30 days"],
           ylabel="MAE reduction vs persistence (%)",title="Event model with 95% calendar-block uncertainty")
    fig.savefig(out/"block_uncertainty.png")
    plt.close(fig)

if __name__=="__main__":
    run(Path(sys.argv[1]))
