"""Eligibility for scoring the ordered three-class forecast distributions."""
from collections import Counter
import math
from numbers import Real


DEADBAND_FIELD = 'probability_deadband_lbp'


def finite_number(value):
    """Accept finite real scalars without coercing booleans or strings."""
    try:
        return isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value)
    except OverflowError:
        return False


def probability_deadband(value):
    if not finite_number(value) or value < 0:
        raise ValueError(f'{DEADBAND_FIELD} must be a finite nonnegative number')
    return float(value)


def valid_distribution(values):
    return (isinstance(values, (list, tuple)) and len(values) == 3
            and all(finite_number(p) and 0 <= p <= 1 for p in values)
            and abs(sum(values) - 1) <= 1e-8)


def probability_sample(records):
    """Return eligible distributions and classes with one sanitized reason per rejected row.

    Callers omit withheld distributions and provide zero only for undeclared legacy tolerances.
    """
    import numpy as np
    from lebanon_fuel.forecasting.uncertainty import direction_class

    probabilities, actuals, deadbands = [], [], []
    excluded = Counter()
    for distribution, actual, deadband in records:
        if not valid_distribution(distribution):
            excluded['invalid_distribution'] += 1
        elif not finite_number(actual):
            excluded['invalid_actual_change'] += 1
        else:
            try:
                tolerance = probability_deadband(deadband)
            except ValueError:
                excluded['invalid_tolerance'] += 1
                continue
            probabilities.append(distribution)
            actuals.append(actual)
            deadbands.append(tolerance)
    classes = direction_class(actuals, np.asarray(deadbands))
    return np.asarray(probabilities, dtype=float).reshape(-1, 3), classes, dict(sorted(excluded.items()))
