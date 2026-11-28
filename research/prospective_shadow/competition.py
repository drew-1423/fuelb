"""Local-only FuelB next-decision competition. No production write paths."""
from argparse import ArgumentParser
from collections import Counter
from contextlib import closing
from datetime import datetime, timezone
import gzip
from hashlib import file_digest, sha256
import json
from pathlib import Path
import tomllib
from urllib.parse import urlparse
from urllib.request import urlopen

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge
from sklearn.preprocessing import StandardScaler

from lebanon_fuel.automation.publication import hydrate, validate_manifest
from lebanon_fuel.automation.state import refresh_lock, write_json
from lebanon_fuel.domain import BEIRUT, current_price_history
from lebanon_fuel.forecasting.live import anchor_check, current_context, quantitative, strict_feature_frame
from lebanon_fuel.validation.decision_events import event_clocks, select_event, stamp
from lebanon_fuel.validation.ledger import ForecastLedger, hashed
from lebanon_fuel.validation.shadow import _runtime

HOME = Path(__file__).resolve().parent
STATE = HOME / 'state'
RUNTIME = HOME / 'runtime'
LEDGER = STATE / 'competition.sqlite'
FREEZE = STATE / 'experiment.json'
POINTER = 'https://raw.githubusercontent.com/drew-1423/fuelb/main/reports/operations/published_storage.json'
BASE_COMMIT = 'bbe98df146995b0315380289c81671460708ea61'
MODE = 'prospective_shadow'
HORIZON = 'decision_1'
FAMILIES = ('G_hybrid', 'A_no_change', 'R_simple_ridge')
FEATURES = ('x_domestic_change_lag1', 'x_nyh_gasoline_return5', 'x_brent_return5', 'x_structural_delta_lbp_20l')
GOVERNMENT = {'energyandwater.gov.lb', 'dgo.gov.lb', 'pcm.gov.lb'}
RULE = dict(review_n=20, substantive_n=50, min_mae_gain=.05, max_coverage_loss=.05,
            max_direction_loss=.05, max_bias_worsening_lbp=5000, critical_regime_mae_tolerance=.05,
            block_lengths=[4, 8], bootstrap_draws=10000, seed=4213, deadband_lbp=3000,
            tax_regime_start='2026-02-17', tax_regime_basis='MoEW Decision 43 date cited by Customs Decision 13/2026',
            sample='earliest complete attempt per certified next decision, including abstentions',
            promotion='independent review only')


def now():
    return datetime.now(timezone.utc)


def read(path):
    return json.loads(path.read_text())


def digest(path):
    with path.open('rb') as stream:
        return file_digest(stream, 'sha256').hexdigest()


def inputs():
    paths = [Path(__file__), RUNTIME/'config/project.toml', RUNTIME/'config/live_forecasting.json',
             RUNTIME/'config/forecasting_research.json']
    paths += sorted((RUNTIME/'src/lebanon_fuel').rglob('*.py'))
    return {str(p.relative_to(HOME)): digest(p) for p in paths}


