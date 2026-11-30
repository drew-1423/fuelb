"""Default regression tests to isolated storage and forbid accidental network I/O."""
import socket

import pytest


@pytest.fixture(autouse=True)
def offline_test_environment(monkeypatch):
    monkeypatch.setenv("LEBANON_FUEL_LOCAL_STORAGE", "1")
    monkeypatch.setenv("LEBANON_FUEL_WRITER", "local")

    def unexpected_network(*args, **kwargs):
        pytest.fail("Unexpected network in an offline FuelB regression test")

    monkeypatch.setattr(socket, "getaddrinfo", unexpected_network)
    monkeypatch.setattr(socket, "create_connection", unexpected_network)


@pytest.fixture(scope="session")
def dashboard_root(tmp_path_factory):
    from contextlib import closing
    from datetime import date, timedelta
    import os
    from pathlib import Path

    from lebanon_fuel.domain import Observation
    from lebanon_fuel.market.catalog import SERIES
    from lebanon_fuel.market.store import MarketStore
    from lebanon_fuel.validation import ledger as forecast_ledger

    repository = Path(__file__).resolve().parents[2]
    if os.environ.get("FUELB_TEST_PUBLISHED_SNAPSHOT") == "1":
        return repository
    root = tmp_path_factory.mktemp("dashboard-project")
    for relative in ("config", "reports", "src", "data/exports", "data/models"):
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(repository / relative, target_is_directory=True)
    clock = "2025-02-01T11:30:00+00:00"
    cutoff = date(2025, 1, 31)
    with closing(MarketStore(root)) as store:
        for source in ("ipt", "totalenergies"):
            url = f"https://example.org/{source}"
            cap = store.capture(source, url, source.encode(), "text/plain", retrieved_at=clock, http_status=200)
            store.ingest(cap, [
                Observation(source, "2025-01-27", 2242000, url, {}, "old"),
                Observation(source, "2025-01-31", 2158000, url, {}, "new"),
            ])
        store.reconcile()
        for sid, base, step in (("brent_spot", 75, .02), ("nyh_gasoline", 2.15, .001), ("cboe_ovx", 28, .01)):
            spec = SERIES[sid]
            cap = store.capture(spec.source, f"https://example.org/{sid}", sid.encode(), "text/plain",
                                retrieved_at=clock, http_status=200)
            store.ingest_market(cap, sid, [
                {"date": (cutoff - timedelta(days=259-i)).isoformat(),
                 "value": base + step*i, "row_key": i}
                for i in range(260)
            ])
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(forecast_ledger, "now", lambda: clock)
        with closing(forecast_ledger.ForecastLedger(root / "data/forecast_ledger.sqlite")) as ledger:
            ledger.issue_batch([dict(run_id="fixture", origin=clock, mode="prospective_research",
                model_version="fixture-hybrid", model_metadata={"family": "G_hybrid"}, snapshot_payload={},
                horizon="decision_1", target={"kind": "decision", "steps": 1, "tier": 2},
                base_price=2158000, prediction=-47294, interval=None, probabilities=None, reasons=[])])
    return root


@pytest.fixture(scope="session")
def frozen_design():
    from pathlib import Path
    from lebanon_fuel.automation.release import prepare_design

    repo = Path(__file__).resolve().parents[2]
    prepare_design(repo)
    return repo / "data/exports/forecasting/development_design.csv"
