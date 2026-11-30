"""Versioned extension of the sealed next-decision shadow ledger."""
from collections import Counter
import json
from math import isfinite
from pathlib import Path
import tomllib

import competition as trial
from lebanon_fuel.domain import BEIRUT, current_price_history
from lebanon_fuel.forecasting.live import anchor_check, current_context, quantitative, strict_feature_frame
from lebanon_fuel.validation.decision_events import event_clocks, select_event, stamp
from lebanon_fuel.validation.ledger import hashed
from lebanon_fuel.validation.live_score import decision_entry_cutoff, previous_update
from lebanon_fuel.validation.scorecard import BENCHMARKS, BENCHMARK_VERSION, benchmark_prices, prospective_summary

VERSION = 'fuelb-shadow-decision-2026-v2'
SETTLEMENT = 'competition_v2_settlement'
HYBRID, RIDGE = 'G_hybrid', 'R_simple_ridge'
FAMILIES = (HYBRID, *BENCHMARKS, RIDGE)
ROOT = Path(__file__).resolve().parents[2]


def model_identities(root, seal):
    policy = trial.read(root/'config/live_forecasting.json')
    hybrid = next(row for row in policy['quantitative_candidates']
                  if row['family'] == policy['pinned_family'] == HYBRID and row['horizon'] == trial.HORIZON)
    if (hybrid['artifact_sha256'] != seal['hybrid']['artifact_sha256']
            or trial.digest(root/hybrid['path']/'bundle.joblib') != hybrid['artifact_sha256']):
        raise ValueError('The frozen Hybrid bundle differs from the active pin')
    identities = {
        HYBRID: dict(artifact_sha256=hybrid['artifact_sha256'], upstream_model=hybrid['model_version']),
        RIDGE: dict(artifact_sha256=hashed(seal['ridge']), upstream_model=seal['experiment_id']),
    }
    for name in BENCHMARKS:
        identities[name] = dict(artifact_sha256=hashed(dict(family=name, version=BENCHMARK_VERSION)),
                                upstream_model=BENCHMARK_VERSION)
    return policy, hybrid, identities


def frozen_experiment(root, identities):
    implementation = {}
    names = ('domain.py', 'forecasting/live.py', 'forecasting/data.py', 'forecasting/models.py',
             'forecasting/pipeline.py', 'market/store.py', 'market/catalog.py', 'validation/decision_events.py',
             'validation/ledger.py', 'validation/scorecard.py', 'validation/live_score.py')
    for name in [f'src/lebanon_fuel/{name}' for name in names] + [
        'config/forecasting_research.json', 'config/live_forecasting.json', 'config/live_score_v4.json',
        'config/project.toml', 'research/prospective_shadow/prospective.py',
    ]:
        implementation[name] = trial.digest(root/name)
    return dict(version=VERSION, models=identities, implementation=implementation, runtime=trial._runtime())


