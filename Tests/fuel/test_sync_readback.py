import importlib.util
from pathlib import Path
from io import BytesIO
import json
import pytest


def script(name):
    src = Path(__file__).resolve().parents[2] / "scripts" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(name, src)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


s = script("previous_sync")
probe = script("check_public_snapshot")
ok = dict(
    run_number=6, head_sha="x", head_branch="main", conclusion="success", html_url="ref"
)


@pytest.mark.parametrize(
    "change",
    [
        dict(conclusion="failure"),
        dict(conclusion=None),
        dict(conclusion="cancelled"),
        dict(run_number=5),
        dict(head_sha="z"),
        dict(head_branch="topic"),
    ],
)
def test_no_silent_recovery(change):
    with pytest.raises(SystemExit):
        s.require_success([dict(ok, **change)], 7, "x")


def test_only_successful_predecessor():
    s.require_success([ok], 7, "x")
    for rows in [[], [ok, ok]]:
        with pytest.raises(SystemExit):
            s.require_success(rows, 7, "x")


def test_manifest(monkeypatch):
    from lebanon_fuel.automation import release

    files = {"src/lebanon_fuel/dashboard/served.py": "d" * 64}
    monkeypatch.setattr(
        probe,
        "urlopen",
        lambda url, timeout: BytesIO(json.dumps(dict(source_sha256=files)).encode()),
    )
    assert probe.deployed_inventory() == release.identity(files)
    files.clear()
    with pytest.raises(ValueError):
        probe.deployed_inventory()


def test_required_despite_correct_release():
    assert (
        probe.verdict(
            dict(tag="t", identity="x", code="z"),
            "",
            dict(tag="t", identity="x", state="current", headings=probe.ROUTES[""]),
        )
        == "code_mismatch"
    )


@pytest.mark.parametrize("updates", [True, False])
def test_one_bounded_reload(monkeypatch, updates):
    from types import SimpleNamespace

    route = "?view=calculator"
    clock = [0]
    monkeypatch.setattr(probe, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    class Page:
        url = probe.SITE
        reloads = 0

        def goto(self, *a, **kw):
            self.frames = [self]
            self.main_frame = self
            return SimpleNamespace(ok=True)

        def evaluate(self, script):
            return dict(
                tag="t",
                identity="x",
                state="current",
                headings=probe.ROUTES[route],
                code="good" if updates and self.reloads else None,
            )

        def reload(self, **kw):
            self.reloads += 1
            return SimpleNamespace(ok=True)

        def wait_for_timeout(self, ms):
            clock[0] += ms / 1000

    page = Page()
    args = (page, probe.SITE, route, dict(tag="t", identity="x", code="good"), 150)
    if updates:
        probe.check_route(*args)
    else:
        with pytest.raises(RuntimeError, match="code_mismatch"):
            probe.check_route(*args)
    assert page.reloads == 1 and clock[0] <= 150
