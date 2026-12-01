import json

import pytest

from lebanon_fuel.automation import release
from scripts.streamlit_release_evidence import AUDIT, MANIFEST, install


REVISION = "a" * 40


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    root, artifact = tmp_path / "checkout", tmp_path / "artifact"
    for location in (root, artifact):
        (location / MANIFEST.parent).mkdir(parents=True)
        (location / AUDIT.parent).mkdir(parents=True)
    for name in ("requirements.txt", "pyproject.toml", "reports/releases/frozen_references.json"):
        (root / name).write_text("{}")
    monkeypatch.setenv("GITHUB_SHA", REVISION)
    release.create(root, REVISION)
    (artifact / MANIFEST).write_bytes((root / MANIFEST).read_bytes())
    (artifact / AUDIT).write_text(json.dumps({"all_passed": True, "results": {
        "current_release_integrity": {"returncode": 0, "stdout": json.dumps(release.verify(root))},
        "pytest": {"returncode": 0},
    }}))
    (root / MANIFEST).write_text('{"old": true}')
    return root, artifact


def test_install_verifies_exact_attested_tree(evidence, monkeypatch):
    root, artifact = evidence
    monkeypatch.setenv("GITHUB_SHA", "b" * 40)
    install(root, artifact, REVISION)
    assert (root / MANIFEST).read_bytes() == (artifact / MANIFEST).read_bytes()
    assert (root / AUDIT).read_bytes() == (artifact / AUDIT).read_bytes()
    assert release.files(root) == json.loads((root / MANIFEST).read_bytes())["source_sha256"]


def test_wrong_commit_is_rejected(evidence):
    root, artifact = evidence
    with pytest.raises(ValueError, match="selected source commit"):
        install(root, artifact, "b" * 40)
    assert json.loads((root / MANIFEST).read_bytes()) == {"old": True}


def test_failed_ci_is_rejected(evidence):
    root, artifact = evidence
    audit = json.loads((artifact / AUDIT).read_bytes())
    audit["results"]["pytest"]["returncode"] = 1
    (artifact / AUDIT).write_text(json.dumps(audit))
    with pytest.raises(ValueError, match="Strict CI audit"):
        install(root, artifact, REVISION)
    assert not (root / AUDIT).exists()


def test_changed_source_restores_previous_evidence(evidence):
    root, artifact = evidence
    (root / "requirements.txt").write_text("changed")
    with pytest.raises(AssertionError, match="source checksum mismatch"):
        install(root, artifact, REVISION)
    assert json.loads((root / MANIFEST).read_bytes()) == {"old": True}
    assert not (root / AUDIT).exists()
