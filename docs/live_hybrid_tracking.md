# Live Hybrid decision tracking

The live issuer manually pins the existing `G_hybrid` artifact for each configured horizon so prospective tracking follows a fixed method. Development out-of-fold scores describe each fitted family and did not select the live pin. An ineligible horizon records an abstention in the same atomic refresh and adds its reason. Public views display Hybrid results only. Historical model tests and the original forecast ledger stay available for internal audit.

Setting `[forecasting].enabled = false` disables all four live tiers. The dashboard withholds current forecasts as soon as it loads that configuration. The next successful publication carries eight abstentions and a null widget forecast alongside the latest eligible recorded price. Existing widget clients can retain the previous snapshot until the next successful fetch. Immutable forecast links and separately configured research experiments remain available.

Tier 1 requires an artifact-specific approval with reviewed supported regimes and a verified regime on the current anchor. A dated `production_eligibility` review on that anchor must name the same artifact SHA-256, include `assessed_at` and `valid_through` clocks, and explicitly assess FX disruption, tax changes, government intervention and model input support. Market edition certification uses stored capture identifiers and availability clocks. The repository has no live producer of verified regulatory and risk assessments. The approval also authorizes intervals and probabilities separately. Tier 2 historical calibration counts are recorded as research evidence and public ranges depend on the separate live calibration described below.

The scheduled or manual refresh reviews the first recorded date after the forecast base. A provisional score requires exact dated IPT agreement with TotalEnergies or Taqtek, a date after the forecast's Beirut issuance day, and no observed conflict, intervening unverified record or gap exceeding seven days. These checks cannot establish that all decisions were captured. Same-day outcomes require stronger timing evidence. Source changes append review events and may withdraw a provisional score. The original forecast and earlier scores remain immutable. Official scoring uses the existing reviewed-manifest process, with publication and effective timing and complete sequence evidence. Provisional and official scores are presented separately.

The next-update range uses prospectively settled errors from the exact Hybrid artifact. Official outcomes calibrate government-backed starting prices. Supplier agreements calibrate provisional starting prices. Both require at least 30 distinct outcomes for fitting and at least 20 chronological coverage checks. Recent rolling empirical coverage must fall between 80% and 98% for the nominal 90% interval. The minimum half-width is 5,000 LBP per 20 L. Calendar and later-decision ranges need their own mature evidence. Existing retrospective bands and probabilities are withheld by the pinned issuer.

## AAWZB00 licensed trial

[S&P Global lists refined-product market data, a demo and full-history access](https://www.spglobal.com/energy/en/products-solutions/fuels-refined-products/fuels-refining-market-data). Its public material does not supply the continuous licensed series with original release timestamps needed for a point-in-time trial. Obtain authorized AAWZB00 evaluation data and confirm whether the licence allows derived outputs to be published. Do not commit the raw data or credentials to this repository.

Normalize the trial file to `symbol,observation_date,mid,unit,published_at`, with one original AAWZB00 assessment per date, USD/mt and an explicit offset on publication timestamps. Run privately from the project root.

```sh
PYTHONPATH=src .venv/bin/python scripts/evaluate_med_benchmark.py \
  --input /absolute/path/to/authorized-aaWZB00.csv \
  --authorization 'S&P evaluation agreement reference'
```

The comparison asks whether pre-issuance movements in the Mediterranean assessment improve the saved Hybrid's errors on identical settled outcomes. It uses only matured prior errors and reports the two starting-price groups separately. Treat a small or missing overlap as insufficient evidence to purchase or change the forecast.
