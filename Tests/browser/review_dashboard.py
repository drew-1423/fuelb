"""Collect browser evidence from the public dashboard or a hosted candidate."""
import base64
import json
import os
from pathlib import Path
import sys
from time import perf_counter
from urllib.parse import urljoin

from playwright.sync_api import Error, expect, sync_playwright

ROOT = Path("/tmp/fuelb-review")
WIDTHS = (320, 375, 390, 430, 768, 1024, 1280, 1440, 1920)
PAGES = (
    "driver", "calculator", "alerts", "trajectory", "markets", "briefing",
    "forecast-review", "performance", "timeline", "volatility", "quality",
)
AXE = str(ROOT / "axe.min.js")


def capture(page, url, slug, width, output, *, detail=None):
    start = perf_counter()
    suffix = f"&detail={detail}" if detail else ""
    address = url if output.name == "live" and slug == "driver" else f"{url.rstrip('/')}/?view={slug}{suffix}"
    request = page.goto(address, wait_until="domcontentloaded", timeout=35_000)
    if output.name == "live":
        print(f"Live probe HTTP {request.status if request else 'unavailable'}", flush=True)
    if detail == "actual" and output.name == "before":
        heading = page.get_by_role("heading", name="Predicted vs actual", exact=True)
    else:
        heading = page.locator('[data-testid="stMain"] h1').first
    heading.wait_for(timeout=20_000)
    page.locator('[data-testid="stStatusWidget"]').wait_for(state="hidden", timeout=10_000)
    page.locator('[data-test-script-state="notRunning"]').wait_for(timeout=10_000)
    ready_ms = round((perf_counter() - start) * 1000)
    page.evaluate("document.fonts.ready")
    chart = page.locator('[data-testid="stPlotlyChart"]').first
    if chart.count():
        chart.locator(".js-plotly-plot").first.wait_for(timeout=8000)
    tag = f"{slug}-{detail}-{width}" if detail else f"{slug}-{width}"
    if width in (320, 375, 768, 1440):
        page.screenshot(path=output / f"{tag}.jpg", full_page=True, type="jpeg", quality=72)
    if output.name != "live" and width in (375, 1440) and slug in ("driver", "markets", "performance", "trajectory") and not detail:
        page.set_viewport_size({"width": width, "height": 900 if width == 1440 else 760})
        thumb = page.screenshot(type="jpeg", quality=34, scale="css")
        print(f"THUMB {output.name}/{tag} {base64.b64encode(thumb).decode()}", flush=True)
    shell = page.evaluate("""() => {
        const section = document.querySelector('[data-testid="stAppViewContainer"]');
        const summary = (el) => el.textContent.trim().replace(/\\s+/g, " ").slice(0, 120);
        return {
          outerOverflow: document.documentElement.scrollWidth - innerWidth,
          contentOverflow: section.scrollWidth - section.clientWidth,
          headings: [...section.querySelectorAll('h1,h2,h3')].map(summary),
          controls: [...section.querySelectorAll('summary, [role=tab], [role=radio], button')].map(summary)
              .filter(Boolean).slice(0, 75),
          charts: section.querySelectorAll('.js-plotly-plot').length,
          nativeExceptions: section.querySelectorAll('[data-testid="stException"]').length
        };
    }""")
    shell["dom_nodes"] = page.locator("[data-testid=stMain] *").count()
    if width in (375, 1440):
        page.add_script_tag(path=AXE)
        shell["accessibility"] = page.evaluate("""async () => {
            const result = await axe.run({runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']}});
            return result.violations.map(v => ({id: v.id, impact: v.impact, nodes: v.nodes.length}));
        }""")
        expansions = []
        for item in page.locator("main details, [data-testid=stMain] details").all():
            summary = item.locator(":scope > summary")
            if summary.count() and summary.is_visible() and not item.get_attribute("open"):
                summary.click(timeout=5000)
                expansions.append(summary.inner_text().strip()[:120])
        shell["expanded"] = expansions
    shell.update(width=width, view=slug, detail=detail, ready_ms=ready_ms)
    return shell


