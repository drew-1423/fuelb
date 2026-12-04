"""Calendar and decision panel for a latest-vintage economic experiment."""
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import date, datetime, time, timedelta
from functools import lru_cache
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

HIGH = {"government_archive", "archive_corroborated", "document_verified"}
PROVISIONAL = HIGH | {"provisional_corroborated"}
BROAD = PROVISIONAL | {"supplier_observed"}
HORIZONS = ("decision_1","decision_2","decision_4","day_1","day_3","day_7","day_14","day_30")
BOUNDARIES = ["2019-10-17","2021-09-17","2023-05-12","2026-02-17"]
REGIMES = ("pre_crisis","currency_crisis","subsidy_transition","stable_fx","new_excise")
TZ = ZoneInfo("Asia/Beirut")
DAY = timedelta(days=1)

def phase(day):
    return REGIMES[bisect_right(BOUNDARIES, day.isoformat())]

def clock(day):
    return datetime.combine(day, time(3), TZ)

class Quotes:
    def __init__(self, path):
        frame = pd.read_csv(path)
        frame["known"] = pd.to_datetime(frame.assumed_available,utc=True)
        frame = frame.sort_values("day")
        self.dates = np.array([date.fromisoformat(d) for d in frame.day])
        self.value = frame.value.to_numpy(float)
        self.times = frame.known.to_numpy(dtype="datetime64[ns]").astype("int64") / 1e9
        self.ordered = bool(np.all(np.diff(self.times) >= 0))
        self.weekly = "ex_tax" in path.name

    @lru_cache(maxsize=90000)
    def tail(self, day, lag=0):
        cutoff = clock(day).timestamp()
        stop = np.searchsorted(self.times, cutoff, side="left") if self.ordered else len(self.times)
        ids = np.arange(max(0,stop-90),stop)
        ids = ids[self.times[ids] < cutoff]
        if lag:
            ids = ids[:-lag]
        if not len(ids):
            return (),()
        days, prices = self.dates[ids], self.value[ids]
        if (day-days[-1]).days > (21 if self.weekly else 9) + 2*lag:
            return (),()
        return days, prices

    def ret(self, day, k, end=0):
        dates, prices = self.tail(day)
        if len(prices) <= k+end:
            return np.nan
        stop = len(prices)-1-end
        return 100*(prices[stop]/prices[stop-k]-1)

    @lru_cache(maxsize=120000)
    def mean(self, day, window, horizon_day=None, lag=0):
        """Flat future quote scenario. No quote after the issue clock is accessed."""
        days, data = self.tail(day,lag)
        if len(data)<window or (days[-1]-days[-window]).days > window*2+4:
            return np.nan
        steps = 0
        if horizon_day is not None:
            # Only weekdays strictly before the assumed pricing day enter its average.
            steps = int(np.busday_count(days[-1]+DAY,horizon_day)) if horizon_day>days[-1]+DAY else 0
        steps = min(steps,window)
        return (sum(data[-(window-steps):]) + steps*data[-1])/window if steps<window else data[-1]

