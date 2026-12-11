"""Regression fixtures for declared forecast tolerances and immutable outcomes."""
from contextlib import closing
from hashlib import sha256
import json

import numpy as np
import pandas as pd
import pytest

from lebanon_fuel.automation.monitoring import prospective_performance
from lebanon_fuel.validation.ledger import ForecastLedger, hashed
from lebanon_fuel.validation.metrics import score


ORIGIN = '2025-01-01T00:00:00+00:00'
BASE = 100_000
WITH_TOLERANCE = {'kind': 'decision', 'steps': 1, 'probability_deadband_lbp': 3000}
LEGACY = {'kind': 'decision', 'steps': 1}
EVENTS = [(-3001, 0), (-3000, 1), (-1, 1), (0, 1), (1, 1), (3000, 1), (3001, 2)]
CONFIDENCES = [[.98, .01, .01], [.01, .98, .01], [.01, .01, .98]]


def issuance(run_id, target, *, mode='prospective_research', probabilities=(0, 1, 0)):
    return dict(run_id=run_id, origin=ORIGIN, mode=mode, model_version='fixture', model_metadata={},
                snapshot_payload={}, horizon='decision_1', target=target, base_price=BASE,
                prediction=0, probabilities=probabilities)


@pytest.mark.parametrize('invalid', [None, True, False, '3000', -500, float('nan'), float('inf'), [], [3000]])
def test_invalid_tolerance_rejects_entire_batch_before_append(tmp_path, invalid):
    with closing(ForecastLedger(tmp_path / 'ledger.sqlite')) as ledger:
        good = issuance('good', WITH_TOLERANCE, mode='strict_replay')
        bad = issuance('bad', dict(WITH_TOLERANCE, probability_deadband_lbp=invalid), mode='strict_replay')
        with pytest.raises(ValueError, match='probability_deadband_lbp must be a finite nonnegative number'):
            ledger.issue_batch([good, bad])
        assert not ledger.db.execute('SELECT id FROM forecasts').fetchall()
        assert not ledger.db.execute('SELECT id FROM snapshots').fetchall()
        assert not ledger.db.execute('SELECT id FROM models').fetchall()


def test_single_issuance_rejects_explicit_null_even_without_probabilities(tmp_path):
    with closing(ForecastLedger(tmp_path / 'ledger.sqlite')) as ledger:
        ledger.model('fixture', {})
        snapshot = ledger.snapshot(ORIGIN, 'strict_replay', {})
        for run_id, target in [('absent', LEGACY), ('zero', dict(LEGACY, probability_deadband_lbp=0))]:
            ledger.issue(run_id, ORIGIN, 'strict_replay', 'fixture', snapshot, 'decision_1', target, BASE, 0)
        with pytest.raises(ValueError, match='probability_deadband_lbp'):
            ledger.issue('null', ORIGIN, 'strict_replay', 'fixture', snapshot, 'decision_1',
                         dict(LEGACY, probability_deadband_lbp=None), BASE, 0)
        rows = ledger.db.execute('SELECT target_json FROM forecasts ORDER BY id').fetchall()
        assert [json.loads(row[0]) for row in rows] == [LEGACY, dict(LEGACY, probability_deadband_lbp=0)]
        assert ledger.integrity()['hash_chain_valid']


def append_legacy_fixture(ledger, template_id, run_id, target, distribution):
    """Create formerly accepted or damaged metadata without rewriting any forecast."""
    row = dict(ledger.db.execute('SELECT * FROM forecasts WHERE id=?', (template_id,)).fetchone())
    del row['id'], row['record_hash']
    tail = ledger.db.execute('SELECT record_hash FROM forecasts ORDER BY id DESC LIMIT 1').fetchone()
    row.update(run_id=run_id, target_json=json.dumps(target), probabilities_json=distribution, previous_hash=tail[0])
    row['record_hash'] = hashed(row)
    with ledger.db:
        insert = ledger.db.execute(f"INSERT INTO forecasts({','.join(row)}) VALUES ({','.join('?' for _ in row)})",
                                   tuple(row.values()))
    return insert.lastrowid


