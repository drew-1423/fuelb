# International market coverage and quality

Generated for 2026-12-11T07:26:37.860158+00:00. Counts below are actual stored observations, not estimates.

| Series | Unique valid dates | Earliest | Latest | Latest normalized value | Stale |
| --- | ---: | --- | --- | --- | --- |
| brent_spot | 9147 | 1987-05-20 | 2026-12-08 | 101.36 USD/bbl | False |
| nyh_gasoline | 9195 | 1986-06-02 | 2026-12-08 | 96.138 USD/bbl | False |
| us_gasoline_stocks | 1927 | 1990-01-05 | 2026-12-04 | 223.235 million_bbl | False |
| us_crude_stocks | 2306 | 1982-08-20 | 2026-12-04 | 424.555 million_bbl | False |
| us_refinery_utilization | 1884 | 1990-11-02 | 2026-12-04 | 97.7 percent | False |
| eurusd | 7002 | 1999-01-04 | 2026-12-04 | 1.0841 USD/EUR | False |
| italy_gasoline_ex_tax | 1095 | 2005-01-03 | 2026-12-07 | 0.880592 EUR/L | False |
| greece_gasoline_ex_tax | 1095 | 2005-01-03 | 2026-12-07 | 0.801595 EUR/L | False |
| lbp_payment_fx | 2 | 2023-05-12 | 2025-05-29 | 89700 LBP/USD | True |
| brent_futures | 0 | None | None | unknown USD/bbl | True |
| rbob_futures | 0 | None | None | unknown USD/bbl | True |
| gasoil_futures | 0 | None | None | unknown USD/bbl | True |
| cboe_ovx | 4912 | 2007-05-10 | 2026-11-12 | 51.72 percent_annualized | True |

## Latest collection outcomes

| Source | Result | Completed UTC | Detail |
| --- | --- | --- | --- |
| market_cboe | success | 2026-11-13T16:28:03.126952+00:00 | 4912 reviewed/imported rows |
| market_ec | success | 2026-12-10T21:23:42.100020+00:00 | 2,192 rows parsed; 2 new observations |
| market_eia | success | 2026-12-10T21:23:34.195094+00:00 | 24,459 rows parsed; 13 new observations |
| market_fed | success | 2026-12-10T21:23:49.499147+00:00 | 7,285 rows parsed; 8 new observations |
| market_official_review | success | 2026-11-14T20:06:38.456497+00:00 | 1 reviewed/imported rows |
| market_yahoo | partial | 2026-11-12T11:01:09.971477+00:00 | rows parsed: unavailable; 0 new observations; brent_futures: unavailable — AccessStopped: Request denied by robots policy; Stored fallback: brent_spot (latest 2026-11-03); not newly collected futures; rbob_futures: unavailable — AccessStopped: Request denied by robots policy; Stored fallback: nyh_gasoline (latest 2026-11-03); not newly collected futures; gasoil_futures: unavailable — AccessStopped: Request denied by robots policy |

## Availability and validation

38,858 immutable observations; 293 invalid/missing rows retained. 0 dates with captured value revisions; 0 same-capture contradictions quarantined. Raw hash failures: 0.
39 long interval candidates; 2833 unclassified weekday/weekly calendar candidates. These include holidays and cannot be called missing market sessions without an authoritative calendar. No filling or interpolation was applied.
40 large-move review candidates; 0 unusual reference-weekday candidates. Review flags do not prove source errors or erase real market shocks.
Known per-observation publication timestamps: 0. Documented original historical vintages: 0. Dates in today's workbook are not release timestamps.
At 1380 historical source-date origins, 10 have any market value proven available by this project's capture/vintage evidence. Origins are assumed 00:00 Asia/Beirut; Lebanese announcement times are still unknown.

## Historical relationships

735 comparisons pair adjacent corroborated/document-verified Lebanese rows separated by at most 14 days. Conflict rows and unverified neighbors are excluded. These remain source-date comparisons, not certified consecutive official decisions.
The CSV reports fixed 0, 3, 7 and 14 calendar-day additional lags, seven-day market returns and Lebanese decision-to-decision changes by provisional regime. Latest revised market histories and assumed release lags are used. Correlations are descriptive, dependent and confounded by FX/tax regimes; no causation, optimal transmission lag or forecast accuracy is established.
For the provisional November 2022–May 2025 bucket, the fixed zero-additional-lag correlations are:

| Market return | Pairs | Correlation |
| --- | ---: | ---: |
| brent_spot | 160 | 0.098 |
| nyh_gasoline | 160 | 0.189 |
| italy_gasoline_ex_tax | 160 | 0.015 |
| greece_gasoline_ex_tax | 160 | 0.172 |
| eurusd | 160 | 0.041 |

Zero additional lag still includes the assumed publication lag (14 EIA / 7 Commission / 10 H.10 calendar days). Results change with lag and regime; this analysis does not establish a reliable leading variable or a statutory transmission window.

## Missing datasets

- **platts_AAWZA00**: Genuine FOB Med 95 RON assessment; licensed history and release vintages absent; exact current Lebanese retail symbol unverified.
- **platts_AAWZB00**: Genuine CIF Med assessment includes freight; licensed history absent; do not add freight twice.
- **eurobob_wholesale**: ARA barge gasoline is a different regional/product basis; licensed history absent.
- **ice_brent_contracts**: Actual futures contracts and settlements absent; need licensed contract history, expiration calendar and explicit roll policy.
- **med_clean_freight**: No authorized Med clean-product freight/war-risk premium history obtained; Baltic data need a licence.
- **med_refinery_outages**: No verified dated structured regional outage/capacity history obtained.
- **pricing_formula_fx**: Only one reviewed customer-payment FX observation; full formula FX series and regime transitions remain unresolved.
- **opec_monthly**: Public monthly reports available as context; structured vintage-preserving extraction deferred, no invented observations.

## Readiness

Collectors, normalized storage, trailing features and audit checks are ready for research. Institutional historical backtesting is blocked by original release vintages, unknown Lebanese announcement times, incomplete formula/FX evidence and missing licensed Mediterranean assessments. No forecasting model was trained.

See `research/international_market_sources.md`, `docs/market_data.md`, the JSON report and companion quality CSVs for definitions and procedures.
