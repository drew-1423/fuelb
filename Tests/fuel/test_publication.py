from contextlib import closing
from datetime import datetime, timezone
import json
import shutil
import sqlite3
import subprocess
from pathlib import Path

import pytest

from lebanon_fuel.automation import publication as publish


def test_oversized_refresh_roundtrip_and_git_guard(tmp_path, monkeypatch):
    monkeypatch.delenv("LEBANON_FUEL_LOCAL_STORAGE", raising=False)
    root = tmp_path / "source"
    for name in publish.DATABASES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE history (id INTEGER PRIMARY KEY, record BLOB)")
            db.execute("INSERT INTO history VALUES (1, zeroblob(?))",
                       (105 * 1024**2 if name == publish.DATABASES[0] else 4,))
            db.commit()
    capture = root / "data/raw/ipt/source.html"
    capture.parent.mkdir(parents=True)
    capture.write_bytes(b"unchanged source receipt")
    widget = root / publish.WIDGET
    widget.parent.mkdir(parents=True)
    widget.write_text("[2291000,2260066,1795271400]")
    subprocess.run(["git", "init", "-q", root], check=True)
    subprocess.run(["git", "add", publish.DATABASES[0]], cwd=root, check=True)
    with pytest.raises(ValueError, match="Operational data must not be staged"):
        publish.check_staged_sizes(root)

    monkeypatch.setattr(publish, "PART_BYTES", 64 * 1024)
    output = tmp_path / "assets"
    manifest = publish.assemble(root, output, "drew-1423/fuelb", "fuel-storage-1-1")
    assert manifest["databases"]["lebanon_fuel.sqlite"]["bytes"] > 100 * 1024**2
    assert len(manifest["assets"]["databases"]) > 1

    requests = []

    def fetch(url, destination):
        requests.append(url)
        shutil.copyfile(output / url.rsplit("/", 1)[-1], destination)

    monkeypatch.setattr(publish, "download", fetch)
    pointer = root / publish.POINTER
    pointer.write_text(json.dumps(manifest))
    cached = publish.reader_root(root)
    assert not (cached / capture.relative_to(root)).exists()
    assert all("/databases-" in req for req in requests)
    assert publish.reader_root(root) == cached
    restore = tmp_path / "restored"
    publish.hydrate(manifest, restore)
    assert (restore / capture.relative_to(root)).read_bytes() == capture.read_bytes()
    for name in publish.DATABASES:
        assert publish.digest(restore / name) == manifest["databases"][name.name]["sha256"]
    with closing(sqlite3.connect(restore / publish.DATABASES[0])) as db:
        assert db.execute("SELECT id, length(record) FROM history").fetchone() == (1, 105 * 1024**2)
    previous = publish.digest(restore / publish.DATABASES[0])
    bad_part = output / manifest["assets"]["captures"][0]["name"]
    bad_part.write_bytes(b"interrupted")
    with pytest.raises(ValueError, match="Storage checksum mismatch"):
        publish.hydrate(manifest, restore)
    assert publish.digest(restore / publish.DATABASES[0]) == previous


def test_publication_requires_widget_from_same_successful_run(tmp_path):
    operations = tmp_path / "reports/operations"
    operations.mkdir(parents=True)
    config = tmp_path / "config"
    config.mkdir()
    (config / "project.toml").write_text("[forecasting]\nenabled = true\n")
    check = {"forecasting_enabled": True, "anchor": {"price_lbp_20l": 2291000}, "origin": "2026-11-23T12:00:00Z"}
    (operations / "current_forecast_check.json").write_text(json.dumps(check))
    (operations / "latest_run.json").write_text(json.dumps({"steps": [
        {"name": "refresh_forecast_decision", "status": "success", "result": check},
    ]}))
    (tmp_path / publish.WIDGET).write_text(json.dumps(publish.widget_snapshot(check)))
    publish.check_refresh_output(tmp_path)
    (tmp_path / publish.WIDGET).write_text("[1,null,0]")
    with pytest.raises(ValueError, match="do not match"):
        publish.check_refresh_output(tmp_path)


def test_disabled_publication_requires_a_complete_point_free_batch(tmp_path):
    operations = tmp_path / "reports/operations"
    operations.mkdir(parents=True)
    config = tmp_path / "config"
    config.mkdir()
    (config / "project.toml").write_text("[forecasting]\nenabled = false\n")
    check = dict(forecasting_enabled=False, status="abstain", origin="2026-11-23T12:00:00Z",
                 anchor={"price_lbp_20l": 2291000},
                 forecasts=[dict(horizon=h, status="abstain", predicted_price=None) for h in publish.HORIZONS])

    def write():
        (operations / "current_forecast_check.json").write_text(json.dumps(check))
        (operations / "latest_run.json").write_text(json.dumps({"steps": [
            {"name": "refresh_forecast_decision", "status": "success", "result": check},
        ]}))
        (tmp_path / publish.WIDGET).write_text(json.dumps(publish.widget_snapshot(check)))

    write()
    publish.check_refresh_output(tmp_path)
    check["forecasts"][0]["predicted_change"] = 0.0
    write()
    with pytest.raises(ValueError, match="abstain across all horizons"):
        publish.check_refresh_output(tmp_path)
    check["forecasting_enabled"] = True
    write()
    with pytest.raises(ValueError, match="forecasting switch"):
        publish.check_refresh_output(tmp_path)