def test_prospective_reader_excludes_malformed_history_and_preserves_points(tmp_path, monkeypatch):
    from lebanon_fuel.validation import ledger as ledger_module
    monkeypatch.setattr(ledger_module, 'now', lambda: ORIGIN)
    ledger_path = tmp_path / 'ledger.sqlite'
    with closing(ForecastLedger(ledger_path)) as ledger:
        issues = [issuance(f'v{i}', WITH_TOLERANCE, probabilities=CONFIDENCES[label])
                  for i, (_, label) in enumerate(EVENTS)]
        issues += [issuance('legacy-decrease', LEGACY, probabilities=CONFIDENCES[0]),
                   issuance('legacy-increase', LEGACY, probabilities=CONFIDENCES[2])]
        ids = [fid for fid, _ in ledger.issue_batch(issues)]
        actuals = [y for y, _ in EVENTS] + [-1, 1]
        # These immutable records would previously crash monitoring or score a flat outcome as an increase.
        invalid = [(0, dict(LEGACY, probability_deadband_lbp=-500), '[0,1,0]'),
                   (0, dict(LEGACY, probability_deadband_lbp='fixture-opaque-value'), '[0,1,0]'),
                   (0, dict(LEGACY, probability_deadband_lbp=None), '[0,1,0]'),
                   (150, LEGACY, '[0,1]'), (350, LEGACY, '[0.5,0.5,0.5]'),
                   (450, LEGACY, 'broken JSON'), (550, LEGACY, None),
                   (float('inf'), LEGACY, '[0,1,0]')]
        for i, (actual, target, distribution) in enumerate(invalid):
            ids.append(append_legacy_fixture(ledger, ids[0], f'legacy-{i}', target, distribution))
            actuals.append(actual)
        for i, (forecast_id, actual) in enumerate(zip(ids, actuals)):
            # Use immutable synthetic records to exercise the public read path without invoking settlement.
            price = BASE + actual if np.isfinite(actual) else BASE
            outcome_id = ledger.outcome(f'target-{i}', ORIGIN, price, 'https://example.test/outcome',
                                        'document_verified', f'fixture-{i}', {})
            with ledger.db:
                ledger.db.execute('''INSERT INTO evaluations (created_at, forecast_id, outcome_id, kind,
                    prediction_error, actual_change, direction_hit) VALUES (?, ?, ?, 'official_match', ?, ?, ?)''',
                    (ORIGIN, forecast_id, outcome_id, -actual, actual, int(actual == 0)))
        assert ledger.integrity()['hash_chain_valid']
    before = sha256(ledger_path.read_bytes()).hexdigest()
    performance = prospective_performance(ledger_path, {'window_outcomes': 100, 'minimum_outcomes': 999})
    result = performance['groups'][0]['all_issuances']
    assert result['n'] == len(ids)
    assert result['point_n'] == len(ids) - 1
    assert result['mae_lbp'] == pytest.approx(sum(abs(v) for v in actuals[:-1]) / (len(ids) - 1))
    assert result['probability_n'] == 9
    assert result['probability_excluded_n'] == 7
    assert result['probability_exclusion_reasons'] == {
        'invalid_actual_change': 1, 'invalid_distribution': 3, 'invalid_tolerance': 3,
    }
    assert result['brier_multiclass'] == pytest.approx(.0006)
    assert result['maximum_class_ece'] == pytest.approx((5 * .02 + 4 * .01) / 9)
    assert [(entry['event'], entry['n'], entry['observed']) for entry in result['probability_reliability']
            if entry['bin'] == 4] == [('decrease', 2, 1), ('no_change', 5, 1), ('increase', 2, 1)]
    assert 'fixture-opaque-value' not in json.dumps(performance)
    assert sha256(ledger_path.read_bytes()).hexdigest() == before


def test_retrospective_scores_filter_invalid_probability_rows_independently():
    valid = [(actual, 3000, CONFIDENCES[label]) for actual, label in EVENTS]
    invalid = [(1, None, [0, 1, 0]), (0, -500, [0, 1, 0]), (50, False, [0, 1, 0]),
               (51, '3000', [0, 1, 0]), (100, 3000, [1.1, 0, -.1]),
               (200, 3000, [True, False, False]), (300, 3000, [0, np.inf, 0]),
               (400, 3000, [np.nan, 1, 0]), (500, 3000, [np.nan] * 3),
               (np.nan, 3000, [0, 1, 0]), (np.inf, 3000, [0, 1, 0])]
    frame = pd.DataFrame([dict(origin=str(i), base_revision_id=i, target_change_lbp_20l=actual,
        prediction=0, base_price_lbp_20l=BASE, deadband_lbp=deadband,
        p_decrease=distribution[0], p_unchanged_price=distribution[1], p_increase=distribution[2],
        interval_low=np.nan, interval_high=np.nan)
        for i, (actual, deadband, distribution) in enumerate(valid + invalid)])
    result = score(frame)
    assert result['n'] == len(frame) and result['point_n'] == len(frame) - 2
    assert result['change_mae_lbp'] == pytest.approx(frame.target_change_lbp_20l.iloc[:-2].abs().mean())
    assert result['probability_n'] == 7 and result['probability_excluded_n'] == 10
    assert result['probability_exclusion_reasons'] == {
        'invalid_actual_change': 2, 'invalid_distribution': 4, 'invalid_tolerance': 4,
    }
    assert result['probability_direction_accuracy'] == 1
    assert result['brier_multiclass'] == pytest.approx(.0006)
    assert result['log_loss'] == pytest.approx(-np.log(.98))
    assert score(frame.iloc[:7].drop(columns='deadband_lbp'))['probability_direction_accuracy'] == 3/7
