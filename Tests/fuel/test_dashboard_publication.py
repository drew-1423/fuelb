"""Offline publication transport, cache contention and dashboard fallback tests."""
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import closing
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil
import sqlite3
from threading import Lock

import pytest

from lebanon_fuel.automation import dashboard_snapshot as cloud, publication
from lebanon_fuel.dashboard import data, served


@pytest.fixture
def releases(tmp_path, monkeypatch):
    source, requests = {}, []
    root = tmp_path / 'client'
    now = datetime.now(timezone.utc) - timedelta(days=2)
    for i in (1, 2):
        revision = str(i) * 40
        origin = now + timedelta(hours=i)
        workspace, assets = tmp_path / revision, tmp_path / f'assets-{i}'
        for path in publication.DATABASES:
            db_path = workspace / path
            db_path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(db_path)) as db:
                db.execute('CREATE TABLE generation (id INTEGER)')
                db.execute('INSERT INTO generation VALUES (?)', (i,))
                db.commit()
        check = dict(origin=origin.isoformat(), anchor=dict(price_lbp_20l=i * 1000,
                     source_date=origin.date().isoformat(), verification_status=data.PROVISIONAL_PRICE))
        for path in cloud.REPORTS:
            local = workspace / path
            local.parent.mkdir(parents=True, exist_ok=True)
            fields = {cloud.FORECAST_CHECK: check, cloud.LATEST_RUN: {'steps': [
                dict(name='refresh_forecast_decision', status='success', result=check)]},
                publication.WIDGET: [i * 1000, None, round(origin.timestamp())]}
            local.write_text(json.dumps(fields.get(path, {'generation': i}))
                             if path.suffix == '.json' else f'generation\n{i}\n')
        manifest = publication.assemble(workspace, assets, cloud.REPOSITORY, f'fuel-storage-{i}-1')
        manifest.update(created_at=origin.isoformat())
        pointer = workspace / publication.POINTER
        pointer.write_text(json.dumps(manifest))
        source[revision] = workspace, assets, cloud.publication_record(pointer.read_bytes(), revision)
    def get(url, *args):
        revision, name = url.split(f'/{cloud.REPOSITORY}/')[1].split('/', 1)
        if name == cloud.OPTIONAL_REPORTS[0].as_posix():
            from urllib.error import HTTPError
            raise HTTPError(url, 404, 'Fixture omits optional options', None, None)
        requests.append((revision, name))
        return (source[revision][0] / name).read_bytes()
    def download(url, path):
        tag, part = url.rsplit('/', 2)[1:]
        i = int(tag.split('-')[2])
        requests.append((str(i) * 40, part))
        shutil.copyfile(source[str(i) * 40][1] / part, path)
    monkeypatch.setattr(cloud, '_get', get)
    monkeypatch.setattr(publication, 'download', download)
    return root, source['1'*40][2], source['2'*40][2], requests


def test_cold_warm_concurrent_and_partial_cache_repair(releases):
    root, _, record, requests = releases
    target = cloud.cache_dir(root) / record['identity']
    target.mkdir(parents=True)
    (target / 'incomplete.part').write_bytes(b'partial write')
    with ThreadPoolExecutor(4) as pool:
        assert list(pool.map(lambda _: cloud.restore(root, record), range(4))) == [target] * 4
    assert sum(name.startswith('databases-') for _, name in requests) == 1
    assert cloud.ready(target)
    requests.clear()
    assert cloud.restore(root, record) == target and not requests
    for name in cloud.REPORTS:
        assert (target / name).is_file()
    with closing(sqlite3.connect(target / publication.DATABASES[0])) as db:
        assert db.execute('SELECT id FROM generation').fetchone() == (2,)
    (target / cloud.FORECAST_CHECK).write_text('[]')
    assert not cloud.ready(target)
    assert cloud.restore(root, record) == target and cloud.ready(target)


def test_corrupt_or_interrupted_refresh_leaves_last_verified_generation(releases, monkeypatch):
    root, old, new, _ = releases
    valid = cloud.restore(root, old)
    original = publication.download

    def broken(url, path):
        if new['tag'] in url:
            path.write_bytes(b'incomplete')
            return
        original(url, path)
    monkeypatch.setattr(publication, 'download', broken)
    with pytest.raises(ValueError, match='Storage checksum mismatch'):
        cloud.restore(root, new)
    assert cloud.previous_snapshot(root, before=new['created_at'])[0] == valid
    assert cloud.verified_anchor(valid, old)[0] == 1000
    monkeypatch.setattr(publication, 'download', original)
    assert cloud.restore(root, new) != valid
    assert cloud.ready(valid)


