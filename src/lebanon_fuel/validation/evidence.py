"""Descriptive scores over saved observations. These never participate in approval."""
from pathlib import Path

import numpy as np
import pandas as pd

from lebanon_fuel.forecasting.uncertainty import direction_class


HOLDOUT = Path("reports/model_validation/research_walk_forward_predictions.csv")
ARCHIVE = Path("reports/research/expanded_coverage/dashboard_predictions.csv")
HOLDOUT_CLASS = "2026 archive holdout used for model selection, with assumed availability"
ARCHIVE_CLASS = "Retrospective latest-vintage archive research"
HYBRID = "G_hybrid"
NO_CHANGE = "A_no_change"
LAST_CHANGE = "Z_last_change"
BENCHMARKS = (HYBRID, NO_CHANGE, LAST_CHANGE)
PRICE = "endpoint_price_lbp_20l"
FORECAST_PRICE = "predicted_endpoint_price_lbp_20l"
HOLDOUT_KEYS = ["origin", "base_revision_id", "base_price_lbp_20l", "target_revision_id",
                "target_source_date", "target_change_lbp_20l"]


def point_scores(data, actual, predicted):
    error = predicted - actual
    return dict(n=len(data), first_origin=data.origin.min()[:10], last_origin=data.origin.max()[:10],
                mae=float(np.abs(error).mean()), rmse=float(np.sqrt(np.square(error).mean())),
                direction_hits=int((direction_class(actual) == direction_class(predicted)).sum()))


def holdout_rows(root):
    columns = [*HOLDOUT_KEYS, "horizon", "family", "regime", "prediction",
               "interval_low", "interval_high", "interval_80_low", "interval_80_high"]
    rows = pd.read_csv(root / HOLDOUT, usecols=columns)
    return rows.loc[rows.regime.eq("stabilized_fx_2023_2026")].copy()


def next_decision_holdout(root, family):
    """Score all model predictions, then match the exact origins shared with Last change."""
    rows = holdout_rows(root)
    rows = rows.loc[rows.horizon.eq("decision_1") & np.isfinite(rows.prediction)
                    & np.isfinite(rows.target_change_lbp_20l)]
    model = rows.loc[rows.family.eq(family)]
    if model.empty:
        return None, {}
    all_origins = point_scores(model, model.target_change_lbp_20l, model.prediction)
    if family == LAST_CHANGE:
        return all_origins, {}
    baseline = rows.loc[rows.family.eq(LAST_CHANGE), HOLDOUT_KEYS + ["prediction"]]
    paired = model.merge(baseline, on=HOLDOUT_KEYS, validate="one_to_one", suffixes=("", "_baseline"))
    return all_origins, {} if paired.empty else {
        family: point_scores(paired, paired.target_change_lbp_20l, paired.prediction),
        LAST_CHANGE: point_scores(paired, paired.target_change_lbp_20l, paired.prediction_baseline),
    }


def historical_ranges(root):
    rows = holdout_rows(root)
    results = []
    for horizon, sample in rows.loc[rows.family.eq(HYBRID)].groupby("horizon"):
        for level, lower, upper in ((80, "interval_80_low", "interval_80_high"),
                                    (90, "interval_low", "interval_high")):
            measured = sample.loc[np.isfinite(sample[lower]) & np.isfinite(sample[upper])
                                  & np.isfinite(sample.target_change_lbp_20l)]
            if measured.empty:
                continue
            observations = measured.target_change_lbp_20l.between(measured[lower], measured[upper])
            results.append({"Horizon": horizon, "Model": HYBRID, "Nominal research range": f"{level}%",
                            "Measured cases": len(measured), "First origin": measured.origin.min()[:10],
                            "Last origin": measured.origin.max()[:10], "Coverage": f"{observations.mean():.1%}",
                            "Average width · LBP": float((measured[upper] - measured[lower]).mean())})
    return results


def retrospective_comparison(root):
    """Evaluate fixed methods on identical saved origins and outcomes."""
    rows = pd.read_csv(root / ARCHIVE)
    rows = rows.loc[rows.horizon.eq("decision_1") & rows.family.isin(BENCHMARKS)
                    & np.isfinite(rows[PRICE]) & np.isfinite(rows[FORECAST_PRICE])]
    paired = rows.pivot(index=["origin", "target_source_date", PRICE], columns="family",
                        values=FORECAST_PRICE).reindex(columns=BENCHMARKS).dropna().reset_index()
    if paired.empty:
        return [], None
    base = paired[NO_CHANGE]
    actual = paired[PRICE] - base
    scores = [dict(family=family, **point_scores(paired, actual, paired[family] - base))
              for family in BENCHMARKS]
    return scores, (paired.target_source_date.min(), paired.target_source_date.max())