def issue(seal, storage, ledger, *, root=ROOT, database_dir=None):
    database_dir = database_dir or (trial.RUNTIME/'data')
    for name in ('lebanon_fuel.sqlite', 'forecast_ledger.sqlite'):
        if trial.digest(database_dir/name) != storage['databases'][name]['sha256']:
            raise ValueError(f'Published input checksum mismatch for {name}')
    policy, hybrid, models = model_identities(root, seal)
    frozen = frozen_experiment(root, models)
    experiment = hashed(frozen)
    run_id = f'{VERSION}:{storage["tag"]}'
    existing = ledger.db.execute('SELECT id FROM forecasts WHERE run_id=? ORDER BY id', (run_id,)).fetchall()
    if existing:
        if len(existing) != len(FAMILIES):
            raise ValueError('Incomplete immutable model batch')
        return dict(run_id=run_id, state='already_recorded', ids=[row['id'] for row in existing])

    origin = trial.now()
    if origin <= max(stamp(seal['frozen_at']), stamp(storage['created_at'])):
        raise ValueError('An issuance must follow publication of its frozen inputs')
    settings = tomllib.loads((root/'config/project.toml').read_text())
    settings['storage']['database'] = str(database_dir/'lebanon_fuel.sqlite')
    settings['validation']['forecast_ledger'] = str(database_dir/'forecast_ledger.sqlite')
    records, histories = current_context(root, settings, origin)
    records = current_price_history(records)
    anchor, anchor_problem = anchor_check(records, origin, policy['anchor_maximum_age_days'], allow_provisional=True)
    if not settings['forecasting']['enabled']:
        anchor, anchor_problem = None, 'Forecasting is disabled'
    market = {name: rows[-1] for name, rows in histories.items() if rows}
    base = anchor['price_lbp_20l'] if anchor else None
    previous = previous_update(records, anchor) if anchor else None
    protocol = trial.read(root/'config/live_score_v4.json')
    deadline = decision_entry_cutoff(anchor['source_date'], protocol['decision_entry_days_after_anchor']) if anchor else None
    cutoff = deadline.astimezone(origin.tzinfo).isoformat() if deadline else None
    snapshot = dict(experiment_id=experiment, freeze=frozen, protocol_version=VERSION, storage_tag=storage['tag'],
                    input_cutoff=origin.isoformat(), database_hashes=storage['databases'],
                    anchor=anchor, previous_update=previous, market=market, features=None)
    prices = benchmark_prices(base, previous['price_lbp_20l'] if previous else None, trial.HORIZON)
    problems = {m: anchor_problem for m in FAMILIES}
    prices.update({HYBRID: None, RIDGE: None})
    if anchor:
        for family in BENCHMARKS:
            if prices[family] is None:
                problems[family] = 'No eligible adjacent prior change or nonpositive benchmark price'
        try:
            frame = strict_feature_frame(root, records, histories, origin, trial.HORIZON)
            snapshot['features'] = json.loads(frame.to_json(orient='records', double_precision=15))[0]
        except (KeyError, ValueError, RuntimeError, ArithmeticError) as exc:
            problems.update({family: str(exc) for family in (HYBRID, RIDGE)})
        else:
            try:
                change, _, _ = quantitative(root, hybrid, frame, anchor, market, origin,
                    policy['market_maximum_age_days'], allow_lagged_spot=True,
                    lagged_spot_maximum_age_days=policy['tier2_lagged_spot_maximum_age_days'])
                prices[HYBRID] = base + change
            except (KeyError, ValueError, TypeError, OSError, RuntimeError, ArithmeticError) as exc:
                problems[HYBRID] = str(exc)
            try:
                features = snapshot['features']
                ridge = seal['ridge']
                values = [float(features[name]) for name in ridge['features']]
                prices[RIDGE] = base + ridge['intercept'] + sum(x*b for x, b in zip(values, ridge['coefficients'], strict=True))
            except (KeyError, ValueError, TypeError, ArithmeticError) as exc:
                problems[RIDGE] = str(exc)

    items = []
    for family in FAMILIES:
        price = prices[family]
        if price is not None and not (isfinite(price) and price > 0):
            price, problems[family] = None, 'Invalid numerical prediction'
        target = dict(kind='decision', steps=1, family=family, experiment_id=experiment,
                      protocol_version=VERSION, entry_cutoff=cutoff,
                      base_source_date=anchor['source_date'] if anchor else None)
        items.append(dict(run_id=run_id, origin=origin.isoformat(), mode=trial.MODE, horizon=trial.HORIZON,
            model_version=f'{experiment}:{family}', model_metadata=dict(family=family, protocol_version=VERSION,
                experiment_id=experiment, **models[family]), snapshot_payload=snapshot, target=target,
            base_price=base, prediction=price-base if price is not None else None,
            reasons=[problems[family] or 'Required inputs unavailable'] if price is None else []))
    written = ledger.issue_batch(items, once_per_run=True)
    return dict(run_id=run_id, state='recorded', ids=[fid for fid, _ in written])


