from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from lebanon_fuel.domain import BEIRUT, beirut_calendar_after
from lebanon_fuel.forecasting.models import Model
from lebanon_fuel.forecasting.pipeline import forecast
from lebanon_fuel.validation import live_score, provisional
from lebanon_fuel.validation.ledger import ForecastLedger
from lebanon_fuel.validation.scorecard import (
    BENCHMARKS, PERSISTENCE, REPEAT_CHANGE, SCALED_CHANGE, benchmark_prices, prospective_summary,
)


ROOT = Path(__file__).resolve().parents[2]
ORIGIN = datetime(2026, 12, 1, 6, tzinfo=timezone.utc)
HORIZONS = ("decision_1", "decision_2", "decision_4", "day_1", "day_3", "day_7", "day_14", "day_30")


@pytest.mark.parametrize('horizon', HORIZONS)
def test_named_benchmarks_preserve_the_development_scaling(horizon):
    prices = benchmark_prices(2_158_000, 2_242_000, horizon, 3.0)
    historical = Model('Z_last_change').predict(pd.DataFrame(dict(
        horizon=[horizon], x_interval_median=[3.0], x_domestic_change_lag1=[-84_000.0])))
    assert prices == {PERSISTENCE: 2_158_000, REPEAT_CHANGE: 2_074_000,
                      SCALED_CHANGE: pytest.approx(2_158_000 + historical[0])}
    assert benchmark_prices(100_000, None, horizon) == {PERSISTENCE: 100_000, REPEAT_CHANGE: None, SCALED_CHANGE: None}


def test_version_boundary_preserves_original_benchmark_names_and_deadline():
    before = datetime.fromisoformat('2026-11-29T23:59:59+02:00')
    after = before + timedelta(seconds=1)
    anchor = dict(price_lbp_20l=2_158_000, verification_status='document_verified',
                  source_date='2026-11-29', revision_id=2)
    previous = dict(anchor, price_lbp_20l=2_242_000, source_date='2026-11-27', revision_id=1)
    output = dict(horizon='day_3', endpoint=beirut_calendar_after(before, 3).isoformat(),
                  pinned_family='G_hybrid', status='issued')
    original = live_score.issuance_protocol(live_score.protocol(ROOT, before), [previous, anchor], anchor, output, before)
    assert original['baselines'] == {'No change': 2_158_000, 'Last change': 2_074_000}
    output.update(status='abstain', endpoint=beirut_calendar_after(after, 3).isoformat())
    modern = live_score.issuance_protocol(live_score.protocol(ROOT, after), [previous, anchor], anchor, output, after,
                                         interval_median=2, model_version='frozen-hybrid')
    assert modern['version'] == live_score.VERSION
    assert modern['observation_cutoff'] == output['endpoint']
    assert modern['baselines'][SCALED_CHANGE] == 2_032_000
    assert modern['model_version'] == 'frozen-hybrid'


def test_paired_metrics_use_same_targets_and_separate_evidence():
    def case(day, actual, model, evidence='official_match'):
        return dict(day=day, actual=actual, base=100_000, kind=evidence,
                    prices={PERSISTENCE: 100_000, 'Hybrid': model})

    cases = [case('2026-12-01', 90_000, 95_000), case('2026-12-02', 120_000, 110_000),
             case('2026-12-03', 170_000, None), case('2026-12-04', 200_000, 190_000, 'provisional_match')]
    panel = prospective_summary(cases, cases, {PERSISTENCE: 'base-v1', 'Hybrid': 'hybrid-v1'},
                                evidence='official_match', horizon='decision_1', deadband=3000)
    metric = panel['models']['Hybrid']
    compare = panel['comparisons']['Hybrid']
    assert panel['distinct_outcomes'] == 3
    assert metric['coverage'] == .75
    assert metric['abstention_rate'] == .25
    assert metric['mae'] == metric['median_absolute_error'] == 7_500
    assert metric['rmse'] == pytest.approx((62_500_000)**.5)
    assert metric['bias'] == -2500
    assert metric['direction_accuracy'] == 1
    assert compare['relative_mae_improvement'] == .5
    assert compare['mean_paired_absolute_loss_difference'] == -7500
    assert compare['paired_absolute_loss_differences'] == [-5000, -10000]
    assert panel['common_origins']['n'] == 2


