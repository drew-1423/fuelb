"""Regression checks using an isolated fixture ledger."""
from datetime import datetime, timedelta, timezone
import json

import pytest

import competition as c
from lebanon_fuel.validation.ledger import ForecastLedger


def manifest(tmp_path, name, body):
    output=tmp_path/(name+'.json')
    output.write_text(json.dumps(body))
    return output


def test_complete_triplets_count_one_official_decision(tmp_path, monkeypatch):
    monkeypatch.setattr(c,'STATE',tmp_path)
    (tmp_path/'table.pdf').write_bytes(b'%PDF-1.7 fixture')
    (tmp_path/'clock.html').write_text('Fixture only')
    (tmp_path/'archive.html').write_text('Complete fixture sequence')
    t=datetime.now(timezone.utc)
    origin=t-timedelta(hours=2)
    monkeypatch.setattr('lebanon_fuel.validation.ledger.now',lambda:(origin+timedelta(seconds=1)).isoformat())
    spec=dict(experiment_id='isolated-fixture')
    ledger=ForecastLedger(tmp_path/'fixture.sqlite')
    try:
        for run_id in ('first','repeat'):
            ledger.issue_batch([dict(run_id=run_id,mode=c.MODE,horizon=c.HORIZON,
                model_version=f'model-{f}',model_metadata=dict(family=f),origin=origin.isoformat(),snapshot_payload={},
                target=dict(kind='decision',steps=1,family=f,experiment_id=spec['experiment_id'],
                            conditional_anchor_source_date=(t-timedelta(days=1)).astimezone(c.BEIRUT).date().isoformat()),
                base_price=2158000,prediction=p) for f,p in zip(c.FAMILIES,(-47000,0,-41000))])
        assert c.scorecard(ledger,spec)['regimes']['overall']['certified_distinct']==0
        monkeypatch.setattr(c,'now',lambda:t)
        monkeypatch.setattr('lebanon_fuel.validation.ledger.now',lambda:t.isoformat())
        for number,when,price in [('101',t-timedelta(days=1),2158000),('102',t-timedelta(hours=1),2100000)]:
            file=manifest(tmp_path,number,dict(reviewer='Fixture',decision_number=number,
                government_pdf='table.pdf',government_pdf_url='https://dgo.gov.lb/table.pdf',
                publication_evidence='clock.html',effective_evidence='clock.html',
                publication_evidence_url='https://dgo.gov.lb/clock',
                effective_evidence_url='https://dgo.gov.lb/clock',publication_timestamp=when.isoformat(),
                effective_timestamp=when.isoformat(),gasoline95_lbp_20l=price))
            assert c.review(ledger,file)==c.review(ledger,file)
        assert c.scorecard(ledger,spec)['regimes']['overall']['certified_distinct']==0
        c.certify(ledger,manifest(tmp_path,'coverage',{'reviewer':'Fixture','complete':True,
            'from':(t-timedelta(days=2)).isoformat(),'through':(t-timedelta(minutes=5)).isoformat(),
            'evidence':'archive.html','evidence_url':'https://dgo.gov.lb/archive'}))
        result=c.scorecard(ledger,spec)
        assert result['regimes']['post_2026_feb_excise']['certified_distinct']==1
        assert result['unselected_attempts']['duplicate_decision_attempt']==1
        assert result['integrity']['evaluations']==3
        assert c.scorecard(ledger,spec)['integrity']['evaluations']==3
        assert result['review_status']=='withheld'
        assert result['regimes']['overall']['models']['G_hybrid']['mae']==11000
    finally:
        ledger.close()


def test_naive_clocks_and_nongovernment_urls_rejected():
    with pytest.raises(ValueError,match='offset'):
        c.reviewed_time('2026-11-27T10:00:00')
    assert c.government_url('https://en.dgo.gov.lb/decision.pdf')
    assert not c.government_url('https://energyandwater.gov.lb.example.org/decision.pdf')


def test_paired_metrics_keep_abstentions_out_of_numeric_errors():
    rows=[{'actual':100,'anchor_price':90,'forecasts':{'G_hybrid':120,'R_simple_ridge':None}},
          {'actual':110,'anchor_price':90,'forecasts':{'G_hybrid':125,'R_simple_ridge':108}}]
    result=c.comparison(rows,'R_simple_ridge','G_hybrid')
    assert result['pairs']==1
    assert result['candidate']['mae']==2
    assert result['reference']['mae']==15
    assert not result['paired_95_intervals']