def read_batches(db):
    batches = {}
    for row in db.execute("""SELECT f.*, json_extract(f.target_json, '$.family') AS family,
             json_extract(f.target_json, '$.experiment_id') AS experiment
         FROM forecasts f
         WHERE f.mode=? AND f.horizon=? AND json_extract(f.target_json, '$.protocol_version')=?
         ORDER BY f.id""", (trial.MODE, trial.HORIZON, VERSION)):
        batch = batches.setdefault(row['run_id'], {})
        if row['family'] in batch:
            raise ValueError('Duplicate model in a versioned issuance')
        batch[row['family']] = row
    for batch in batches.values():
        if (set(batch) != set(FAMILIES) or len({(row['origin'], row['created_at'],
                row['snapshot_id'], row['base_price'], row['experiment'],
                json.loads(row['target_json'])['base_source_date'],
                json.loads(row['target_json'])['entry_cutoff']) for row in batch.values()}) != 1):
            raise ValueError('Incomplete or inconsistent versioned issuance')
        reference = batch[HYBRID]
        target = json.loads(reference['target_json'])
        if reference['base_price'] is not None and not (target['base_source_date'] and target['entry_cutoff']):
            raise ValueError('Missing anchor date or entry deadline on a versioned issuance')
    return list(batches.values())


def certified_evidence(db, assessment):
    reviewed = db.execute("""SELECT payload_json FROM snapshots
        WHERE mode='competition_coverage_review' AND created_at<=?""", (assessment.isoformat(),))
    windows = [json.loads(row['payload_json'])['inputs'] for row in reviewed]
    if any(not trial.evidence_valid(window['proof']) for window in windows):
        raise ValueError('A complete-coverage attestation is missing evidence')
    outcomes = db.execute("""SELECT * FROM outcomes WHERE verification_status='document_verified'
        AND created_at<=? AND available_at<=? ORDER BY id""", (assessment.isoformat(), assessment.isoformat())).fetchall()
    prices, editions = {}, {}
    for outcome in outcomes:
        proof = json.loads(outcome['payload_json'])
        if not all(trial.evidence_valid(ref) for ref in (proof['original'], *proof['clock_sources'].values())):
            raise ValueError('Certified outcome is missing preserved official or clock evidence')
        key = outcome['decision_key']
        prices.setdefault(key, set()).add(outcome['price'])
        editions.setdefault((key, outcome['price'], *event_clocks(outcome)), outcome)
    return windows, list(editions.values()), {key for key, seen in prices.items() if len(seen) != 1}


def settle(batch, windows, outcomes, conflicts):
    row = batch[HYBRID]
    origin, created = stamp(row['origin']), stamp(row['created_at'])
    if row['base_price'] is None:
        return None, 'no_eligible_anchor'
    target = json.loads(row['target_json'])
    base, _ = select_event(outcomes, {'kind': 'calendar', 'endpoint': origin.isoformat()}, origin, origin)
    if base is None:
        return None, 'awaiting_certified_anchor'
    base_clocks = event_clocks(base)
    if (base['decision_key'] in conflicts or base['price'] != row['base_price']
            or json.loads(base['payload_json'])['source_date'] != target['base_source_date']
            or not all(clock.strictly_before(origin) for clock in base_clocks)):
        return None, 'anchor_disagreement'
    coverage = [stamp(window['end']) for window in windows
                if stamp(window['start']) <= min(clock.lower for clock in base_clocks) and stamp(window['end']) > created]
    if not coverage:
        return None, 'awaiting_certified_coverage'
    actual, reason = select_event(outcomes, target, origin, max(coverage))
    if actual is None:
        return None, reason
    if actual['decision_key'] in conflicts:
        return None, 'conflicting_official_editions'
    publication, _ = event_clocks(actual)
    if not publication.after(created) or not publication.strictly_before(stamp(actual['available_at'])):
        return None, 'target_not_proven_after_issuance'
    return actual, 'certified'


def reserve_settlement(ledger, run_id, actual):
    """Keep the first certified assignment when later evidence changes eligibility."""
    decision_key = actual['decision_key']
    with ledger.db:
        ledger.db.execute('BEGIN IMMEDIATE')
        matches = ledger.db.execute("""SELECT json_extract(payload_json, '$.inputs') FROM snapshots
            WHERE mode=? AND (json_extract(payload_json, '$.inputs.decision_key')=?
                OR json_extract(payload_json, '$.inputs.run_id')=?)""", (SETTLEMENT, decision_key, run_id)).fetchall()
        for match in matches:
            frozen = json.loads(match[0])
            if frozen['run_id'] != run_id or frozen['decision_key'] != decision_key:
                return False
        if not matches:
            ledger.snapshot(actual['publication_timestamp'], SETTLEMENT,
                            dict(protocol_version=VERSION, run_id=run_id,
                                 decision_key=decision_key, outcome_id=actual['id']))
    return True