def test_ensemble_does_not_renormalize_and_records_every_origin():
    class Point:
        def predict(self, _):
            return np.array([100.0, np.nan])

        def quantiles(self, _):
            return None

    rows = pd.DataFrame(dict(origin=['2026-11-01', '2026-11-02'], horizon=['decision_1']*2,
                             regime=['fixture']*2, base_price_lbp_20l=[2_000_000]*2))
    attempts = []
    result = forecast({'A': Point()}, {'weights': {'A': .5, 'B': .5}}, None, {}, rows, {'coverage': .9},
                      ensemble_attempts=attempts)
    assert result.family.tolist() == ['A']
    assert [r['status'] for r in attempts] == ['abstained', 'abstained']
    assert {r['missing_constituents'] for r in attempts} == {'B'}
    attempts.clear()
    result = forecast({'A': Point(), 'B': Point()}, {'weights': {'A': .5, 'B': .5}}, None, {}, rows, {'coverage': .9},
                      ensemble_attempts=attempts)
    assert result.loc[result.family.eq('H_ensemble'), 'prediction'].tolist() == [100.]
    assert [r['status'] for r in attempts] == ['issued', 'abstained']


def test_calendar_late_quote_cannot_extend_early_beirut_endpoint(monkeypatch):
    origin = datetime.fromisoformat('2026-03-28T01:00:00+02:00')
    endpoint = beirut_calendar_after(origin, 1)
    day = endpoint.astimezone(BEIRUT).date().isoformat()
    next_day = '2026-03-30'
    rows = {d: dict(source_date=d, price_lbp_20l=2_000_000, verification_status='document_verified',
                    revision_id=i+1) for i, d in enumerate(['2026-03-27', day, next_day])}
    clocks = {day: (endpoint + timedelta(hours=3)).isoformat(),
              next_day: (endpoint + timedelta(days=1, hours=3)).isoformat()}
    monkeypatch.setattr(provisional, 'proof', lambda _, record: [
        dict(source_id=name, first_retrieved_at=clocks[record['source_date']]) for name in ('ipt', 'totalenergies')])
    forecast_row = dict(horizon='day_1', origin=origin.isoformat(), created_at=origin.isoformat(),
        base_price=2_000_000, target_json=json.dumps(dict(base_source_date='2026-03-27', endpoint=endpoint.isoformat())))
    assert provisional.select_target(forecast_row, rows, sorted(rows), None, as_of=endpoint)[0] == 'not_matured'
    assert provisional.select_target(forecast_row, rows, sorted(rows), None,
                                     as_of=endpoint + timedelta(days=2))[0] == 'endpoint_not_observed_in_time'
    clocks[day] = endpoint.isoformat()
    assert provisional.select_target(forecast_row, rows, sorted(rows), None,
                                     as_of=endpoint + timedelta(days=2))[0] == 'candidate'
    spec = json.loads(forecast_row['target_json'])
    spec['score_protocol'] = dict(version=live_score.VERSION,
                                  observation_cutoff=(endpoint + timedelta(hours=3)).isoformat())
    forecast_row['target_json'] = json.dumps(spec)
    assert provisional.select_target(forecast_row, rows, sorted(rows), None,
                                     as_of=endpoint + timedelta(days=2))[0] == 'invalid_endpoint'