def freeze():
    config = read(RUNTIME/'config/live_forecasting.json')
    hybrid = next(c for c in config['quantitative_candidates'] if c['horizon']==HORIZON and c['family']==config['pinned_family'])
    path = RUNTIME/hybrid['path']/'bundle.joblib'
    if digest(path) != hybrid['artifact_sha256'] or hybrid['family']!='G_hybrid':
        raise ValueError('Published Hybrid artifact mismatch')
    train_path = RUNTIME/'research/evidence/frozen_design/development_design.csv.gz'
    with gzip.open(train_path, 'rb') as stream:
        design_sha = file_digest(stream,'sha256').hexdigest()
    if design_sha != '660426cf6abcf621ae245d1a743d84c0f77056e0bcb094ddca226361df2cc2b1':
        raise ValueError('Frozen design mismatch')
    target = 'target_change_lbp_20l'
    columns = ['partition','regime','horizon','origin','label_end','base_revision_id',*FEATURES,target]
    design = pd.read_csv(train_path,usecols=columns)
    cutoff = stamp('2026-06-01T00:00:00+03:00')
    train = design.loc[(design.partition=='development') & (design.regime=='stabilized_fx_2023_2026')
                       & (design.horizon==HORIZON) & (pd.to_datetime(design.origin,format='mixed',utc=True)<cutoff)
                       & (pd.to_datetime(design.label_end,format='mixed',utc=True)<cutoff)].dropna(subset=[*FEATURES,target])
    if train.base_revision_id.nunique()<50 or not np.isfinite(train[[*FEATURES,target]]).all().all():
        raise ValueError('Insufficient mature Ridge training inputs')
    x = train[list(FEATURES)]
    transform = StandardScaler().fit(x)
    model = Ridge(alpha=10).fit(transform.transform(x),train[target]/10000)
    coef = 10000*model.coef_/transform.scale_
    ridge = dict(features=list(FEATURES),alpha=10,coefficients=coef.tolist(),
                 intercept=float(10000*model.intercept_-coef@transform.mean_),n=len(train),
                 distinct_base_revisions=int(train.base_revision_id.nunique()),max_maturity=train.label_end.max())
    body = dict(frozen_at=now().isoformat(),baseline_commit=BASE_COMMIT,hybrid=hybrid,
                max_anchor_age=config['anchor_maximum_age_days'],max_spot_age=config['market_maximum_age_days'],
                max_lagged_age=config['tier2_lagged_spot_maximum_age_days'],design_sha256=design_sha,
                inputs=inputs(),runtime=_runtime(),ridge=ridge,rule=RULE,models=list(FAMILIES))
    body['experiment_id'] = hashed(body)
    with FREEZE.open('x') as file:
        file.write(json.dumps(body,indent=2,allow_nan=False)+'\n')
    return body


def manifest(*, verify_inputs=False):
    body = read(FREEZE)
    checksum = body.pop('experiment_id')
    if hashed(body)!=checksum or body['rule']!=RULE or body['models']!=list(FAMILIES):
        raise ValueError('Changed freeze manifest or rule')
    if verify_inputs and (body['inputs']!=inputs() or body['runtime']!=_runtime()):
        raise ValueError('Forecast code or environment changed since freeze')
    return dict(body,experiment_id=checksum)


def sync():
    with urlopen(POINTER,timeout=20) as response:
        remote = json.load(response)
    validate_manifest(remote)
    current = read(STATE/'storage.json')
    if remote['repository']!='drew-1423/fuelb' or stamp(remote['created_at']) < stamp(current['created_at']):
        raise ValueError('Unexpected or older published data snapshot')
    if remote['tag'] == current['tag']:
        if remote != current:
            raise ValueError('Published manifest changed under an existing tag')
    else:
        hydrate(remote,RUNTIME,database_only=True)
        write_json(STATE/'storage.json',remote)
    return remote


