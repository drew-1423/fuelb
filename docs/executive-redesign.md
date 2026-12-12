# FuelB executive redesign

The overview uses a paired price sheet, a calculator that precedes the chart on phones, and a more compact grouping of forecast, source and market evidence. The observed quote and research estimate carry equal visual weight. Their respective source, forecast target and approval status remain adjacent. The same sidebar, typography, controls and plot treatment extend through the existing research workspaces. The overview still includes all ten community Reviews.

## Design decision

| Direction | Desktop and phone findings |
| --- | --- |
| Editorial financial intelligence | A joined quote sheet and quieter controls made the two prices easiest to compare. The serif workspace title gave FuelB a distinct identity. |
| Precision market terminal | Compact filters worked well for analysis. The dark canvas and dense metadata made the first fuel lookup harder to scan on a phone. |
| Premium consumer finance | A prominent calculator worked well on a phone. The card treatments and softer palette diluted the hierarchy between the chart, prices and tools. |

The independent reviewer selected the editorial direction and recommended the consumer concept’s mobile calculator order. The implementation retains the native Streamlit sidebar for complete route coverage and uses compact controls from the terminal concept where they improve analysis.

## Baseline and validation

- Source base `416245919c680b6270c44f42a2bccc594b65edcd`.
- Public snapshot `fuel-storage-48853057514-1`, manifest SHA-256 `a4a299ec60222f2910d27f78677df0deb345e20b89a2bc4beff286081b037cff`.
- Matched examples use the 11 December 2026 recorded quote of 2,119,000 LBP and the 2,117,308 LBP research estimate, both per 20 L. Eligibility continues to depend on the application clock and the existing evidence rules.
- The hosted production page exposed the matching data snapshot. The exact hosted source commit was unavailable. Source comparisons used the local pinned baseline and the same hydrated data.
- The existing `+20 L` button still adds to the draft. The cost result stays at the previous volume until Calculate. At the pinned quote, 20 L shows $23.68 and a submitted 40 L shows $47.35. This inherited issue is separate from the visual work.
- Mediterranean reference links stay available beside the provider frames. An unavailable embed yields the provider source and date without a substituted price. The page exposes the official public embed only.

## Design tools

The three skills were installed as reviewed, project-local materials in Codex Cloud and read directly by the design team. Impeccable’s automatic hooks and native engine were left disabled. The browser infrastructure uses the repository’s Playwright and axe-core setup. Exact changes and verification use the branch commit and the release verifier’s isolated candidate attestation.

| Tool | Version or source revision |
| --- | --- |
| Impeccable written workflows | `skill-v4.13.8` at `246123e2cff965b81ae1faafcacd793fb3fea470`, archive SHA-256 `59b4b2294275cba719ad08c97834817e355ca6d35a13312a41a35a6d21e88080` |
| OpenAI Frontend Skill | `82d2c5b44ac234ec0f204f647562a4349d90ef43`, the original curated skill revision |
| Anthropic Frontend Design | `c82f95bc9d46711013adb11f692bcd915f559ce0`, `skills/frontend-design` |
| Browser automation | Playwright `1.55.0`, axe-core `4.10.3` |

For production and usage criteria, see [PRODUCT.md](../PRODUCT.md). For visual rules and font sources, see [DESIGN.md](../DESIGN.md).
