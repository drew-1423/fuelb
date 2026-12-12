# FuelB design system

FuelB applies the hierarchy of a financial price sheet to a decision a driver can make at the pump. The overview starts with two equal columns, one observed price and one estimate. Provenance and validation sit immediately beneath their values. A compact calculator and a wider chart form the next row. The sidebar uses FuelB’s petrol color as a consistent landmark from the overview to the research workspaces.

## Palette

| Role | Color | Use |
| --- | --- | --- |
| Canvas | `#F3F3EC` | Main workspace background |
| Surface | `#FBFAF7` | Price sheet, chart and form surfaces |
| Secondary surface | `#E9EFE8` | Selection, output and forecast context |
| Ink | `#182E2B` | Headings, body and price values |
| Secondary ink | `#51635D` | Dates, units, hints and chart labels |
| Rule | `#D2D9CF` | Surface and table divisions |
| Strong rule | `#7B9187` | Interactive outlines |
| Petrol | `#142F30` | Navigation and brand |
| Accent and focus | `#21645A` | Actions, focus and observed series |
| Increase / decrease | `#19604B` / `#A1362A` | Signed movement with a directional word or mark |
| Warning / error | `#80500F` / `#902B32` | Explicitly labeled validation and operational states |
| Forecast / replay | `#315F82` / `#825422` | Outlined forecast marker and separately labeled saved replay |

## Type and spacing

Newsreader 500 is reserved for the workspace title. Manrope 400–800 handles controls, section titles, prices and reading. Both files are local Latin subsets with system fallbacks for other scripts. Display prices use tabular figures at 32–52 px. Units and dates use 13–14 px, UI copy uses 14–16 px, and section headings use 18–24 px. Standard insets and gaps use 4, 8, 12, 16, 20, 24, 32 and 48 px. Shorter gaps keep related content together.

Font sources are Google Fonts Manrope v23 and Newsreader v26, fixed at optical size 36 and weight 500. Both use the SIL Open Font License. The license texts are in `static/` and were retrieved from Google Fonts revision `97b86ff6f36da243cc5de16185f9e82eebec2970`.

## Components and layout

- The paired price sheet uses a shared edge and the same typography for both prices. A small amount of tint differentiates the projected column. A research estimate or missing-input state stays explicit.
- Workspace sections align to the same gutters. On desktop, the calculator and chart align along their top and bottom edges. At narrow widths the quote sheet stacks, followed by the calculator, chart, evidence, provider assessments and Reviews.
- Chart actions sit in the chart header. Plot controls remain reachable from the keyboard. Use a stepped observation trace, a standalone target marker, quiet horizontal guides and a legend with words as well as shapes. Preserve original coverage, date semantics and uncertainty release rules.
- Native controls share a visible hover and focus treatment. Space important targets for touch, and suppress optional motion with the browser’s reduced-motion preference.
- Provider embeds show licensed public content. Keep direct FOB and CIF evidence links available alongside the embed states. Use words to distinguish verified, provisional, research-only, insufficient evidence and unavailable states.
- Preserve every workspace, the immutable forecast route and all ten homepage Reviews. Forecast Review is a separate research workspace.