@pytest.mark.parametrize("prediction", [None, -50_000])
def test_first_issue_retains_both_evidence_channels(tmp_path, monkeypatch, prediction):
    ledger = ForecastLedger(tmp_path/'ledger.sqlite')
    cfg = live_score.protocol(ROOT, ORIGIN)
    anchor = dict(price_lbp_20l=2_158_000, verification_status='document_verified',
                  source_date='2026-11-30', revision_id=2)
    previous = dict(anchor, price_lbp_20l=2_242_000, source_date='2026-11-27', revision_id=1)

    def issue(origin, price, run):
        monkeypatch.setattr('lebanon_fuel.validation.ledger.now', lambda: (origin + timedelta(seconds=1)).isoformat())
        items = []
        for horizon in HORIZONS:
            kind, steps = horizon.split('_')
            endpoint = beirut_calendar_after(origin, int(steps)).isoformat() if kind == 'day' else None
            spec = dict(kind='decision' if kind == 'decision' else 'calendar', steps=int(steps), horizon=horizon,
                        endpoint=endpoint, pinned_family='G_hybrid', anchor_verification='document_verified',
                        base_source_date=anchor['source_date'], family='G_hybrid' if price else None)
            spec['score_protocol'] = live_score.issuance_protocol(cfg, [previous, anchor], anchor, spec, origin,
                                                                  interval_median=3, model_version='hybrid')
            items.append(dict(horizon=horizon, run_id=run, origin=origin.isoformat(), mode='prospective_research',
                model_version=run, model_metadata=dict(family=spec['family']), snapshot_payload={},
                target=spec, base_price=2_158_000, prediction=price))
        return ledger.issue_batch(items)[0][0]

    first = issue(ORIGIN, prediction, 'first')
    issue(ORIGIN + timedelta(hours=1), -50_000, 'second')
    later = ORIGIN + timedelta(days=1, hours=6)
    publication = later - timedelta(hours=3)
    monkeypatch.setattr('lebanon_fuel.validation.ledger.now', lambda: later.isoformat())
    for key, clock, price in [('anchor', ORIGIN-timedelta(days=1), 2_158_000),
                              ('actual', publication, 2_110_000)]:
        ledger.outcome(key, later.isoformat(), price, 'https://dgo.gov.lb/source', 'document_verified', key,
                       {'source_date': clock.astimezone(BEIRUT).date().isoformat()}, clock.isoformat(), clock.isoformat())
    coverage = {'certified': True, 'evidence_url': 'https://dgo.gov.lb/archive',
                'from': (ORIGIN-timedelta(days=2)).isoformat(), 'through': (later-timedelta(seconds=1)).isoformat()}
    outcome_day = publication.astimezone(BEIRUT).date().isoformat()
    supplier_price = 2_112_000
    sources = [dict(source_id=sid, price_lbp_20l=supplier_price, first_retrieved_at=later.isoformat())
               for sid in ('ipt', 'totalenergies')]
    supplier = ledger.outcome(f'supplier:{outcome_day}', later.isoformat(), supplier_price,
                             'https://example.org/supplier', 'supplier_agreement', 'supplier-fixture',
                             {'source_date': outcome_day, 'sources': sources})
    if prediction is not None:
        ledger._score(first, supplier, 'provisional_match')
    with ledger.db:
        ledger.db.execute(
            'INSERT INTO match_attempts(created_at,forecast_id,status,details_json) VALUES (?,?,?,?)',
            (later.isoformat(), first, 'supplier_match',
             json.dumps(dict(channel='supplier_next_update', outcome_id=supplier))),
        )
    assert ledger.match(first, coverage) == ledger.match(first, coverage) == 'matched_verified_outcome'
    evaluations = 0 if prediction is None else 2
    assert ledger.integrity()['evaluations'] == evaluations
    assessed = later + timedelta(seconds=1)
    scored = live_score.report(ledger.db, cfg, assessed)
    assert scored['counts'] == {'selected': 1, 'matched': 1}
    assert len(scored['entries']) == 1
    assert scored['entries'][0]['forecast_id'] == first
    assert scored['entries'][0]['evidence'] == 'official_match'
    official, supplier_cohort = scored['cohorts']
    assert official['distinct_outcomes'] == supplier_cohort['distinct_outcomes'] == 1
    assert official['models']['G_hybrid']['coverage'] == int(prediction is not None)
    assert official['models'][PERSISTENCE]['mae'] == 48_000
    assert supplier_cohort['models'][PERSISTENCE]['mae'] == 46_000
    assert official['comparisons']['G_hybrid']['n'] == int(prediction is not None)
    assert scored['entries'][0]['baseline_prices'].keys() == set(BENCHMARKS)
    assert live_score.report(ledger.db, live_score.protocol(ROOT), assessed)['entries'] == []

    revised_at = later + timedelta(hours=1)
    monkeypatch.setattr('lebanon_fuel.validation.ledger.now', lambda: revised_at.isoformat())
    clock = publication
    ledger.outcome('actual', revised_at.isoformat(), 2_115_000, 'https://dgo.gov.lb/source',
                   'document_verified', 'revised-actual', {'source_date': outcome_day},
                   clock.isoformat(), clock.isoformat())
    assert ledger.match(first, coverage) == 'conflicting_official_editions'
    unscored = live_score.report(ledger.db, cfg, revised_at + timedelta(seconds=1))
    assert unscored['entries'][0]['status'] == 'disputed'
    assert all(cohort['distinct_outcomes'] == 0 for cohort in unscored['cohorts'])
    assert live_score.report(ledger.db, cfg, assessed) == scored
    assert ledger.integrity()['evaluations'] == evaluations
    ledger.close()