def check_overview_layout(page):
    cards = [
        page.locator(f".st-key-{key}").first.bounding_box()
        for key in ("recorded_quote", "forecast_quote", "driver_utility", "driver_chart")
    ]
    assert all(cards), "the four overview panels must be visible"
    current, predicted, fill_up, chart = cards
    assert abs(current["width"] - predicted["width"]) < 2, cards
    assert abs(current["height"] - predicted["height"]) < 2, cards
    assert abs(fill_up["height"] - chart["height"]) < 2, cards

    shortcuts = page.locator(".st-key-driver_actions").first.bounding_box()
    heading = page.get_by_role("heading", name="Lebanon gasoline 95", exact=True).bounding_box()
    assert heading and shortcuts and shortcuts["x"] > heading["x"]
    assert abs(shortcuts["y"] - heading["y"]) < 24

    for width in (1440, 375):
        page.set_viewport_size({"width": width, "height": 900})
        tiles = [
            page.get_by_role(role, name=name, exact=True).bounding_box()
            for role, name in (
                ("button", "Fuel outlook"), ("button", "Source evidence"),
                ("button", "Validation details"), ("link", "Alert center"),
            )
        ]
        assert all(tiles), tiles
        one, two, three, four = tiles
        assert abs(one["y"] - two["y"]) < 2 and abs(three["y"] - four["y"]) < 2, tiles
        assert abs(one["x"] - three["x"]) < 2 and abs(two["x"] - four["x"]) < 2, tiles
        assert two["x"] > one["x"] and three["y"] > one["y"], tiles
    page.set_viewport_size({"width": 1440, "height": 900})


def exercise(page, url):
    """Use the same rendered controls a visitor uses. This run never requests refresh."""
    def open_view(slug):
        page.goto(f"{url}/?view={slug}", timeout=45_000)
        page.locator('[data-testid="stMain"] h1').first.wait_for(timeout=45_000)

    open_view("driver")
    page.locator(".st-key-driver_chart .js-plotly-plot").wait_for()
    check_overview_layout(page)
    expect(page.get_by_role("heading", name="Reviews", exact=True)).to_have_count(1)
    expect(page.locator(".fuel-review")).to_have_count(10)
    reviews = page.locator(".fuel-review").evaluate_all(
        "nodes => nodes.map(node => Math.round(node.getBoundingClientRect().top))"
    )
    assert len(set(reviews)) == 2 and all(reviews.count(row) == 5 for row in set(reviews))
    expect(page.get_by_role("link", name="Snapshot manifest")).to_be_visible()
    for basis in ("FOB", "CIF"):
        expect(page.get_by_role("link", name=f"{basis} source and date")).to_be_visible()
    page.get_by_text("Public CommodityScope assessments", exact=True).click()
    for basis in ("FOB", "CIF"):
        widget = page.locator(f'.st-key-driver_mediterranean iframe[title="CommodityScope {basis} assessment"]')
        expect(widget).to_be_visible()
    page.get_by_role("button", name="Fuel outlook", exact=True).click()
    expect(page.get_by_role("button", name="Copy fuel outlook", exact=True)).to_be_visible()
    page.keyboard.press("Escape")
    page.get_by_role("button", name="Source evidence", exact=True).click()
    expect(page.get_by_text("Older quotes are evidence history", exact=False)).to_be_visible()
    page.keyboard.press("Escape")
    liters = page.locator(".st-key-tank_liters input")
    page.get_by_role("button", name="+20 L", exact=True).click()
    expect(liters).to_have_value("40")
    expect(page.get_by_text("For 20 L at the current recorded price", exact=False)).to_be_visible()
    page.get_by_role("button", name="Calculate", exact=True).click()
    expect(page.get_by_text("For 40 L at the current recorded price", exact=False)).to_be_visible()
    page.get_by_text("USD budget", exact=True).click()
    amount = page.get_by_role("spinbutton", name="Budget · USD")
    expect(amount).to_have_value("50.00")
    expect(page.get_by_text("$50.00 at the current recorded price", exact=True)).to_be_visible()
    amount.fill("65")
    page.get_by_role("button", name="Calculate", exact=True).click()
    expect(page.get_by_text("$65.00 at the current recorded price", exact=True)).to_be_visible()
    page.get_by_role("button", name="Price trajectory", exact=True).focus()
    page.keyboard.press("Enter")
    page.get_by_text("Forecast horizon", exact=True).wait_for()

    open_view("trajectory")
    horizon = page.locator(".st-key-price_horizon [role=combobox]")
    horizon.click()
    page.get_by_role("option", name="7 days", exact=True).click()
    for label in ("Overlay saved retrospective predictions", "Show all forecast horizons on chart"):
        toggle = page.get_by_role("checkbox", name=label)
        toggle.focus()
        page.keyboard.press("Space")
        expect(toggle).to_be_checked()
    page.locator(".js-plotly-plot").first.wait_for()
    page.get_by_text("How to read this chart", exact=True).click()
    page.get_by_text("All eight forecast horizons", exact=True).wait_for()

    open_view("markets")
    page.get_by_text("Comparison window", exact=True).wait_for()
    page.locator(".st-key-market_compare_window").get_by_text("30 days", exact=True).click()
    page.get_by_text("Public CommodityScope assessments", exact=True).click()
    page.locator('iframe[title="CommodityScope FOB assessment"]').wait_for()
    page.locator('iframe[title="CommodityScope CIF assessment"]').wait_for()
    assert page.locator('iframe[src*="commodityscope.com/desk/api/feed"]').count() == 0
    briefing = page.get_by_role("link", name="Open market briefing")
    expect(briefing).to_be_visible()
    destination = urljoin(page.url, briefing.get_attribute("href") or "")
    assert destination.endswith("?view=briefing")
    page.goto(destination)
    page.get_by_role("button", name="Download analyst report").wait_for()

    open_view("performance")
    page.get_by_text("Predicted vs actual", exact=True).first.click()
    comparison = page.locator(".st-key-prospective_comparison_horizon [role=combobox]")
    comparison.wait_for(timeout=12_000)
    comparison.click()
    page.get_by_role("option", name="7 days", exact=True).click()
    details = page.get_by_role("checkbox", name="Show full details")
    details.focus()
    page.keyboard.press("Space")
    expect(details).to_be_checked()
    page.get_by_text("Backtesting", exact=True).first.click()
    page.get_by_text("Backtest dataset", exact=True).wait_for()
    page.locator(".js-plotly-plot").first.wait_for()
    page.screenshot(path=ROOT / "evidence" / "after" / "backtesting-interaction-1440.jpg", full_page=True)

    open_view("calculator")
    page.get_by_role("button", name="Calculate scenario", exact=True).click()
    page.get_by_text("Scenario calculation", exact=True).wait_for()
    page.get_by_text("Hypothetical price", exact=False).first.wait_for()

    open_view("forecast-review")
    review = page.locator(".st-key-forecast_review_horizon [role=combobox]")
    review.click()
    root = page.locator("[data-test-script-state]")
    expect(root).to_have_attribute("data-test-script-state", "notRunning")
    root.evaluate("""app => {
        window.reviewRerunFinished = false;
        const watcher = new MutationObserver(changes => {
            if (changes.some(change => change.oldValue === "running") &&
                app.getAttribute("data-test-script-state") === "notRunning") {
                watcher.disconnect();
                window.reviewRerunFinished = true;
            }
        });
        watcher.observe(app, {
            attributes: true,
            attributeOldValue: true,
            attributeFilter: ["data-test-script-state"],
        });
    }""")
    page.get_by_role("option", name="7 days", exact=True).click()
    page.wait_for_function("() => window.reviewRerunFinished")
    page.get_by_text("Export for model review", exact=True).click()
    download = page.get_by_role("button", name="Download research packet")
    expect(download).to_be_enabled()
    download.focus()
    with page.expect_download() as packet:
        page.keyboard.press("Enter")
    assert packet.value.suggested_filename == "fuel-forecast-review-day_7.json"



