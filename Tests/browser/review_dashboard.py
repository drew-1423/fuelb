"""Collect browser evidence from the public dashboard or a hosted candidate."""
import base64
import json
from pathlib import Path
import sys
from time import perf_counter

from playwright.sync_api import Error, sync_playwright

ROOT = Path("/tmp/fuelb-review")
WIDTHS = (375, 390, 430, 768, 1280, 1440)
PAGES = (
    "driver", "calculator", "alerts", "trajectory", "markets", "briefing",
    "forecast-review", "performance", "timeline", "volatility", "quality",
)
AXE = str(ROOT / "axe.min.js")


def capture(page, url, slug, width, output, *, detail=None):
    start = perf_counter()
    suffix = f"&detail={detail}" if detail else ""
    page.goto(f"{url.rstrip('/')}/?view={slug}{suffix}", timeout=45_000)
    page.locator('[data-testid="stAppViewContainer"] h1').first.wait_for(timeout=65_000)
    page.locator('[data-testid="stStatusWidget"]').wait_for(state="hidden", timeout=45_000)
    ready_ms = round((perf_counter() - start) * 1000)
    page.evaluate("document.fonts.ready")
    tag = f"{slug}-{detail}-{width}" if detail else f"{slug}-{width}"
    if width in (375, 768, 1440):
        page.screenshot(path=output / f"{tag}.jpg", full_page=True, type="jpeg", quality=72)
    if width in (375, 1440) and slug in ("driver", "markets", "performance") and not detail:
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
    if width in (375, 1440):
        page.add_script_tag(path=AXE)
        shell["accessibility"] = page.evaluate("""async () => {
            const result = await axe.run({runOnly: {type: 'tag', values: ['wcag2a', 'wcag2aa', 'wcag21aa']}});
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


def main():
    url, label = sys.argv[1:3]
    output = ROOT / "evidence" / label
    output.mkdir(parents=True, exist_ok=True)
    rows = []
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for width in WIDTHS:
            page = browser.new_page(viewport={"width": width, "height": 920 if width >= 768 else 812})
            views = [(slug, None) for slug in PAGES] if width in (375, 768, 1440) else [("driver", None)]
            if width in (375, 1440):
                views.append(("performance", "actual"))
            for slug, detail in views:
                try:
                    row = capture(page, url, slug, width, output, detail=detail)
                except Error as error:
                    row = {"view": slug, "detail": detail, "width": width, "error": str(error)[:250]}
                rows.append(row)
                (output / "audit.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
                print("AUDIT", json.dumps(row), flush=True)
            page.close()
    if not any("error" not in row for row in rows):
        raise SystemExit("Could not render any FuelB views")


if __name__ == "__main__":
    main()