def issue(spec, storage, ledger):
    path = RUNTIME/'data/lebanon_fuel.sqlite'
    for name in ('lebanon_fuel.sqlite','forecast_ledger.sqlite'):
        if digest(RUNTIME/'data'/name)!=storage['databases'][name]['sha256']:
            raise ValueError(f'Local copy does not match published snapshot: {name}')
    run_id = spec['experiment_id']+'-'+storage['tag']
    existing = ledger.db.execute('SELECT id,status,predicted_price,created_at,snapshot_id FROM forecasts WHERE run_id=? ORDER BY id',(run_id,)).fetchall()
    if existing:
        if len(existing)!=len(FAMILIES):
            raise ValueError('Incomplete immutable batch')
        return dict(run_id=run_id,state='already_recorded',forecasts=dict(zip(FAMILIES,map(dict,existing))))
    origin = now()
    if origin<=stamp(spec['frozen_at']) or stamp(storage['created_at'])>=origin:
        raise ValueError('Origin must follow both the freeze and the data publication')
    settings=tomllib.loads((RUNTIME/'config/project.toml').read_text())
    records,histories=current_context(RUNTIME,settings,origin)
    records=current_price_history(records)
    anchor,reason=anchor_check(records,origin,spec['max_anchor_age'],allow_provisional=True)
    market={sid: rows[-1] for sid,rows in histories.items() if rows}
    frame=None
    frame_reason=None
    if anchor:
        try:
            frame=strict_feature_frame(RUNTIME,records,histories,origin,HORIZON)
        except (ValueError, KeyError, RuntimeError) as exc:
            frame_reason=str(exc)
    anchor_price=anchor['price_lbp_20l'] if anchor else None
    anchor_date=anchor['source_date'] if anchor else None
    snapshot=dict(experiment_id=spec['experiment_id'],storage_tag=storage['tag'],database_sha256=digest(path),
                  anchor=anchor,market={sid:{k:r[k] for k in ('id','capture_id','observation_date','available_at','value','unit')}
                                        for sid,r in market.items()},
                  features=json.loads(frame.to_json(orient='records',double_precision=15))[0] if frame is not None else None)
    hybrid=None
    if anchor and frame is not None:
        try:
            # Both numerical challengers use identical commodity and anchor eligibility.
            hybrid,_,_=quantitative(RUNTIME,spec['hybrid'],frame,anchor,market,origin,
                spec['max_spot_age'],allow_lagged_spot=True,lagged_spot_maximum_age_days=spec['max_lagged_age'])
        except (ValueError, KeyError, OSError, TypeError, RuntimeError, ArithmeticError) as exc:
            frame_reason=str(exc)
    items=[]
    for family in FAMILIES:
        prediction=None
        problem=reason
        if anchor:
            if family=='A_no_change':
                prediction=0.
            elif hybrid is None:
                problem=frame_reason or 'Strict feature frame unavailable'
            else:
                try:
                    values=frame.iloc[0][list(FEATURES)].to_numpy(float)
                    prediction=hybrid if family=='G_hybrid' else float(np.dot(values,spec['ridge']['coefficients'])+spec['ridge']['intercept'])
                    if not np.isfinite(prediction) or anchor_price+prediction<=0:
                        raise ValueError('Invalid numerical forecast')
                except (ValueError, KeyError, OSError, TypeError, RuntimeError, ArithmeticError) as exc:
                    prediction,problem=None,str(exc)
        artifact = spec['hybrid']['artifact_sha256'] if family=='G_hybrid' else hashed(
            spec['ridge'] if family=='R_simple_ridge' else {'change':0})
        items.append(dict(run_id=run_id,origin=origin.isoformat(),mode=MODE,horizon=HORIZON,
            model_version=spec['experiment_id']+'-'+family,
            model_metadata=dict(family=family,experiment_id=spec['experiment_id'],artifact_sha256=artifact),
            snapshot_payload=snapshot,target=dict(kind='decision',steps=1,experiment_id=spec['experiment_id'],
                family=family,conditional_anchor_source_date=anchor_date),
            base_price=anchor_price,prediction=prediction,reasons=[problem] if problem else []))
    ids=ledger.issue_batch(items)
    return dict(run_id=run_id,state='recorded',origin_beirut=origin.astimezone(BEIRUT).isoformat(),
                anchor_price=anchor_price,forecasts={item['target']['family']:dict(forecast_id=fid,snapshot_id=sid,
                price=anchor_price+item['prediction'] if item['prediction'] is not None else None,reasons=item['reasons'])
                for item,(fid,sid) in zip(items,ids)})


def reviewed_time(value):
    result=datetime.fromisoformat(value.replace('Z','+00:00'))
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError('Official evidence needs an explicit timezone offset')
    return result.astimezone(timezone.utc)


def government_url(url):
    parts=urlparse(url)
    host=(parts.hostname or '').removeprefix('www.').removeprefix('en.')
    return parts.scheme=='https' and host in GOVERNMENT and parts.username is None and parts.password is None


def preserve(path, group):
    content=path.read_bytes()
    if not content or len(content)>20_000_000:
        raise ValueError('Evidence must be nonempty and at most 20 MB')
    checksum=sha256(content).hexdigest()
    dest=STATE/'evidence'/group/checksum
    dest.parent.mkdir(parents=True,exist_ok=True)
    if dest.exists():
        if digest(dest)!=checksum:
            raise ValueError('Archived evidence checksum mismatch')
    else:
        with dest.open('xb') as out:
            out.write(content)
    return dict(sha256=checksum,relative_path=str(dest.relative_to(STATE)))


