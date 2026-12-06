"""Release identity checks use miniature, disposable project trees."""
from hashlib import sha256
import json
import re
from pathlib import Path
import subprocess
import sys

import pytest

from lebanon_fuel.automation import release


RUNTIME_INPUTS = (
    "streamlit_app.py",
    ".streamlit/config.toml",
    "scripts/FuelB95.js",
    "Tests/widget/FuelB95.test.cjs",
    "requirements-dashboard-lock.txt",
    "requirements-data-lock.txt",
    "requirements-forecasting-lock.txt",
    "requirements-market-lock.txt",
    "requirements-structural-lock.txt",
)
LEGACY_INPUTS = ("pyproject.toml", "requirements.txt", "src/example.py")
ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def checkout(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_SHA", raising=False)
    for name in (*LEGACY_INPUTS, *RUNTIME_INPUTS, "data/models/frozen.txt"):
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f"{name}\n")
    refs = tmp_path / "reports/releases/frozen_references.json"
    refs.parent.mkdir(parents=True)
    refs.write_text("{}")
    return tmp_path


def checksum(path):
    return sha256(path.read_bytes()).hexdigest()


def legacy_attestation(checkout):
    payload = release.create(checkout)
    payload.pop("source_inventory_version", None)
    payload["source_sha256"] = {name: checksum(checkout / name) for name in LEGACY_INPUTS}
    payload["source_identity"] = release.identity(payload["source_sha256"])
    (checkout / "reports/releases/current.json").write_text(json.dumps(payload))
    return payload


@pytest.mark.parametrize("name", RUNTIME_INPUTS)
def test_release_attests_runtime_entrypoints_config_widget_and_locks(checkout, name):
    payload = release.create(checkout)
    assert payload["source_sha256"].get(name) == checksum(checkout / name)
    (checkout / name).write_text("another revision\n")
    with pytest.raises(AssertionError, match="source checksum"):
        release.verify(checkout)


def test_release_creation_requires_runtime_inputs_and_keeps_last_manifest(checkout):
    release.create(checkout)
    manifest = checkout / "reports/releases/current.json"
    original = manifest.read_bytes()
    (checkout / "streamlit_app.py").unlink()
    with pytest.raises(AssertionError, match="streamlit_app.py"):
        release.create(checkout)
    assert manifest.read_bytes() == original


def test_release_enforces_digest_checks_under_optimized_python(checkout, monkeypatch):
    release.create(checkout)
    (checkout / "src/example.py").write_text("a different source version\n")
    monkeypatch.setenv("PYTHONPATH", str(ROOT / "src"))
    result = subprocess.run(
        [sys.executable, "-O", "-m", "lebanon_fuel.automation.release", "verify", "--root", str(checkout)],
        capture_output=True, text=True, timeout=15,
    )
    assert result.returncode != 0
    assert "Current release source checksum mismatch" in result.stderr


def test_legacy_manifest_remains_verifiable_and_sync_upgrades_once(checkout):
    historical = legacy_attestation(checkout)
    assert release.verify(checkout)["source_identity"] == historical["source_identity"]

    source = "a" * 40
    release.prepare_sync(checkout, source)
    manifest = checkout / "reports/releases/current.json"
    current = json.loads(manifest.read_bytes())
    assert current["source_inventory_version"] == 2
    assert current["commit_sha"] == source
    assert current["base_commit"] == source
    assert current["model_identity"] == historical["model_identity"]

    # A deployment that already stamped this source can reuse the exact manifest.
    stamped = manifest.read_bytes()
    legacy_attestation(checkout)
    release.prepare_sync(checkout, source, previous=stamped)
    assert manifest.read_bytes() == stamped

    # A data-only publication can use the earlier code stamp unchanged.
    release.prepare_sync(checkout, "b" * 40)
    assert manifest.read_bytes() == stamped



def test_sync_restamps_source_only_change_and_keeps_model_identity(checkout):
    prior = release.create(checkout, commit_sha="a" * 40)
    (checkout / "streamlit_app.py").write_text("updated entrypoint\n")
    result = release.prepare_sync(checkout, "b" * 40)
    assert result["source_identity"] != prior["source_identity"]
    assert result["model_identity"] == prior["model_identity"]
    assert result["commit_sha"] == "b" * 40
    assert result["production_approved"] is False

def test_sync_does_not_restamp_unverified_frozen_inputs(checkout):
    legacy_attestation(checkout)
    (checkout / "data/models/frozen.txt").write_text("different frozen input\n")
    with pytest.raises(AssertionError, match="model checksum"):
        release.prepare_sync(checkout, "c" * 40)


def test_release_rejects_unknown_inventory_versions(checkout):
    payload = release.create(checkout)
    payload["source_inventory_version"] = 99
    (checkout / "reports/releases/current.json").write_text(json.dumps(payload))
    with pytest.raises(AssertionError, match="inventory version"):
        release.verify(checkout)



@pytest.mark.parametrize("name", ["refresh", "verify", "sync-streamlit", "dashboard-browser"])
def test_release_workflow_uses_immutable_actions_and_a_job_timeout(name):
    workflow = (ROOT / ".github/workflows" / f"{name}.yml").read_text()
    refs = re.findall(r"uses:\s+[^@\s]+@([^\s#]+)", workflow)
    assert refs and all(re.fullmatch(r"[0-9a-f]{40}", ref) for ref in refs)
    assert re.search(r"^    timeout-minutes: [1-9]\d*$", workflow, re.M)
    if name == "dashboard-browser":
        assert re.search(r"^ +printf .* [0-9a-f]{64} /tmp/fuelb-review/axe\.min\.js \| sha256sum --check$",
                         workflow, re.M)