def test_same_pointer_rechecks_bundled_reports_at_the_canonical_commit(releases, monkeypatch):
    from streamlit.testing.v1 import AppTest
    root, old, _, _ = releases
    shutil.copytree(root.parent / old['revision'], root)
    report = Path('reports/gap_candidates.csv')
    (root / report).write_text('generation\nbundled-only\n')
    bundled = cloud.repository_publication(root)
    path = cloud.restore(root, bundled)
    assert cloud.ready(path)
    assert not cloud.ready(path, old['identity'], revision=old['revision'])

    lookup = Future()
    lookup.set_result(old)
    restoring = Future()
    monkeypatch.delenv('LEBANON_FUEL_LOCAL_STORAGE', raising=False)
    monkeypatch.setattr(data, 'refresh_writer', lambda *args: 'github_actions')
    monkeypatch.setattr(served, 'background_job', lambda key, *args, **kwargs:
                        lookup if key == 'canonical' else restoring)
    script = ('from pathlib import Path\nfrom lebanon_fuel.dashboard import served\n'
              f'served.select_snapshot(Path({str(root)!r}))')
    app = AppTest.from_string(script).run()
    assert not app.exception
    assert any('data-publication-state="unverified"' in elem.value for elem in app.get('html'))

    assert cloud.restore(root, old) == path
    assert cloud.ready(path, old['identity'], revision=old['revision'])
    assert (path / report).read_text() == 'generation\n1\n'


def test_offline_warm_dashboard_stays_available_with_age_and_exact_reports(releases, monkeypatch):
    from streamlit.testing.v1 import AppTest
    root, old, _, _ = releases
    snapshot = cloud.restore(root, old)
    monkeypatch.delenv('LEBANON_FUEL_LOCAL_STORAGE', raising=False)
    monkeypatch.setattr(data, 'refresh_writer', lambda *args: 'github_actions')
    no_network = Future()
    no_network.set_exception(OSError('TLS unavailable'))
    monkeypatch.setattr(served, 'background_job', lambda *args, **kwargs: no_network)
    source = (
        'from pathlib import Path\nfrom lebanon_fuel.dashboard import served\nimport streamlit as st\n'
        f'root = Path({str(root)!r})\n'
        'storage = served.select_snapshot(root)\n'
        'st.write(str(storage))\n'
        'st.write(served.report_path(root, "reports/gap_candidates.csv").read_text())'
    )
    app = AppTest.from_string(source).run()
    assert not app.exception
    assert any('could not check' in e.value.lower() for e in app.caption)
    assert any('hours old' in e.value for e in app.warning)
    assert any(str(snapshot) in e.value for e in app.markdown)
    assert any('generation\n1' in e.value for e in app.markdown)


def test_cold_offline_dashboard_discloses_missing_snapshot(tmp_path, monkeypatch):
    from streamlit.testing.v1 import AppTest
    monkeypatch.delenv('LEBANON_FUEL_LOCAL_STORAGE', raising=False)
    monkeypatch.setattr(data, 'refresh_writer', lambda *args: 'github_actions')
    unavailable = Future()
    unavailable.set_exception(OSError('GitHub unavailable'))
    monkeypatch.setattr(served, 'background_job', lambda *args, **kwargs: unavailable)
    app = AppTest.from_string('from pathlib import Path\nfrom lebanon_fuel.dashboard import served\n'
                             f'served.select_snapshot(Path({str(tmp_path)!r}))').run()
    assert not app.exception and not app.metric
    assert any('full snapshot is unavailable' in e.value for e in app.error)


def test_failed_work_can_retry_without_waiting_for_publication_ttl(monkeypatch):
    class Immediate:
        def submit(self, func, *args):
            future = Future()
            try:
                future.set_result(func(*args))
            except OSError as exc:
                future.set_exception(exc)
            return future

    workers = Immediate(), Lock(), {}
    now = [100.]
    monkeypatch.setattr(served, 'workers', lambda: workers)
    monkeypatch.setattr(served.time, 'monotonic', lambda: now[0])
    def broken():
        raise OSError('offline')
    first = served.background_job('canonical', broken, success_ttl=120)
    now[0] += 4
    assert served.background_job('canonical', lambda: 3) is first
    now[0] += 2
    assert served.background_job('canonical', lambda: 3).result() == 3