def review(ledger, path):
    item=read(path)
    if not item['reviewer'].strip() or not item['decision_number'].strip():
        raise ValueError('Named reviewer and official decision number required')
    for field in ('government_pdf_url','publication_evidence_url','effective_evidence_url'):
        if not government_url(item[field]):
            raise ValueError(f'Official government HTTPS URL required for {field}')
    pdf=path.parent/item['government_pdf']
    if not pdf.read_bytes().startswith(b'%PDF-'):
        raise ValueError('Preserve the original government PDF')
    pub,eff=map(reviewed_time,(item['publication_timestamp'],item['effective_timestamp']))
    source_day=eff.astimezone(BEIRUT).date().isoformat()
    if not pub<=now() or not isinstance(item['gasoline95_lbp_20l'],int) or isinstance(item['gasoline95_lbp_20l'],bool):
        raise ValueError('Price must be an integer LBP/20 L and the publication cannot be in the future')
    if eff<pub or item['gasoline95_lbp_20l']<=0:
        raise ValueError('Require proven issuance before effectiveness and a positive SP95 price')
    pdf_ref=preserve(pdf,'official')
    clocks={key:preserve(path.parent/item[key],'official') for key in ('publication_evidence','effective_evidence')}
    key='lb-moew:'+pub.astimezone(BEIRUT).strftime('%Y')+':'+item['decision_number'].strip().casefold()
    previous=ledger.db.execute('SELECT * FROM outcomes WHERE decision_key=? ORDER BY id',(key,)).fetchall()
    evidence=dict(reviewer=item['reviewer'],source_date=source_day,decision_number=item['decision_number'].strip(),
        grade='95 RON',unit='LBP/20L',original=pdf_ref,clock_sources=clocks,
        clock_evidence_urls={k:item[k] for k in ('publication_evidence_url','effective_evidence_url')})
    semantic=dict(evidence,publication_timestamp=pub.isoformat(),effective_timestamp=eff.isoformat(),price=item['gasoline95_lbp_20l'])
    source_hash=hashed(semantic)
    if any(r['source_hash']==source_hash for r in previous):
        return key
    ledger.outcome(key,now().isoformat(),item['gasoline95_lbp_20l'],item['government_pdf_url'],
                   'document_verified',source_hash,semantic,pub.isoformat(),eff.isoformat())
    return key


def certify(ledger, path):
    item=read(path)
    start,end=map(reviewed_time,(item['from'],item['through']))
    if not start<end<now() or item.get('complete') is not True or not item['reviewer'].strip() or not government_url(item['evidence_url']):
        raise ValueError('Complete reviewed past coverage and official archive evidence are required')
    proof=preserve(path.parent/item['evidence'],'official')
    body=dict(start=start.isoformat(),end=end.isoformat(),reviewer=item['reviewer'],proof=proof,evidence_url=item['evidence_url'])
    return ledger.snapshot(end.isoformat(),'competition_coverage_review',body)


def evidence_valid(ref):
    path=(STATE/ref['relative_path']).resolve()
    return (STATE/'evidence').resolve() in path.parents and path.is_file() and digest(path)==ref['sha256']


