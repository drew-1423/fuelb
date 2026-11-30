from datetime import datetime, timedelta, timezone
from pathlib import Path
from zipfile import ZipFile
import json

import pandas as pd

import competition as trial
import prospective
from lebanon_fuel.validation.ledger import ForecastLedger
from lebanon_fuel.validation.scorecard import PERSISTENCE, REPEAT_CHANGE, SCALED_CHANGE

AT = datetime(2026, 12, 1, 6, tzinfo=timezone.utc)


def clock(monkeypatch, at):
    monkeypatch.setattr(trial, 'now', lambda: at)
    monkeypatch.setattr('lebanon_fuel.validation.ledger.now', lambda: at.isoformat())


def manifest(directory, name, payload):
    path = directory/f'{name}.json'
    path.write_text(json.dumps(payload))
    return path


def reviewed(ledger, directory, number, when, price, reviewer='Fixture'):
    return trial.review(ledger, manifest(directory, number, dict(reviewer=reviewer, decision_number=number,
        government_pdf='table.pdf', government_pdf_url='https://dgo.gov.lb/table.pdf',
        publication_evidence='clock.html', effective_evidence='clock.html',
        publication_evidence_url='https://dgo.gov.lb/clock', effective_evidence_url='https://dgo.gov.lb/clock',
        publication_timestamp=when.isoformat(), effective_timestamp=when.isoformat(), gasoline95_lbp_20l=price)))


def test_shadow_issues_one_five_model_batch_and_records_missing_features(tmp_path, monkeypatch):
    clock(monkeypatch, AT)
    with ZipFile(Path(__file__).with_name('seed.zip')) as archive:
        seal = json.loads(archive.read('experiment.json'))
    databases = {}
    for name in ('lebanon_fuel.sqlite', 'forecast_ledger.sqlite'):
        (tmp_path/name).write_bytes(name.encode())
        databases[name] = {'sha256': trial.digest(tmp_path/name)}
    storage = dict(tag='fixture1', created_at=(AT-timedelta(hours=1)).isoformat(), databases=databases)
    anchor = dict(price_lbp_20l=2_158_000, source_date='2026-11-30', revision_id=2,
                  verification_status='document_verified')
    previous = dict(anchor, price_lbp_20l=2_242_000, source_date='2026-11-27', revision_id=1)
    monkeypatch.setattr(prospective, 'current_context', lambda *_: ([previous, anchor], {}))
    monkeypatch.setattr(prospective, 'current_price_history', lambda rows: rows)
    monkeypatch.setattr(prospective, 'anchor_check', lambda *_, **__: (anchor, None))
    monkeypatch.setattr(prospective, 'strict_feature_frame', lambda *_: pd.DataFrame([{'x_domestic_change_lag1': -84000.}]))
    monkeypatch.setattr(prospective, 'quantitative', lambda *_, **__: (-50_000.0, {}, {}))
    ledger = ForecastLedger(tmp_path/'shadow.sqlite')
    first = prospective.issue(seal, storage, ledger, database_dir=tmp_path)
    assert prospective.issue(seal, storage, ledger, database_dir=tmp_path)['ids'] == first['ids']
    rows, = prospective.read_batches(ledger.db)
    assert len({row['snapshot_id'] for row in rows.values()}) == 1
    assert rows[prospective.RIDGE]['status'] == 'abstained'
    assert rows[prospective.HYBRID]['predicted_price'] == 2_108_000
    assert rows[PERSISTENCE]['predicted_price'] == 2_158_000
    assert rows[REPEAT_CHANGE]['predicted_price'] == rows[SCALED_CHANGE]['predicted_price'] == 2_074_000
    assert prospective.scorecard(ledger, assessment=AT+timedelta(seconds=1))['certified_distinct'] == 0
    assert ledger.integrity()['forecasts'] == 5
    ledger.close()