def scorecard(ledger, *, assessment=None):
    assessment = assessment or trial.now()
    batches = [batch for batch in read_batches(ledger.db) if stamp(batch[HYBRID]['created_at']) < assessment]
    windows, outcomes, conflicts = certified_evidence(ledger.db, assessment)
    attempts, selected_attempts, cases = {}, {}, {}
    excluded = Counter()
    seen_targets, seen_anchors = set(), set()
    for batch in batches:
        reference = batch[HYBRID]
        experiment = reference['experiment']
        prices = {model: row['predicted_price'] for model, row in batch.items()}
        attempt = dict(prices=prices, origin=reference['origin'])
        attempts.setdefault(experiment, []).append(attempt)
        target = json.loads(reference['target_json'])
        anchor_day = target['base_source_date']
        if target['entry_cutoff'] and stamp(reference['created_at']) >= stamp(target['entry_cutoff']):
            excluded['missed_entry_cutoff'] += 1
            continue
        if anchor_day and anchor_day in seen_anchors:
            excluded['repeat_anchor_skipped_by_rule'] += 1
            continue
        if anchor_day:
            seen_anchors.add(anchor_day)
            selected_attempts.setdefault(experiment, []).append(attempt)
        actual, status = settle(batch, windows, outcomes, conflicts)
        if actual is None:
            excluded[status] += 1
            continue
        key = actual['decision_key']
        if key in seen_targets:
            excluded['duplicate_certified_target'] += 1
            continue
        if not reserve_settlement(ledger, reference['run_id'], actual):
            excluded['prior_certified_assignment_retained'] += 1
            continue
        seen_targets.add(key)
        day = event_clocks(actual)[0].lower.astimezone(BEIRUT).date().isoformat()
        cases.setdefault(experiment, []).append(dict(kind='official_match', day=day, decision_key=key,
            actual=actual['price'], base=reference['base_price'], prices=prices,
            origin=reference['origin'], forecasts=prices, anchor_price=reference['base_price']))
        for row in batch.values():
            if row['status'] == 'issued':
                ledger._score(row['id'], actual['id'], 'official_match')

    cohorts = []
    for experiment, origins in attempts.items():
        cohort_cases = sorted(cases.get(experiment, []), key=lambda case: (case['day'], case['origin']))
        summary = prospective_summary(selected_attempts.get(experiment, []), cohort_cases,
            {model: f'{experiment}:{model}' for model in FAMILIES}, evidence='official_match',
            horizon=trial.HORIZON, deadband=trial.RULE['deadband_lbp'])
        available = {model: sum(row['prices'][model] is not None for row in origins) for model in FAMILIES}
        summary.update(experiment_id=experiment,
                       all_snapshot_availability={model: dict(attempted=len(origins), issued=count,
                           abstained=len(origins)-count, coverage=count/len(origins),
                           abstention_rate=(len(origins)-count)/len(origins)) for model, count in available.items()},
                       first_origin=min(row['origin'] for row in origins),
                       last_origin=max(row['origin'] for row in origins), anchor_cohort='certified_official_anchor_at_origin',
                       review_20_reached=len(cohort_cases)>=20, comparison_50_reached=len(cohort_cases)>=50,
                       ridge_vs_hybrid=trial.comparison(cohort_cases, RIDGE, HYBRID),
                       common_pairs_50_reached=summary['common_origins']['n']>=50)
        cohorts.append(summary)
    return dict(protocol_version=VERSION, horizon=trial.HORIZON, batches=len(batches),
                certified_distinct=len(seen_targets), provisional_distinct=0, unsettled_or_duplicate=dict(excluded),
                cohorts=cohorts, review_milestones={'settlement': 20, 'substantive_comparison': 50},
                review_status='independent_review_required' if any(
                    cohort['common_pairs_50_reached'] for cohort in cohorts) else 'collecting_evidence')