def cases(ledger, spec):
    """Re-derive eligibility with current official editions and preserved coverage."""
    reports=ledger.db.execute("SELECT * FROM snapshots WHERE mode='competition_coverage_review' ORDER BY id").fetchall()
    windows=[(r['id'],json.loads(r['payload_json'])['inputs']) for r in reports]
    if any(not evidence_valid(w['proof']) for _,w in windows):
        raise ValueError('Certified coverage evidence is missing or altered')
    outcomes=ledger.db.execute("SELECT * FROM outcomes WHERE verification_status='document_verified' ORDER BY id").fetchall()
    prices_by_decision={}
    for event in outcomes:
        proof=json.loads(event['payload_json'])
        if not all(evidence_valid(ref) for ref in [proof['original'],*proof['clock_sources'].values()]):
            raise ValueError('Official pricing or clock evidence is missing or altered')
        prices_by_decision.setdefault(event['decision_key'],set()).add(event['price'])
    if any(len(prices)>1 for prices in prices_by_decision.values()):
        raise ValueError('Conflicting editions of an official decision require independent review before scoring')
    rows=ledger.db.execute("SELECT * FROM forecasts WHERE mode=? AND json_extract(target_json,'$.experiment_id')=? ORDER BY id",
                           (MODE,spec['experiment_id'])).fetchall()
    batches={}
    for row in rows:
        target=json.loads(row['target_json'])
        batches.setdefault(row['run_id'],{})[target['family']]=row
    selected={}
    status=Counter()
    for batch in batches.values():
        if set(batch)!=set(FAMILIES) or len({(r['origin'],r['created_at'],r['snapshot_id']) for r in batch.values()})!=1:
            raise ValueError('Forecast batch is not a complete, simultaneous triplet')
        sample=batch['A_no_change']
        origin,created=map(stamp,(sample['origin'],sample['created_at']))
        start_price=sample['base_price']
        base,_=select_event(outcomes,{'kind':'calendar','endpoint':origin.isoformat()},origin,origin)
        if base is None:
            status['awaiting_certified_anchor']+=1
            continue
        published,effective=event_clocks(base)
        base_day=json.loads(base['payload_json'])['source_date']
        declared=json.loads(sample['target_json'])['conditional_anchor_source_date']
        if (not published.strictly_before(origin) or not effective.strictly_before(origin)
                or (start_price is not None and (base['price']!=start_price or base_day!=declared))):
            status['anchor_disagreement']+=1
            continue
        eligible=[(key,stamp(w['end'])) for key,w in windows
                  if stamp(w['start'])<=min(published.lower,effective.lower) and stamp(w['end'])>created]
        if not eligible:
            status['awaiting_certified_coverage']+=1
            continue
        coverage_id,through=max(eligible,key=lambda pair:(pair[1],pair[0]))
        actual,reason=select_event(outcomes,{'kind':'decision','steps':1},origin,through)
        if actual is None:
            status[reason]+=1
            continue
        target_clock,_=event_clocks(actual)
        if not target_clock.strictly_before(stamp(actual['created_at'])) or not target_clock.after(created):
            status['target_not_proven_after_issuance']+=1
            continue
        key=actual['decision_key']
        if key in selected:
            status['duplicate_decision_attempt']+=1
            continue
        selected[key]=dict(official_decision=key,anchor_price=base['price'],outcome_id=actual['id'],
            actual=actual['price'],publication=actual['publication_timestamp'],origin=sample['origin'],
            regime='post_2026_feb_excise' if target_clock.lower.astimezone(BEIRUT).date().isoformat()>=RULE['tax_regime_start'] else 'earlier',
            coverage_id=coverage_id,forecasts={family:r['predicted_price'] for family,r in batch.items()},
            forecast_ids={family:r['id'] for family,r in batch.items()})
        for row in batch.values():
            if row['status']=='issued':
                ledger._score(row['id'],actual['id'],'official_match')
    return sorted(selected.values(),key=lambda row:row['publication']),dict(status),len(batches)


def metrics(rows, family):
    rows=[r for r in rows if r['forecasts'][family] is not None]
    if not rows:
        return dict(n=0,mae=None,rmse=None,bias=None,direction_accuracy=None)
    forecasts=np.array([r['forecasts'][family] for r in rows])
    actual=np.array([r['actual'] for r in rows])
    anchor=np.array([r['anchor_price'] for r in rows])
    error=forecasts-actual
    direction=lambda x: np.where(abs(x)<=RULE['deadband_lbp'],0,np.sign(x))
    return dict(n=len(rows),mae=float(abs(error).mean()),rmse=float(np.sqrt(np.mean(error**2))),
                bias=float(error.mean()),direction_accuracy=float(np.mean(direction(forecasts-anchor)==direction(actual-anchor))))


def comparison(rows, family, reference):
    paired=[r for r in rows if r['forecasts'][family] is not None and r['forecasts'][reference] is not None]
    lhs,rhs=metrics(paired,family),metrics(paired,reference)
    gain=None if not rhs['mae'] else 1-lhs['mae']/rhs['mae']
    intervals={}
    if gain is not None and len(paired)>=RULE['review_n']:
        loss=np.array([[abs(r['forecasts'][m]-r['actual']) for m in (family,reference)] for r in paired])
        n=len(paired)
        for size in RULE['block_lengths']:
            starts=np.random.default_rng(RULE['seed']).integers(0,n,(RULE['bootstrap_draws'],int(np.ceil(n/size))))
            index=((starts[...,None]+np.arange(size))%n).reshape(len(starts),-1)[:,:n]
            totals=loss[index].sum(axis=1)
            nonzero=totals[:,1]>0
            intervals[str(size)]=np.quantile(1-totals[nonzero,0]/totals[nonzero,1],[.025,.975]).tolist() if nonzero.any() else None
    return dict(pairs=len(paired),gain=gain,paired_95_intervals=intervals,candidate=lhs,reference=rhs)


