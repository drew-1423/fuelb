# FuelB dashboard review

## Design decisions

- The current corroborated pump price leads. The next estimate, forecast date, change and research status form the second read. Source and capture clocks remain explicit. A last government-backed price is identified separately when the current eligible quote is provisional.
- The fill-up calculator follows the price implication on narrow screens. Existing estimate selection, historical replay, all eight horizons, source capture inspection, options, alert thresholds, sharing and immutable saved forecasts remain available.
- Markets starts with public NY Harbor and Brent prices indexed to a common date. TradingView documents the indexed comparison pattern. The dated quotes table follows the comparison, with detailed retrieval and publication clocks under source details, as in an institutional quote sheet. [TradingView chart settings](https://www.tradingview.com/support/solutions/43000748166-how-to-configure-your-supercharts/) · [FT Markets Data](https://markets.ft.markitdigital.com/data/) · [Bloomberg charts](https://professional.bloomberg.com/products/bloomberg-terminal/charts/)
- The Mediterranean panel explains FOB and CIF using the provider’s public pages and the existing sandboxed official embeds. The browser loads those embeds only on request. Trade flows and regional costs provide the economic context for the retail price, as in Kpler and Vortexa research. [Kpler commodity intelligence](https://www.kpler.com/product/commodities) · [Vortexa energy analytics](https://www.vortexa.com/wp-content/uploads/Vortexa-Energy-Analytics-App-is-now-available-on-The-Bloomberg-App-Portal.pdf)
- Prospective outcomes lead the quantitative view. Retrospective score and bias metrics, archived protocols, model versions, abstentions and backtests remain selectable. The chart distinguishes recorded points from estimated targets by shape and legend as well as color.
- Streamlit’s native controls and its tracked expander preserve focus semantics and defer the provider widgets. The app also skips the active forecast query on pages that do not display those estimates. [Streamlit performance](https://docs.streamlit.io/develop/concepts/design/performance)

## Prioritized findings and fixes

| Severity | Surface and task | Finding | Change in this PR |
| --- | --- | --- | --- |
| Major | Overview, deciding when to fill up | Refresh and secondary market content competed with the price and forecast. | Lead with the price pair and source dates. Move refresh below the forecast and data status. Keep the calculator ahead of the chart on small screens. |
| Major | Overview and market access | The public market inventory said Mediterranean data was awaiting access. | Explain the private research boundary, provide public source availability and links, and move the existing frames to a disclosure in Markets. |
| Major | Trajectory, choose a horizon | The estimate changed, but the plotted horizons did not respond. | Focus the chart on the selected horizon. Retain the all-horizon chart and optional retrospective overlay. |
| Major | Research, judge evidence | An analyst had to pass retrospective metrics before seeing results recorded in real time. | Put the prospective scorecard first and retain the complete evidence tables beside the compact view. |
| Minor | Quote provenance | Date, update labels and official status compete, especially when provisional. | Display corroboration and the last government-backed record with explicit dates. |
| Minor | Small screens, using charts | The market legend and toolbar fought for the same space in the rendered mobile draft. | Place the legend below the plot, separate series by dash and color, and keep the available chart tools. |
| Minor | Research navigation | The predicted-versus-actual subview had no H1. | Give the complete workspace one heading above native research controls. |
| Minor | Browser rendering cost | Route changes attached UI work unrelated to the selected view. | Defer the provider embeds and optional market source table. Query active forecasts only where the selected view uses them. |
| Minor | Navigation chrome | Branded artwork consumed navigation space and was serialized into each page render. | Use a small wordmark and keep the established perspectives and direct URLs. |

## Cloud review procedure

Run the browser workflow on the draft. The PR head and its base run on the same runner with the same hydrated public data. The artifact contains desktop, tablet and phone screenshots and separate JSON inventories for each version. Each inventory records viewport width, render time, visible controls, overspill, native exceptions and axe findings. The public URL probe is separate from the matched comparison. The release workflow checks the frozen model registry, data, governance, forecast history and widget.
