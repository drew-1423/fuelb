"""Run the sealed competition and carry its state between ephemeral cloud jobs."""
from argparse import ArgumentParser
from contextlib import closing
import json
from pathlib import Path
import re
import shutil
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile

import competition as trial
from lebanon_fuel.automation.publication import hydrate, validate_manifest
from lebanon_fuel.automation.state import write_json
from lebanon_fuel.validation.ledger import ForecastLedger

CORE = {'competition.sqlite', 'experiment.json', 'storage.json'}
REPORTS = {'scorecard.json', 'latest-issue.json'}
EVIDENCE = re.compile(r'evidence/official/[a-f0-9]{64}')
MAX_STATE = 80 * 1024 * 1024
SEED_SHA = '14424df2f58613014b0ddb25d586e0e6748d620c66bed375bec3d0cad3eccedc'
SEAL_SHA = '8d39be9096f30d4b07f2b404348a141d316cd33b07c149e7c98600760888f6e9'
FIRST_HASHES = {
    1: '0d4bdf4c08a61fadf1a7c93698f41d8f4195e093526c3069ef07b00a7f0dc150',
    2: '8f3551b8bafcea1686cbc3f00f06a9698dae73c06450d9e29541bea914d246d0',
    3: 'ac4d16050b498518c1ecbf5e3948e8e4874b2d3c55cda2c015d870413bc574b8',
}


def allowed(name):
    return name in CORE | REPORTS or EVIDENCE.fullmatch(name) is not None


def unpack(archive, expected_digest):
    if trial.digest(archive) != expected_digest:
        raise ValueError('Published competition archive checksum mismatch')
    with ZipFile(archive) as bundle:
        info = bundle.infolist()
        names = [member.filename for member in info]
        if (len(set(names))!=len(names) or not CORE.issubset(names)
                or any(not allowed(n) for n in names)
                or sum(member.file_size for member in info)>MAX_STATE):
            raise ValueError('Invalid competition archive inventory')
        for name in names:
            dest=trial.STATE/name
            dest.parent.mkdir(parents=True,exist_ok=True)
            with bundle.open(name) as source, dest.open('xb') as target:
                shutil.copyfileobj(source,target)


def restore(archive, expected_digest):
    trial.STATE.mkdir(exist_ok=True)
    unpack(archive,expected_digest) if archive is not None else unpack(trial.HOME/'seed.zip',SEED_SHA)
    seal=trial.STATE/'experiment.json'
    if trial.digest(seal)!=SEAL_SHA:
        raise ValueError('Restored original experiment seal changed')
    spec=trial.manifest(verify_inputs=True)
    # The sealed runtime uses its original ledger API on this private unpacked copy.
    with closing(ForecastLedger(trial.LEDGER)) as ledger:
        if ledger.db.execute('PRAGMA quick_check').fetchone()[0]!='ok':
            raise ValueError('Competition database is corrupt')
        ledger.integrity()
        first=dict(ledger.db.execute('SELECT id,record_hash FROM forecasts WHERE id<=3'))
        if first!=FIRST_HASHES:
            raise ValueError('Original prospective issuance no longer matches the audit ledger')
    return spec


def pack(archive):
    files=[p for p in sorted(trial.STATE.rglob('*')) if p.is_file()]
    names={p.relative_to(trial.STATE).as_posix():p for p in files}
    if not CORE.issubset(names) or sum(p.stat().st_size for n,p in names.items() if allowed(n))>MAX_STATE:
        raise ValueError('Competition exceeds its archive storage limit')
    with ZipFile(archive,'x',compression=ZIP_DEFLATED,compresslevel=6) as bundle:
        for name,path in names.items():
            if allowed(name):
                bundle.write(path,name)