def scorecard(ledger,spec):
    selected,status,n=cases(ledger,spec)
    regimes={}
    for key in ('overall','earlier','post_2026_feb_excise'):
        subset=[r for r in selected if key=='overall' or r['regime']==key]
        regimes[key]=dict(certified_distinct=len(subset),models={f:metrics(subset,f) for f in FAMILIES},
            comparisons={f:comparison(subset,'R_simple_ridge',f) for f in ('G_hybrid','A_no_change')})
    overall=regimes['overall']
    reasons=[]
    if len(selected)<RULE['review_n']:
        reasons.append('fewer_than_20_certified_outcomes')
    if len(selected)<RULE['substantive_n']:
        reasons.append('fewer_than_50_certified_outcomes')
    for reference,c in overall['comparisons'].items():
        if c['pairs']<RULE['substantive_n'] or c['gain'] is None or c['gain']<RULE['min_mae_gain']:
            reasons.append('insufficient_paired_mae_gain_vs_'+reference)
        if len(c['paired_95_intervals'])!=len(RULE['block_lengths']) or any(
                ci is None or ci[0]<=0 for ci in c['paired_95_intervals'].values()):
            reasons.append('improvement_interval_not_above_zero_vs_'+reference)
        if len(selected) and (overall['models'][reference]['n']-overall['models']['R_simple_ridge']['n'])/len(selected)>RULE['max_coverage_loss']:
            reasons.append('issuance_coverage_regression_vs_'+reference)
        if c['pairs'] and (c['reference']['direction_accuracy']-c['candidate']['direction_accuracy']>RULE['max_direction_loss']
                           or abs(c['candidate']['bias'])-abs(c['reference']['bias'])>RULE['max_bias_worsening_lbp']):
            reasons.append('direction_or_bias_regression_vs_'+reference)
        fiscal=regimes['post_2026_feb_excise']['comparisons'][reference]
        if fiscal['pairs']<RULE['review_n'] or (fiscal['gain'] is not None and fiscal['gain']< -RULE['critical_regime_mae_tolerance']):
            reasons.append('post_excise_evidence_or_regression_vs_'+reference)
    return dict(experiment_id=spec['experiment_id'],batches=n,unselected_attempts=status,regimes=regimes,
                cases=selected,integrity=ledger.integrity(),review_status='withheld' if reasons else 'eligible_for_independent_review',
                reasons=reasons,production_changed=False)


def main():
    cli=ArgumentParser(description=__doc__)
    cli.add_argument('operation',choices=('freeze','cycle','start','review','certify','report'))
    cli.add_argument('manifest_path',nargs='?',type=Path)
    args=cli.parse_args()
    with refresh_lock(STATE):
        if args.operation=='freeze':
            result=freeze()
        else:
            spec=manifest(verify_inputs=args.operation in ('cycle','start'))
            ledger_path=LEDGER.resolve()
            if STATE.resolve() not in ledger_path.parents or ledger_path.name!='competition.sqlite':
                raise ValueError('Shadow ledger escaped its dedicated state directory')
            with closing(ForecastLedger(ledger_path)) as ledger:
                if args.operation in ('cycle','start'):
                    storage=sync() if args.operation=='cycle' else read(STATE/'storage.json')
                    result=issue(spec,storage,ledger)
                    write_json(STATE/'latest-issue.json',result)
                elif args.operation=='review':
                    result={'reviewed_decision':review(ledger,args.manifest_path)}
                elif args.operation=='certify':
                    result={'coverage_id':certify(ledger,args.manifest_path)}
                else:
                    result=scorecard(ledger,spec)
                write_json(STATE/'scorecard.json',scorecard(ledger,spec) if args.operation!='report' else result)
        print(json.dumps(result,ensure_ascii=False,indent=2,allow_nan=False))


if __name__=='__main__':
    main()
