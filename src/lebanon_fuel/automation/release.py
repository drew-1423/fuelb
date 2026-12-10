"""Current release identity is separate from immutable historical run provenance."""
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path
import json
import os

from .state import atomic_write


SOURCE_INVENTORY_VERSION = 2
RUNTIME_INPUTS = (
    'streamlit_app.py',
    '.streamlit/config.toml',
    'scripts/FuelB95.js',
    'Tests/widget/FuelB95.test.cjs',
    'requirements-dashboard-lock.txt',
    'requirements-data-lock.txt',
    'requirements-forecasting-lock.txt',
    'requirements-market-lock.txt',
    'requirements-structural-lock.txt',
)


class VerificationError(AssertionError):
    """A release integrity check failed, including under optimized Python."""


def _require(condition, message):
    if not condition:
        raise VerificationError(message)


def digest(path):
    return sha256(Path(path).read_bytes()).hexdigest()


def identity(value):
    return sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()


def files(root, *, inventory_version=SOURCE_INVENTORY_VERSION):
    paths = set()
    for folder in ('src','scripts','Tests','config','.github/workflows'):
        paths.update(p for p in (root/folder).rglob('*') if p.is_file() and p.suffix in {'.py','.sql','.css','.json','.toml','.yml','.yaml'})
    paths.update((root/'src/lebanon_fuel/dashboard').glob('*.webp'))
    required = ('requirements.txt', 'pyproject.toml')
    if inventory_version == SOURCE_INVENTORY_VERSION:
        required += RUNTIME_INPUTS
    for name in required:
        path = root / name
        _require(path.is_file(), f'Required release source input missing: {name}')
        paths.add(path)
    return {str(p.relative_to(root)):digest(p) for p in sorted(paths)}


def models(root):
    return {str(p.relative_to(root)):digest(p) for p in sorted((root/'data/models').rglob('*')) if p.is_file()}


def prepare_design(root):
    import gzip
    root=Path(root);refs=json.loads((root/'reports/releases/frozen_references.json').read_text())
    spec=refs['frozen_design'];dest=root/spec['path']
    if dest.exists():
        _require(digest(dest) == spec['sha256'], 'Existing frozen design differs; never overwrite it')
    else:
        archive=root/spec['archive']
        _require(digest(archive) == spec['archive_sha256'], 'Frozen design archive checksum mismatch')
        payload=gzip.decompress(archive.read_bytes())
        _require(sha256(payload).hexdigest() == spec['sha256'], 'Frozen design input checksum mismatch')
        dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(payload)
    return dict(status='restored_or_verified',sha256=spec['sha256'])


def create(root, base_commit=None, *, commit_sha=None):
    root=Path(root);source=files(root);artifacts=models(root)
    commit_sha = commit_sha if commit_sha is not None else os.environ.get('GITHUB_SHA')
    payload=dict(created_at=datetime.now(timezone.utc).isoformat(),hash_algorithm='sha256',
        source_inventory_version=SOURCE_INVENTORY_VERSION, commit_sha=commit_sha, base_commit=base_commit,
        binding='exact CI commit' if commit_sha else 'local candidate base plus exact source/model digests; not a deployed commit attestation',
        source_sha256=source,source_identity=identity(source),model_sha256=artifacts,model_identity=identity(artifacts),
        frozen_references_sha256=digest(root/'reports/releases/frozen_references.json'),
        historical_training_source_fully_recovered=not json.loads((root/'reports/releases/frozen_references.json').read_text()).get('unrecoverable_source_versions',[]),
        production_approved=False,note='Integrity attestation, not model-performance approval or a digital signature.')
    dest = root / 'reports/releases/current.json'
    atomic_write(dest, json.dumps(payload, indent=2) + '\n')
    return payload


def _inventory_version(payload):
    _require(isinstance(payload, dict), 'Release manifest must be a JSON object')
    version = payload.get('source_inventory_version', 1)
    _require(type(version) is int and version in (1, SOURCE_INVENTORY_VERSION),
             'Unsupported release source inventory version')
    return version