def review_case(ledger,key):
    if not re.fullmatch(r'[a-z0-9][a-z0-9-]{0,63}',key):
        raise ValueError('Review case must be a simple folder name')
    directory=trial.HOME/'reviews'/key
    if not directory.is_dir():
        raise ValueError('Reviewed case folder is missing')
    seen=False
    for path in sorted(directory.glob('decision-*.json')):
        entry=trial.read(path)
        for field in ('government_pdf','publication_evidence','effective_evidence'):
            proof=(directory/entry[field]).resolve()
            if directory.resolve() not in proof.parents:
                raise ValueError('Decision evidence must stay inside its review folder')
        trial.review(ledger,path)
        seen=True
    coverage=directory/'coverage.json'
    if coverage.is_file():
        proof=(directory/trial.read(coverage)['evidence']).resolve()
        if directory.resolve() not in proof.parents:
            raise ValueError('Coverage evidence must stay inside its review folder')
        trial.certify(ledger,coverage)
        seen=True
    if not seen:
        raise ValueError('Review case has no decision or coverage manifest')


def run(args):
    spec=restore(args.previous,args.previous_sha)
    if args.previous is not None and trial.digest(trial.LEDGER)!=args.previous_db:
        raise ValueError('Restored shadow database does not match release manifest')
    current=trial.read(trial.STATE/'storage.json')
    with closing(ForecastLedger(trial.LEDGER)) as ledger:
        if args.review_case:
            review_case(ledger,args.review_case)
        if not args.verify_seed:
            with urlopen(trial.POINTER,timeout=20) as response:
                market=json.load(response)
            validate_manifest(market)
            if market['repository']!=current['repository'] or trial.stamp(market['created_at'])<trial.stamp(current['created_at']):
                raise ValueError('Unexpected or older public fuel snapshot')
            if market['tag']==current['tag'] and market!=current:
                raise ValueError('Public market manifest changed under an existing tag')
            from prospective import FAMILIES, VERSION, issue as issue_versioned

            run_id=f'{VERSION}:{market["tag"]}'
            count=ledger.db.execute('SELECT COUNT(*) FROM forecasts WHERE run_id=?',(run_id,)).fetchone()[0]
            if not count:
                hydrate(market,trial.RUNTIME,database_only=True)
                issue=issue_versioned(spec,market,ledger)
                write_json(trial.STATE/'storage.json',market)
                write_json(trial.STATE/'latest-issue.json',issue)
            elif count != len(FAMILIES):
                raise ValueError('Partial versioned batch')
        try:
            report = trial.scorecard(ledger,spec)
        except ValueError as error:
            if args.verify_seed or str(error) != 'Conflicting editions of an official decision require independent review before scoring':
                raise
            report = trial.read(trial.STATE/'scorecard.json')
            report['historical_status'] = 'held_pending_review_of_conflicting_official_editions'
        if not args.verify_seed:
            from prospective import scorecard

            report['prospective'] = scorecard(ledger)
            report['integrity'] = ledger.integrity()
        write_json(trial.STATE/'scorecard.json',report)
    changed=args.previous is None or trial.digest(trial.LEDGER)!=args.previous_db
    if changed and not args.verify_seed:
        pack(args.output)
    print(json.dumps(dict(publish=changed and not args.verify_seed,experiment_id=spec['experiment_id'],
        forecasts=report['integrity']['forecasts'],
        certified_decisions=report.get('prospective',{}).get('certified_distinct',report['regimes']['overall']['certified_distinct']),
        review_status=report.get('prospective',{}).get('review_status',report['review_status']),
        ledger_sha256=trial.digest(trial.LEDGER)),indent=2))


def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument('--previous',type=Path)
    parser.add_argument('--previous-sha')
    parser.add_argument('--previous-db')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--review-case')
    parser.add_argument('--verify-seed',action='store_true')
    args=parser.parse_args()
    if args.previous and not all(re.fullmatch(r'[a-f0-9]{64}',x or '') for x in (args.previous_sha,args.previous_db)):
        parser.error('Both previous archive and database hashes are required')
    if not args.verify_seed and args.output is None:
        parser.error('An output archive path is required')
    run(args)


if __name__=='__main__':
    main()