def build(directory):
    raw = pd.read_csv(directory/"public_decisions.csv")
    events = raw[raw["index"].notna()].sort_values("index").copy()
    days = [date.fromisoformat(d) for d in events.day]
    prices = events.price.to_numpy(float)
    status = list(events.status)
    quotes = {s:Quotes(directory/(s+".csv")) for s in ("nyh_gasoline","brent_spot","italy_gasoline_ex_tax","greece_gasoline_ex_tax","eurusd")}
    ny, brent = quotes["nyh_gasoline"], quotes["brent_spot"]
    # Observations before a pricing decision at the forecast origin only.
    audit, data = [], []
    gapdays = [(b-a).days for a,b in zip(days,days[1:])]
    for i, anchor in enumerate(days):
        last = days[i+1] if i+1<len(days) else days[-1]+DAY
        max_offset = min(14, (last-anchor).days)
        for age in range(1,max_offset+1):
            origin = anchor + age*DAY
            start = max(1,i-23)
            gaps = [gapdays[j-1] for j in range(start,i+1) if 0<gapdays[j-1]<=14
                    and status[j-1] in BROAD and status[j] in BROAD]
            median_gap = np.median(gaps) if gaps else np.nan
            base = prices[i]
            liquid = status[i] in BROAD and np.isfinite(base) and base>0
            previous_ok = i>0 and status[i-1] in BROAD and gapdays[i-1]<=14 and np.isfinite(prices[i-1]) and prices[i-1]>0
            momentum = 100*(base-prices[i-1])/base if liquid and previous_ok else np.nan
            past_weekday = [days[j].weekday() for j in range(start,i+1) if status[j] in BROAD]
            calendar_code = len(past_weekday)>=8 and np.mean(np.isin(past_weekday,[1,4]))>=.70
            for horizon in HORIZONS:
                event = horizon.startswith("decision")
                n = int(horizon.split("_")[1])
                if event and age!=1:
                    continue
                endpoint = origin+timedelta(days=n)
                end = i+n if event else bisect_right(days,endpoint-DAY)-1
                witness = end if event else end+1
                key = dict(origin=origin.isoformat(),anchor=anchor.isoformat(),horizon=horizon,revision=int(events.iloc[i].revision))
                if not liquid:
                    reason = "unusable_anchor:"+status[i]
                elif witness >= len(days) or end<i:
                    reason = "right_censored_or_missing_witness"
                elif any(g>14 for g in gapdays[i:witness]):
                    reason = "path_gap_above_14_days"
                elif any(st not in BROAD for st in status[i:witness+1]) or not np.isfinite(prices[i:witness+1]).all():
                    reason = "conflict_or_unconfirmed_price_on_path"
                else:
                    reason = "valid_observed_path"
                strength = None
                if reason=="valid_observed_path":
                    path = set(status[i:witness+1])
                    strength = "primary" if path<=HIGH else "provisional" if path<=PROVISIONAL else "supplier"
                audit.append(dict(**key,reason=reason,cohort=strength,previous_supported=previous_ok,
                                  previous_status=status[i-1] if i else None,
                                  target=days[end].isoformat() if i<=end<len(days) else None,
                                  witness=days[witness].isoformat() if 0<=witness<len(days) else None))
                if strength is None:
                    continue
                alive=[g for g in gaps if g>age-1]
                if event:
                    wait=max(1,int(round((np.mean(alive) if alive else median_gap)-(age-1)+(n-1)*median_gap))) if gaps else 4*n
                    timing=1.
                else:
                    wait=n
                    timing=sum(g<=age-1+n for g in alive)/len(alive) if len(alive)>=4 else np.nan
                # A historically prevalent Tue/Fri cadence is a prediction, never conditioning on realized next date.
                if calendar_code:
                    nominal_dates=[origin+timedelta(days=k) for k in range(0,75) if (origin+timedelta(days=k)).weekday() in (1,4)]
                    if event:
                        wait=max(0,(nominal_dates[n-1]-origin).days)
                    else:
                        recent=[d for d in nominal_dates if d<endpoint]
                        wait=max(0,(recent[-1]-origin).days) if recent else 0
                future=origin+timedelta(days=wait)
                maturity=days[witness]+DAY if event else max(endpoint,days[witness]+DAY)
                y=100*(prices[end]-base)/base
                row=dict(**key,regime=phase(origin),cohort=strength,maturity=maturity.isoformat(),target=days[end].isoformat(),
                         base=base,truth=y,events=end-i,age=age,delta=momentum,prev_strict=(previous_ok and status[i-1] in PROVISIONAL),
                         cross_break=phase(origin)!=phase(days[end]),gap=median_gap,timing=timing,wait=wait,
                         weekday_cadence=calendar_code,origin_quarter=(origin.month-1)//3, fiscal=origin>=date(2026,2,17))
                for window in (5,15,30):
                    old=ny.mean(anchor,window)
                    now=ny.mean(origin,window)
                    projected=ny.mean(origin,window,future)
                    row[f"now{window}"]=100*(now/old-1)
                    row[f"roll{window}"]=100*(projected/old-1)
                    if window==15:
                        row["price15"]=old
                        scale=89700 if origin>=date(2023,5,12) else 1507.5 if origin<date(2019,10,17) else np.nan
                        row["physical"]=100*(projected-old)*20/158.987294928*scale*1.11/base
                        row["level_spread"]=np.log(base/old) if old>0 else np.nan
                for j in range(3):
                    row[f"lag{j}"]=ny.ret(origin,5,5*j)
                row["brent5"]=brent.ret(origin,5)
                for name,s in (("it","italy_gasoline_ex_tax"),("gr","greece_gasoline_ex_tax")):
                    row[name]=quotes[s].ret(origin,1)
                row["euro"]=quotes["eurusd"].ret(origin,5)
                row["last"]=momentum
                row["scaled"]=momentum*(n if event else n/max(median_gap,1)) if np.isfinite(median_gap) else np.nan
                data.append(row)
    frame=pd.DataFrame(data)
    frozen=pd.read_csv(directory/"archive_frozen.csv")
    frame=frame.merge(frozen,on=["origin","anchor","horizon"],how="left",validate="one_to_one")
    for name in ("hybrid","structural","residual","sealed_ridge"):
        frame[name]=100*frame[name]/frame.base
    return frame, pd.DataFrame(audit), raw