def test_shadow_missing_coverage_and_conflicting_editions_never_select_a_later_issuance(tmp_path, monkeypatch):
    monkeypatch.setattr(trial, 'STATE', tmp_path/'state')
    (tmp_path/'table.pdf').write_bytes(b'%PDF-1.7 official fixture')
    (tmp_path/'clock.html').write_text('Synthetic exact publication and effective clocks')
    (tmp_path/'archive.html').write_text('Synthetic complete sequence')
    ledger = ForecastLedger(tmp_path/'shadow.sqlite')

    def issue(at, run, change):
        clock(monkeypatch, at)
        return ledger.issue_batch([dict(run_id=run, mode=trial.MODE, horizon=trial.HORIZON, origin=at.isoformat(),
            model_version='experiment:'+family, model_metadata=dict(family=family), snapshot_payload={},
            target=dict(kind='decision', steps=1, family=family, experiment_id='experiment',
                        protocol_version=prospective.VERSION, entry_cutoff='2026-12-01T22:00:00+00:00', base_source_date='2026-11-30'),
            base_price=2_158_000, prediction=change if family==prospective.HYBRID else 0.0)
            for family in prospective.FAMILIES], once_per_run=True)

    first = issue(AT, 'first', None)
    assert issue(AT+timedelta(minutes=2), 'first', -58_000) == first
    issue(AT+timedelta(hours=1), 'second', -58_000)

    review_time = AT+timedelta(hours=4)
    clock(monkeypatch, review_time)
    reviewed(ledger, tmp_path, '100', AT-timedelta(days=1), 2_158_000)
    reviewed(ledger, tmp_path, '101', AT+timedelta(hours=2), 2_100_000)
    assert prospective.scorecard(ledger, assessment=review_time+timedelta(seconds=1))['certified_distinct'] == 0
    trial.certify(ledger, manifest(tmp_path, 'coverage', {'reviewer': 'Fixture', 'complete': True,
        'from': (AT-timedelta(days=2)).isoformat(), 'through': (review_time-timedelta(seconds=1)).isoformat(),
        'evidence': 'archive.html', 'evidence_url': 'https://dgo.gov.lb/archive'}))

    report = prospective.scorecard(ledger, assessment=review_time+timedelta(seconds=1))
    assert report['certified_distinct'] == 1
    assert report['unsettled_or_duplicate'] == {'repeat_anchor_skipped_by_rule': 1}
    cohort, = report['cohorts']
    assert cohort['models'][prospective.HYBRID]['n'] == 0
    assert cohort['models'][prospective.HYBRID]['coverage'] == 0
    assert cohort['all_snapshot_availability'][prospective.HYBRID]['coverage'] == .5
    assert cohort['models'][PERSISTENCE]['mae'] == 58_000
    assert cohort['review_20_reached'] is cohort['comparison_50_reached'] is False
    assert ledger.integrity()['evaluations'] == 4
    original = ledger.db.execute("SELECT * FROM outcomes WHERE decision_key LIKE '%:101'").fetchone()
    assert prospective.reserve_settlement(ledger, 'second', original) is False
    assert ledger.db.execute('SELECT count(*) FROM snapshots WHERE mode=?',
                             (prospective.SETTLEMENT,)).fetchone()[0] == 1
    reviewed(ledger, tmp_path, '101', AT+timedelta(hours=2), 2_100_000, reviewer='Second reviewer')
    assert prospective.scorecard(ledger, assessment=review_time+timedelta(seconds=1))['certified_distinct'] == 1
    assert ledger.integrity()['evaluations'] == 4

    corrected = review_time+timedelta(minutes=5)
    clock(monkeypatch, corrected)
    reviewed(ledger, tmp_path, '101', AT+timedelta(hours=2), 2_105_000)
    report = prospective.scorecard(ledger, assessment=corrected+timedelta(seconds=1))
    assert report['certified_distinct'] == 0
    assert report['unsettled_or_duplicate']['conflicting_official_editions'] == 1
    assert ledger.integrity()['evaluations'] == 4
    ledger.close()


def test_late_publication_cannot_be_assigned_before_real_issuance(tmp_path, monkeypatch):
    monkeypatch.setattr(trial, 'STATE', tmp_path/'state')
    (tmp_path/'table.pdf').write_bytes(b'%PDF-1.7 fixture')
    (tmp_path/'clock.html').write_text('Fixture clocks')
    (tmp_path/'archive.html').write_text('Fixture complete sequence')
    ledger = ForecastLedger(tmp_path/'late.sqlite')
    clock(monkeypatch, AT+timedelta(seconds=2))
    ledger.issue_batch([dict(run_id='late', mode=trial.MODE, horizon=trial.HORIZON, origin=AT.isoformat(),
        model_version='late:'+family, model_metadata=dict(family=family), snapshot_payload={},
        target=dict(kind='decision', steps=1, family=family, experiment_id='late',
                    protocol_version=prospective.VERSION, entry_cutoff='2026-12-01T22:00:00+00:00', base_source_date='2026-11-30'),
        base_price=2_158_000, prediction=0) for family in prospective.FAMILIES])
    recorded = AT+timedelta(hours=3)
    clock(monkeypatch, recorded)
    reviewed(ledger, tmp_path, '100', AT-timedelta(days=1), 2_158_000)
    reviewed(ledger, tmp_path, '101', AT+timedelta(seconds=1), 2_100_000)
    trial.certify(ledger, manifest(tmp_path, 'coverage', {'reviewer': 'Fixture', 'complete': True,
        'from': (AT-timedelta(days=2)).isoformat(), 'through': (recorded-timedelta(seconds=1)).isoformat(),
        'evidence': 'archive.html', 'evidence_url': 'https://dgo.gov.lb/archive'}))
    assert prospective.scorecard(ledger, assessment=recorded+timedelta(seconds=1))['unsettled_or_duplicate'] == {
         'target_not_proven_after_issuance': 1}
    assert ledger.integrity()['evaluations'] == 0
    ledger.close()
