"""Require a rendered FuelB page, canonical snapshot and exact widget on every release."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
import time
from urllib.parse import urlparse
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://raw.githubusercontent.com/drew-1423/fuelb/main/reports/operations/"
SITE = "https://fuelb95.streamlit.app/"
ROUTES = {
    "": ("Lebanon gasoline 95", "Your fill-up"),
    "?view=calculator": ("Scenario simulator", "Macro scenarios"),
    "?view=performance&detail=actual": ("Model performance", "Predicted vs actual"),
}


def canonical(manifest):
    """Do not accept a stale deployment or a newer, unpinned pointer."""
    raw = manifest.read_bytes()
    widget = json.loads(manifest.with_name("widget_snapshot.json").read_bytes())
    with urlopen(BASE + "published_storage.json", timeout=18) as response:
        if response.read() != raw:
            raise ValueError("canonical publication changed")
    with urlopen(BASE + "widget_snapshot.json", timeout=18) as response:
        if json.load(response) != widget:
            raise ValueError("live widget mismatch")
    if (
        len(widget) != 3
        or type(widget[2]) is not int
        or widget[2] < 0
        or widget[2] > time.time() + 1
        or (widget[1] is not None and (not widget[0] or not widget[2]))
        or any(x is not None and (type(x) is not int or x <= 0) for x in widget[:2])
    ):
        raise ValueError("invalid widget")
    return dict(
        tag=json.loads(raw)["tag"], identity=sha256(raw).hexdigest(), widget=widget
    )


def verdict(expected, route, view):
    if view.get("exception"):
        return "application_exception"
    if view.get("busy") or not all(h in view["headings"] for h in ROUTES[route]):
        return "route_pending"
    if view.get("state") not in ("current", "unverified"):
        return "snapshot_pending"
    # The app's canonical lookup may be pending. Independently check the exact
    # pointer and widget over HTTPS on both sides of this browser transaction.
    for key in ("tag", "identity", "code"):
        if key in expected and view.get(key) != expected[key]:
            return key + "_mismatch"
    if route == "":
        for value, label, actual in zip(
            expected["widget"][:2],
            ("Needs verification", "Awaiting eligible inputs"),
            view["prices"],
            strict=True,
        ):
            if actual != (f"{value:,} LBP" if value is not None else label):
                return "rendered_price_mismatch"
    return "verified"


# Community Cloud wraps the app in an iframe. Only accept the visible FuelB
# document on the intended host. The loading shell can render a heading too.
READ_VIEW = """() => {
 const root=document.querySelector('[data-testid=stMain]');
 const marker=document.querySelector('#fuel-publication');
 if(!root || !marker || !root.getClientRects().length) return null;
 const text=n=>n?.innerText?.trim();
 const headings=Array.from(root.querySelectorAll("h1,h2,h3"))
     .filter(n=>n.getClientRects().length>0).map(text);
 return {headings, tag:marker.dataset.servedRelease, identity:marker.dataset.snapshotId,
         code:marker.dataset.servedCode, state:marker.dataset.publicationState,
         busy:!!document.querySelector('[data-testid="stStatusWidget"]')?.getClientRects().length,
         exception:!!root.querySelector('[data-testid=stException]'),
         prices:['recorded','forecast'].map(key=>text(root.querySelector(
            '.st-key-'+key+'_quote [data-testid=stMetricValue]')))};
}"""


def diagnosis(expected, route, view):
    """Explain simultaneous failures without treating partial matches as success."""
    reason = verdict(expected, route, view)
    if reason != "code_mismatch":
        return reason
    status = "different" if view.get("code") else "missing"
    data = verdict({k: v for k, v in expected.items() if k != "code"}, route, view)
    return f"code_mismatch, marker={status}, data={data}"


def check_route(page, site, route, expected, deadline):
    from playwright.sync_api import Error

    start = time.monotonic()
    response = page.goto(site + route, wait_until="domcontentloaded", timeout=35000)
    if not response or not response.ok:
        raise RuntimeError("host response unavailable")
    reason = "no_app_frame"
    while time.monotonic() < deadline:
        for frame in page.frames:
            if urlparse(frame.url).netloc != urlparse(site).netloc:
                continue
            try:
                if frame != page.main_frame and not frame.frame_element().is_visible():
                    continue
                view = frame.evaluate(READ_VIEW)
                if not view:
                    continue
                reason = diagnosis(expected, route, view)
                if reason == "verified":
                    print(
                        json.dumps(
                            dict(
                                route=route or "overview",
                                frame="embedded"
                                if frame != page.main_frame
                                else "main",
                                tag=view["tag"],
                                identity=view["identity"],
                                code=view.get("code"),
                                elapsed_s=round(time.monotonic() - start, 2),
                                result=reason,
                            )
                        ),
                        flush=True,
                    )
                    return
            except Error:
                reason = "frame_navigation"
        page.wait_for_timeout(500)
    raise RuntimeError(f"Required live view {route or 'overview'} failed ({reason})")


def inspect(site, expected, seconds):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(viewport={"width": 375, "height": 812})
            for route in ROUTES:
                check_route(page, site, route, expected, time.monotonic() + seconds)
        finally:
            browser.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--manifest",
        type=Path,
        default=ROOT / "reports/operations/published_storage.json",
    )
    parser.add_argument("--seconds", type=int, default=150)
    parser.add_argument(
        "--review",
        action="store_true",
        help="Pre-merge check of the existing production release",
    )
    args = parser.parse_args()
    expected = canonical(args.manifest)
    request = expected.copy()
    if not args.review:
        sys.path.insert(0, str(ROOT / "src"))
        from lebanon_fuel.automation import release

        request["code"] = release.identity(release.files(ROOT))
    inspect(SITE, request, args.seconds)
    if canonical(args.manifest) != expected:
        raise RuntimeError("publication changed during check")
    print(json.dumps(dict(status="verified", **request)))


if __name__ == "__main__":
    main()