def test_publication_gate_requires_successful_collection_and_audit():
    assert publish.publication_allowed("success", "success")
    assert not publish.publication_allowed("failure", "success")
    assert not publish.publication_allowed("success", "failure")
    assert not publish.publication_allowed("skipped", "success")


def test_workflow_gates_release_and_pointer_on_both_checks():
    workflow = (Path(__file__).resolve().parents[2] / ".github/workflows/refresh.yml").read_text()
    assert "publication gate" in workflow.lower()
    assert "gh release create" in workflow
    assert "gh release upload" in workflow
    assert workflow.count("if: steps.publication_gate.outcome == 'success'") == 4
    assert "FUEL_STORAGE_" not in workflow
    assert "Check cumulative release storage" in workflow


def test_staged_guard_rejects_raw_captures_and_sqlite_databases(tmp_path):
    root = tmp_path
    subprocess.run(["git", "init", "-q", root], check=True)
    raw = root / "data/raw/ipt/source.html"
    raw.parent.mkdir(parents=True)
    raw.write_text("evidence")
    subprocess.run(["git", "add", "data/raw/ipt/source.html"], cwd=root, check=True)
    with pytest.raises(ValueError, match="Operational data must not be staged"):
        publish.check_staged_sizes(root)
    subprocess.run(["git", "reset", "-q"], cwd=root, check=True)
    database = root / "data/forecast_ledger.sqlite"
    database.write_bytes(b"sqlite data")
    subprocess.run(["git", "add", "data/forecast_ledger.sqlite"], cwd=root, check=True)
    with pytest.raises(ValueError, match="Operational data must not be staged"):
        publish.check_staged_sizes(root)


def test_retried_forecast_batch_is_idempotent_and_keeps_hash_chain(tmp_path):
    from datetime import datetime, timezone
    from lebanon_fuel.validation.ledger import ForecastLedger

    ledger = ForecastLedger(tmp_path / "forecast-ledger.sqlite")
    origin = datetime.now(timezone.utc).isoformat()
    item = dict(run_id="refresh-retry", origin=origin, mode="prospective_research",
                model_version="research-v1", model_metadata={"research_only": True},
                snapshot_payload={"anchor": 1_000_000}, horizon="decision_1",
                target={"kind": "decision", "steps": 1}, base_price=1_000_000,
                prediction=10_000, interval=None, probabilities=None, reasons=[])
    first = ledger.issue_batch([item])
    second = ledger.issue_batch([item])
    assert second == first
    assert ledger.db.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0] == 1
    assert ledger.integrity()["hash_chain_valid"]
    with pytest.raises(ValueError, match="conflicts with immutable issuance"):
        ledger.issue_batch([dict(item, prediction=20_000)])
    assert ledger.db.execute("SELECT COUNT(*) FROM forecasts").fetchone()[0] == 1
    ledger.close()


def test_dashboard_cache_keeps_matching_reports_and_previous_verified_release(tmp_path, monkeypatch):
    from lebanon_fuel.automation import dashboard_snapshot as dashboard

    root = tmp_path / "repo"
    snapshots = []
    for id_ in (1, 2):
        for name in publish.DATABASES:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            with closing(sqlite3.connect(path)) as db:
                db.execute("CREATE TABLE IF NOT EXISTS history (price INTEGER)")
                db.execute("INSERT INTO history VALUES (?)", (id_,))
                db.commit()
        for name in dashboard.REPORTS:
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            origin = datetime(2026, 11, 24, 0, 0, id_, tzinfo=timezone.utc)
            check = dict(origin=origin.isoformat(), anchor={"price_lbp_20l": id_})
            value = {publish.WIDGET: [id_, None, round(origin.timestamp())],
                     dashboard.FORECAST_CHECK: check,
                     dashboard.LATEST_RUN: {"steps": [
                         dict(name="refresh_forecast_decision", status="success", result=check)]}}.get(name, {"release": id_})
            path.write_text(json.dumps(value))
        capture = root / "data/raw/ipt/source.html"
        capture.parent.mkdir(parents=True, exist_ok=True)
        capture.write_bytes(b"source receipt")
        assets = tmp_path / str(id_)
        manifest = publish.assemble(root, assets, dashboard.REPOSITORY, f"fuel-storage-{id_}-1")
        (root / publish.POINTER).write_text(json.dumps(manifest))
        snapshots.append(dashboard.repository_publication(root))
        monkeypatch.setattr(publish, "download", lambda url, dest: shutil.copyfile(assets / url.rsplit("/", 1)[-1], dest))
        if id_ == 1:
            first = dashboard.restore(root, snapshots[0])
            assert dashboard.verified_widget(first / publish.WIDGET, snapshots[0]) == (1, None, 1795478401)
        else:
            (root / publish.WIDGET).write_text("[999,null,0]")
            with pytest.raises(ValueError, match="summary checksum"):
                dashboard.restore(root, snapshots[1])
            assert not dashboard.ready(dashboard.cache_dir(root) / snapshots[1]["identity"])
            previous, record = dashboard.previous_snapshot(root, before=snapshots[1]["created_at"])
            assert previous == first and record["identity"] == snapshots[0]["identity"]
            with closing(sqlite3.connect(first / publish.DATABASES[0])) as db:
                assert db.execute("SELECT price FROM history").fetchall() == [(1,)]