def _verify_preserved_inputs(root, payload):
    _require(payload['source_identity'] == identity(payload['source_sha256']), 'Release source identity mismatch')
    _require(payload['model_sha256'] == models(root), 'Current release model checksum mismatch')
    _require(payload['model_identity'] == identity(payload['model_sha256']), 'Release model identity mismatch')
    _require(payload['frozen_references_sha256'] == digest(root / 'reports/releases/frozen_references.json'),
             'Frozen provenance reference mismatch')


def _verify_manifest(root, payload, *, historical=False):
    version = _inventory_version(payload)
    _require(historical or version == SOURCE_INVENTORY_VERSION,
             f'Active release requires source inventory version {SOURCE_INVENTORY_VERSION}')
    _require(payload['source_sha256'] == files(root, inventory_version=version),
             'Current release source checksum mismatch')
    _verify_preserved_inputs(root, payload)
    if payload.get('commit_sha') and os.environ.get('GITHUB_SHA'):
        _require(payload['commit_sha'] == os.environ['GITHUB_SHA'], 'CI commit differs from release attestation')
    return dict(status='passed', source_identity=payload['source_identity'], model_identity=payload['model_identity'],
                commit_sha=payload.get('commit_sha'), production_approved=False)


def verify(root):
    """Verify the active manifest using the current source inventory."""
    root = Path(root)
    return _verify_manifest(root, json.loads((root / 'reports/releases/current.json').read_bytes()))


def verify_historical(root, manifest_path):
    """Verify an explicitly selected attestation against its original checkout."""
    root = Path(root)
    payload = json.loads((root / manifest_path).read_bytes())
    return _verify_manifest(root, payload, historical=True)


def prepare_sync(root, source_commit, *, previous=None):
    """Stamp a changed source tree or migrate the active inventory before deployment sync."""
    root = Path(root)
    manifest = root / 'reports/releases/current.json'
    published = json.loads(manifest.read_bytes())
    current = files(root)
    if _inventory_version(published) == SOURCE_INVENTORY_VERSION and published['source_sha256'] == current:
        return _verify_manifest(root, published)

    # A prior publication may bind older source bytes, but its frozen inputs must still match.
    _verify_preserved_inputs(root, published)
    deployed = json.loads(previous) if previous else {}
    if (previous and _inventory_version(deployed) == SOURCE_INVENTORY_VERSION
            and deployed.get('commit_sha') == source_commit and deployed.get('source_sha256') == current):
        result = _verify_manifest(root, deployed)
        atomic_write(manifest, previous.decode('utf-8'))
        return result
    payload = create(root, base_commit=source_commit, commit_sha=source_commit)
    return _verify_manifest(root, payload)


def verify_frozen(root, manifest_path):
    """Every pre-existing source hash is checked against original hash-matched bytes."""
    root=Path(root);verify(root)
    reference=json.loads((root/'reports/releases/frozen_references.json').read_text())
    _require(digest(root/manifest_path) == reference['frozen_manifests'][manifest_path], manifest_path)
    manifest=json.loads((root/manifest_path).read_text())
    expected=[]
    for field in ('code_hashes','source_sha256'):
        expected.extend(manifest.get(field,{}).items())
    expected.extend(manifest.get('release',{}).get('source_sha256',{}).items())
    for path,checksum in expected:
        archived=reference['source_archives'].get(checksum)
        _require(archived and digest(root/archived) == checksum, f'Missing or modified frozen source: {path}')
    return manifest


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('command', choices=['create', 'verify', 'verify-historical', 'prepare-design'])
    parser.add_argument('--root', type=Path, default=Path.cwd())
    parser.add_argument('--base-commit')
    parser.add_argument('--manifest', type=Path, help='Selected historical manifest, relative to --root or absolute')
    args=parser.parse_args()
    if args.command == 'verify-historical':
        if args.manifest is None:
            parser.error('--manifest is required to verify a historical release')
        result = verify_historical(args.root, args.manifest)
    else:
        if args.manifest is not None:
            parser.error('--manifest is only supported by verify-historical')
        if args.command == 'create':
            result = create(args.root, args.base_commit)
        elif args.command == 'prepare-design':
            result = prepare_design(args.root)
        else:
            result = verify(args.root)
    print(json.dumps({k:v for k,v in result.items() if k not in {'source_sha256','model_sha256'}},indent=2))
