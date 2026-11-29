"""Explicit fail-closed operational decisions, separate from research model functions."""
from datetime import date, datetime
import math

from lebanon_fuel.domain import BEIRUT, utc_timestamp


RISK_FLAGS = ('fx_disruption', 'tax_change', 'government_intervention', 'input_out_of_support')


def _timestamp(value):
    try:
        return datetime.fromisoformat(utc_timestamp(value))
    except (AttributeError, TypeError, ValueError):
        return None


def gate(origin, anchor, market, model, context):
    at = _timestamp(origin)
    reasons = []
    if at is None:
        reasons.append('forecast_origin_unverified')
    if model.get('approved') is not True and context.get('intended_use') != 'prospective_research':
        reasons.append('model_not_approved')
    regime = context.get('regime')
    supported = model.get('supported_regimes')
    if not isinstance(regime, str) or not regime:
        reasons.append('regulatory_regime_unverified')
    elif not isinstance(supported, (list, tuple)) or regime not in supported:
        reasons.append('unsupported_regulatory_regime')
    if anchor.get('official_verified') is not True:
        reasons.append('unverified_official_anchor')
    for key in ('known_at', 'effective_at'):
        stamp = _timestamp(anchor.get(key))
        if stamp is None:
            reasons.append(f"anchor_{key}_{'invalid' if anchor.get(key) else 'missing'}")
        elif at is not None and stamp >= at:
            reasons.append(f'anchor_{key}_not_before_origin')

    required = model.get('required_market')
    if not isinstance(required, (list, tuple)) or any(not isinstance(sid, str) or not sid for sid in required):
        reasons.append('required_market_unverified')
        required = ()
    maximum_age = context.get('maximum_market_age_days', 7)
    if type(maximum_age) is not int or maximum_age < 0:
        reasons.append('maximum_market_age_unverified')
        maximum_age = 0
    for sid in required:
        row = market.get(sid) or {}
        value = row.get('value')
        if type(value) not in (int, float) or not math.isfinite(value):
            reasons.append(sid + '_missing')
            continue
        available = _timestamp(row.get('available_at'))
        if available is None or at is None or available >= at:
            reasons.append(sid + '_not_known_before_origin')
        day = row.get('observation_date')
        try:
            observed = date.fromisoformat(day)
        except (TypeError, ValueError):
            reasons.append(sid + ('_observation_date_invalid' if day else '_observation_date_missing'))
        else:
            if at is not None:
                age = (at.astimezone(BEIRUT).date() - observed).days
                if age < 0:
                    reasons.append(sid + '_future_observation_date')
                elif age > maximum_age:
                    reasons.append(sid + '_stale_observation')
        if row.get('vintage_certified') is not True:
            reasons.append(sid + '_vintage_unverified')

    for risk in RISK_FLAGS:
        signal = context.get(risk)
        if signal is True:
            reasons.append(risk + '_requires_review')
        elif signal is not False:
            reasons.append(risk + '_unverified')
    if context.get('complete_decision_coverage') is not True:
        reasons.append('decision_coverage_unverified')
    return dict(status='abstain' if reasons else 'eligible', reasons=reasons,
                intervals_allowed=not reasons and model.get('intervals_validated') is True,
                probabilities_allowed=not reasons and model.get('probabilities_validated') is True)
