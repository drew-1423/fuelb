"""Verification-only cloud audit against two immutable publications."""
from contextlib import closing
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import tomllib

MAIN = "bb29746b02291a8cf2cc345eb9758dc0bcc4b488"
PREVIOUS = json.loads("{\"version\":1,\"repository\":\"drew-1423/fuelb\",\"tag\":\"fuel-storage-46295824731-1\",\"created_at\":\"2026-11-29T18:36:28.352645+00:00\",\"assets\":{\"databases\":[{\"name\":\"databases-0000.part\",\"bytes\":54313024,\"sha256\":\"6fcec97256618e0cedd76cd4b8bfe199f70438b49f0bda76d7535d422123e09c\"}],\"captures\":[{\"name\":\"captures-0000.part\",\"bytes\":43810574,\"sha256\":\"ad955023c7968a3b87935a8834196bca35964a1e4ea822cc0000b485e2212683\"}]},\"databases\":{\"lebanon_fuel.sqlite\":{\"bytes\":142995456,\"reclaimable_bytes\":0,\"sha256\":\"602ac35c8c069941e483e5d518bc29a95de32332b59c48059c3cf520f64826c5\"},\"forecast_ledger.sqlite\":{\"bytes\":94928896,\"reclaimable_bytes\":0,\"sha256\":\"14bab1c2a0d1a6aeed3ac632bf0684afd15fead8839ed9b338e16d1cfafdb7c3\"},\"operations.sqlite\":{\"bytes\":13070336,\"reclaimable_bytes\":0,\"sha256\":\"1fd504710daa77f217012b9558e61bde743d4bc533e9d9dc6637875b48554bca\"}},\"capture_count\":428,\"widget_sha256\":\"fd0d8b482a6e934d9170a27da9f05ebd352023e63036daaa7b8d150c68539c3d\"}")
POINTER = Path("reports/operations/published_storage.json")
CHECK = Path("reports/operations/current_forecast_check.json")
WIDGET = Path("reports/operations/widget_snapshot.json")
ORIGIN_SHA = "e95cf841407785128a0131464aae380cb56dbb364db9991c12d6c783ff982328"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def replay(root, data, check):
    from lebanon_fuel.domain import current_price_history
    from lebanon_fuel.forecasting import live
    settings = tomllib.loads((root / "config/project.toml").read_text())
    settings["storage"]["database"] = str(data / "lebanon_fuel.sqlite")
    settings["validation"]["forecast_ledger"] = str(data / "forecast_ledger.sqlite")
    decision = json.loads((root / settings["validation"]["decision_file"]).read_text())
    assert settings["validation"]["production_approved"] is decision["production_approved"] is False
    policy = json.loads((root / "config/live_forecasting.json").read_text())
    at = datetime.fromisoformat(check["origin"])
    records, histories = live.current_context(root, settings, at)
    issue = live.generate(root, settings, policy, decision, current_price_history(records), histories, at)
    keys = ("horizon", "tier", "predicted_price", "predicted_change", "endpoint", "artifact_sha256", "interval", "probabilities")
    entries = [{k: row.get(k) for k in keys} for row in issue["forecasts"]]
    assert len(entries) == 8 and all(row["interval"] is None and row["probabilities"] is None for row in entries)
    print(json.dumps(entries))


def verify(base):
    from lebanon_fuel.automation.publication import hydrate
    from lebanon_fuel.automation.runner import widget_snapshot
    from lebanon_fuel.validation.ledger import ForecastLedger
    root = Path.cwd()
    assert subprocess.check_output(["git", "-C", str(base), "rev-parse", "HEAD"], text=True).strip() == MAIN
    for path in (POINTER, CHECK, WIDGET):
        assert (base / path).read_bytes() == (root / path).read_bytes(), path
    assert sha(root / WIDGET) == ORIGIN_SHA
    model_paths = sorted(p.relative_to(root) for p in (root / "data/models").rglob("*") if p.is_file())
    assert model_paths == sorted(p.relative_to(base) for p in (base / "data/models").rglob("*") if p.is_file())
    assert all(sha(root / p) == sha(base / p) for p in model_paths)
    manifest = json.loads((root / POINTER).read_text())
    check = json.loads((root / CHECK).read_text())
    with TemporaryDirectory() as temp:
        current, older = (Path(temp) / name for name in ("current", "older"))
        hydrate(manifest, current, database_only=True)
        hydrate(PREVIOUS, older, database_only=True)
        points = []
        for source in (base, root):
            call = subprocess.run([sys.executable, __file__, "replay", str(source), str(current / "data"), str(root / CHECK)],
                env={**os.environ, "PYTHONPATH": str(source / "src")}, check=True, capture_output=True, text=True)
            points.append(json.loads(call.stdout))
        print("MAIN_REPLAY", json.dumps(points[0]), flush=True)
        print("CANDIDATE_REPLAY", json.dumps(points[1]), flush=True)
        assert points[0] == points[1], "Same-input model comparison differs"
        assert [x["predicted_price"] for x in points[1]] == [x["predicted_price"] for x in check["forecasts"]]
        projected = widget_snapshot(dict(check, forecasting_enabled=True))
        assert projected == json.loads((root / WIDGET).read_text())
        ledger = current / "data/forecast_ledger.sqlite"
        previous = older / "data/forecast_ledger.sqlite"
        with closing(ForecastLedger(ledger, readonly=True)) as source:
            assert source.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            assert not source.db.execute("PRAGMA foreign_key_check").fetchall()
            result = source.integrity()
            assert result["hash_chain_valid"]
            source.db.execute("ATTACH DATABASE ? AS earlier", (previous.as_uri() + "?mode=ro",))
            for table in ("forecasts", "snapshots", "models", "outcomes", "evaluations", "match_attempts"):
                unchanged = source.db.execute(f"SELECT * FROM earlier.{table} EXCEPT SELECT * FROM main.{table} LIMIT 1").fetchone()
                assert unchanged is None, f"Earlier {table} row differs"
                a, b = (source.db.execute(f"SELECT count(*) FROM {schema}.{table}").fetchone()[0] for schema in ("earlier", "main"))
                print("APPEND_ONLY", table, a, b)
        assert sha(ledger) == manifest["databases"][ledger.name]["sha256"]
        assert sha(previous) == PREVIOUS["databases"][previous.name]["sha256"]
        print("AUDIT_PASS", json.dumps(dict(result, widget=projected, model_files=len(model_paths), forecasts=len(points[1]))))


if __name__ == "__main__":
    if sys.argv[1] == "replay":
        replay(Path(sys.argv[2]), Path(sys.argv[3]), json.loads(Path(sys.argv[4]).read_text()))
    else:
        sys.path.insert(0, str(Path.cwd() / "src"))
        verify(Path(sys.argv[2]).resolve())
