"""Pure negative controls. No browser or live service required."""

from pathlib import Path
import importlib.util
import json

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location(
    "snapshot", ROOT / "scripts/check_public_snapshot.py"
)
snapshot = importlib.util.module_from_spec(spec)
spec.loader.exec_module(snapshot)
EXPECT = dict(tag="t", identity="abc", widget=[1000, 1100, 1], code="xyz")


def view(**kwargs):
    data = dict(
        tag="t",
        identity="abc",
        code="xyz",
        state="current",
        busy=False,
        prices=["1,000 LBP", "1,100 LBP"],
        headings=snapshot.ROUTES[""],
    )
    data.update(kwargs)
    return data


@pytest.mark.parametrize(
    "change",
    [
        dict(code="old"),
        dict(identity="other"),
        dict(tag="older"),
        dict(heading=None, headings=[]),
        dict(exception=True),
        dict(busy=True),
        dict(state="hydrating"),
        dict(state="behind"),
        dict(prices=["1,000 LBP", "1,001 LBP"]),
    ],
)
def test_wrong_generation_or_incomplete_view(change):
    assert snapshot.verdict(EXPECT, "", view(**change)) != "verified"


def test_correct_route_and_premerge_identity():
    assert snapshot.verdict(EXPECT, "", view()) == "verified"
    assert snapshot.verdict(EXPECT, "?view=calculator", view()) != "verified"
    pre = {k: v for k, v in EXPECT.items() if k != "code"}
    assert snapshot.verdict(pre, "", view(code=None)) == "verified"
    for route in snapshot.ROUTES:
        assert (
            snapshot.verdict(EXPECT, route, view(headings=snapshot.ROUTES[route]))
            == "verified"
        )


def test_no_green_on_widget_mismatch(monkeypatch, tmp_path):
    manifest = tmp_path / "published_storage.json"
    manifest.write_text(json.dumps({"tag": "t"}))
    (tmp_path / "widget_snapshot.json").write_text("[1000,1100,1]")
    from io import BytesIO

    def download(url, timeout):
        return BytesIO(
            manifest.read_bytes() if url.endswith(manifest.name) else b"[1000,1200,1]"
        )

    monkeypatch.setattr(snapshot, "urlopen", download)
    with pytest.raises(ValueError, match="widget mismatch"):
        snapshot.canonical(manifest)


@pytest.mark.parametrize("marker", [None, "", "wrong"])
def test_distinguish_marker_and_quote_failures(marker):
    rendered = view(code=marker, prices=["1,000 LBP", "Awaiting eligible inputs"])
    reason = snapshot.diagnosis(EXPECT, "", rendered)
    assert reason.startswith("code_mismatch")
    assert ("marker=different" if marker else "marker=missing") in reason
    assert "data=rendered_price_mismatch" in reason
    assert snapshot.diagnosis(EXPECT, "", view(code=marker)) != "verified"
    assert snapshot.diagnosis(EXPECT, "", view()) == "verified"


def test_manual_sync_always_runs_strict_browser_verification():
    workflow = (ROOT / ".github/workflows/sync-streamlit.yml").read_text()
    condition = "if: success() && (steps.sync.outputs.changed == 'true' || github.event_name != 'schedule')"
    for name in ("Prepare browser snapshot verification", "Verify snapshot loaded on the public app"):
        step = workflow.split("- name: " + name, 1)[1].split("- name:", 1)[0]
        assert condition in step
        assert "continue-on-error" not in step
    assert "python scripts/previous_sync.py" in workflow
    assert "Live browser verification skipped" in workflow
    assert "python scripts/check_public_snapshot.py --review" not in workflow