def main():
    url, label = sys.argv[1:3]
    output = ROOT / "evidence" / label
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    with sync_playwright() as p:
        executable = os.environ.get('FUELB_BROWSER_EXECUTABLE')
        browser = p.chromium.launch(executable_path=executable)
        for width in ((375,) if label == "live" else WIDTHS):
            page = browser.new_page(viewport={"width": width, "height": 920 if width >= 768 else 812})
            views = [(slug, None) for slug in PAGES] if width in (375, 768, 1440) else [("driver", None)]
            if label == "live":
                views = views[:2]
            if width in (375, 1440):
                views.append(("performance", "actual"))
            for slug, detail in views:
                try:
                    row = capture(page, url, slug, width, output, detail=detail)
                except Error as error:
                    row = {"view": slug, "detail": detail, "width": width, "error": str(error)[:250],
                           "body_preview": page.locator("body").inner_text(timeout=5000)[:400]}
                    page.screenshot(path=output / f"error-{slug}-{detail}-{width}.jpg", type="jpeg")
                rows.append(row)
                (output / "audit.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
                print("AUDIT", json.dumps(row), flush=True)
                if label == "live" and len(rows) >= 2 and all("error" in r for r in rows):
                    raise SystemExit("The deployed site did not render the first two views")
            page.close()
        if label == "after":
            page = browser.new_page(viewport={"width": 1440, "height": 900})
            page.set_default_timeout(12_000)
            try:
                exercise(page, url)
            except Error:
                page.screenshot(path=output / "interaction-failure.jpg", full_page=True, type="jpeg")
                raise
            print("Finished rendered dashboard interactions", flush=True)
    if not any("error" not in row for row in rows):
        raise SystemExit("Could not render any FuelB views")
    if label == "after":
        failures = [row for row in rows if row.get("error") or row.get("nativeExceptions")
                    or row.get("outerOverflow", 0) > 1 or row.get("contentOverflow", 0) > 1]
        if failures:
            raise SystemExit(f"{len(failures)} views did not render within the viewport")


if __name__ == "__main__":
    main()
