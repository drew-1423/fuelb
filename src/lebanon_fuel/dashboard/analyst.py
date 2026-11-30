"""Deterministic commentary grounded in the current database and validation tables."""
from .data import STATUS, forecast_view
from .experience import released_bounds
from lebanon_fuel.market.catalog import SERIES
from lebanon_fuel.validation.evidence import HOLDOUT_CLASS, HYBRID, next_decision_holdout


def brief(latest, previous, market, decision, forecast=None, *, root):
    executive = "A corroborated gasoline price is unavailable."
    if latest:
        executive = (f"The latest corroborated gasoline 95 record is **{latest['price_lbp_20l']:,} LBP / 20 L** "
                     f"on {latest['source_date']} ({STATUS[latest['verification_status']].lower()}).")
        if previous:
            change = latest["price_lbp_20l"] - previous["price_lbp_20l"]
            executive += f" It is {change:+,} LBP versus the previous corroborated record on {previous['source_date']}."
        if (latest.get("source_url") or "").startswith("https://"):
            executive += f" [Source record]({latest['source_url']})"
    conditions = []
    for sid, name in [("brent_futures", "Brent futures"), ("rbob_futures", "RBOB futures"), ("brent_spot", "Brent spot proxy"), ("nyh_gasoline", "New York Harbor gasoline proxy")]:
        row = market["series"].get(sid,{"status":"missing"})
        if row["status"] == "available":
            movement = row.get("return_7_calendar_days")
            change_text = f", {movement:+.2%} over the trailing seven-day comparison" if movement is not None else ""
            conditions.append(f"{name} last printed {row['value']:,.2f} USD/bbl on {row['latest_observation_date']}{change_text}. [Source]({SERIES[sid].url})")
        else:
            conditions.append(f"{name} has no fresh stored observation.")
    selected=decision.get('selection',{}).get('decision_1',{})
    family = HYBRID
    if forecast is not None:
        family = forecast_view(forecast)['spec'].get('family') or HYBRID
    performance = f"{family}, next recorded update (decision_1). {HOLDOUT_CLASS}."
    try:
        all_origins, paired = next_decision_holdout(root, family)
    except (OSError, ValueError):
        all_origins, paired = None, {}
    if all_origins:
        sample = all_origins
        performance += (f" Across all scored origins from {sample['first_origin']} to {sample['last_origin']}, "
                        f"MAE was {sample['mae']:,.0f} LBP / 20 L (n={sample['n']}).")
    else:
        performance += " No scored all-origin result is available."
    if paired:
        sample = paired[family]
        comparison = " and ".join(f"{name} {metric['mae']:,.0f} LBP / 20 L" for name, metric in paired.items())
        performance += (f" On paired common origins from {sample['first_origin']} to {sample['last_origin']} "
                        f"(n={sample['n']} per method), MAE was {comparison}.")
    reasons = [reason.rstrip('.') + '.' for reason in selected.get('reasons', [])]
    reasons.append("Sparse holdout outcomes and assumed historical availability limit reliability.")
    movement='No current estimate tied to the verified price. Refresh the forecast ledger.'
    drivers='No saved contribution breakdown. Commodity context does not establish a causal price forecast.'
    if forecast is not None:
        view=forecast_view(forecast)
        movement=(f"{forecast.get('forecast_label','Saved estimate')}: {forecast['predicted_price']:,.0f} LBP / 20 L, "
                  f"{forecast['predicted_change']:+,.0f} LBP ({forecast['predicted_change']/forecast['base_price']:+.2%}). "
                  f"Estimated announcement: {view['schedule']}. ")
        bounds = released_bounds(forecast, 90)
        if bounds:movement+=f"90% pointwise interval: {bounds[0]:,.0f}–{bounds[1]:,.0f} LBP / 20 L. "
        else:movement+='A calibrated 90% interval is not supported for this issuance. '
        if (view['spec'].get('tier') == 1 and view['spec'].get('uncertainty_authorization', {}).get('probabilities') is True
                and view['probabilities']):
            down,flat,up=view['probabilities'];movement+=f"Increase {up:.1%}, decrease {down:.1%}, no change within ±3,000 LBP {flat:.1%}."
        else:movement+='Directional probabilities are awaiting calibrated live evidence.'
        lagged = view['spec'].get('lagged_market_inputs', [])
        if lagged:
            reasons.append("This issuance used delayed market observations: " + ", ".join(row['series'] for row in lagged) + ".")
        if view['drivers']:drivers='; '.join(f"{r['Driver']}: {r['LBP / 20 L']:+,.0f} LBP" for r in view['drivers'])+'. Statistical attribution, not causation.'
    return {
        "Executive summary": executive,
        "Expected price movement": movement,
        "Primary market drivers": drivers+' '+' '.join(conditions),
        "Commodity market conditions": " ".join(conditions),
        "Domestic regulatory factors": "The current pricing formula and regulatory regime remain unresolved in the project evidence. The simulator uses a May 2025 cost scaffold and explicit tax and government-charge assumptions.",
        "Risks and uncertainty": " ".join(reasons),
        "What could change the forecast": "A verified official decision with timing, current tax and FX treatment, or a licensed Mediterranean product series would improve the information set. An approved model would also require a fresh holdout and acceptable calibration.",
        "Historical model performance": performance,
    }
