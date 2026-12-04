# Mediterranean gasoline acquisition and source register

2026-12-01. Cloud research only. The initial data reference was FuelB main at `e8fc6f1ccbedf30e3098073a6a3aebad87f30963`, publication `fuel-storage-46603336580-1`.

## Acquired data

Eurostat Comext `DS-045409` provides monthly declared trade value and net mass for `27101245`, motor spirit of 95 to below 98 RON in the corresponding customs classification. The study uses Italy, Greece, Spain and France as customs reporters and captures imports and exports separately for WORLD and Lebanon. WORLD includes Lebanon. Neither reporter geography nor this tariff code establishes a loading port, 10 ppm sulfur, the product contract, or the price used by Lebanese authorities. The computed unit value is EUR per tonne, equal to 10 times value in euros divided by net mass in 100 kg. The division is FuelB's transformation. Eurostat bears no responsibility for it. [Source dataset](https://ec.europa.eu/eurostat/databrowser/view/ds-045409/legacyMultiFreq/table) · [Product classification](https://ec.europa.eu/eurostat/cache/metadata/en/nrg_prd_simsqu_xk.htm) · [Copyright and statistical reuse](https://ec.europa.eu/eurostat/help/copyright-notice)

The [first cloud acquisition](https://github.com/drew-1423/fuelb/actions/runs/46646015460) captured 720 monthly grid records from January 2023 through September 2026. Of these, 397 had both positive value and mass and 323 lacked at least one operand. Missing months were left missing. The last usable Greek export-to-Lebanon month ended 62 days before the first FuelB capture on December 1. The response's `LAST UPDATE` label describes the dataset vintage. The export leaves original per-observation publication time null. Raw source bytes and the derived records are in the run artifact.

| Reporter/partner/flow | Usable months | First usable month | Latest usable month |
| --- | ---: | --- | --- |
| ES/LB/1 | 0/45 | None | None |
| ES/LB/2 | 2/45 | 2023-08 | 2025-03 |
| ES/WORLD/1 | 45/45 | 2023-01 | 2026-09 |
| ES/WORLD/2 | 45/45 | 2023-01 | 2026-09 |
| FR/LB/1 | 3/45 | 2023-06 | 2023-09 |
| FR/LB/2 | 1/45 | 2025-03 | 2025-03 |
| FR/WORLD/1 | 44/45 | 2023-01 | 2026-08 |
| FR/WORLD/2 | 44/45 | 2023-01 | 2026-08 |
| GR/LB/1 | 0/45 | None | None |
| GR/LB/2 | 45/45 | 2023-01 | 2026-09 |
| GR/WORLD/1 | 17/45 | 2023-01 | 2026-04 |
| GR/WORLD/2 | 45/45 | 2023-01 | 2026-09 |
| IT/LB/1 | 1/45 | 2025-08 | 2025-08 |
| IT/LB/2 | 17/45 | 2023-04 | 2026-06 |
| IT/WORLD/1 | 44/45 | 2023-01 | 2026-08 |
| IT/WORLD/2 | 44/45 | 2023-01 | 2026-08 |

Flow 1 is imports and 2 is exports. The Greek export-to-Lebanon panel is useful for studying historical landed-cost context alongside domestic worksheet evidence. Unit values blend transactions within a month, so a change can reflect shipment mix rather than a same-grade cargo price movement.

FuelB's existing weekly EC collector already holds 204 captured dates per country since 2023. Italy and Greece each have records from 3 January 2005 through 23 November 2026 in the pinned snapshot. The first retained repository capture was 10 November 2026. The workbook measures tax-exclusive consumer prices. The existing NYH gasoline proxy has 973 observed dates since 2023 through 24 November 2026. Both comparisons use retained snapshots with unknown original historical release clocks. [Commission bulletin](https://energy.ec.europa.eu/data-and-analysis/weekly-oil-bulletin_en) · [Commission legal notice](https://commission.europa.eu/legal-notice_en) · [EIA series](https://www.eia.gov/dnav/pet/hist/EER_EPMRU_PF4_Y35NY_DPGD.htm)

## Lebanese retail composition evidence

The first run captured 24 distinct PDF hashes from public discovery and checked official seeds. A PDF hash identifies file bytes, while a retail decision needs separate date and decision-number verification. Multiple URLs for the same bytes share one inventory document. OCR opens at most four pages and marks detected tables as review candidates. The collector preserves first seen and retrieval times and leaves historical publication times unset. Observations from the annexes remain calibration evidence and are ineligible as advance same-decision features. The DGO 2021 and 2022 station archive views were also checked. [Ministry archive](https://www.energyandwater.gov.lb/ar/prices?type=1) · [DGO](https://www.dgo.gov.lb/prices) · [DGO station archive](https://www.dgo.gov.lb/prices-station)

Three manually checked documents illustrate the fields and why dates and product-specific columns matter:

| Printed decision date | Manually reviewed Gasoline 95 evidence | Source |
| --- | --- | --- |
| 2023-02-01 | Decision 53. USD goods figure 759.32 as printed, VAT 11%, retail LBP 1,160,000/20 L. | [Ministry annex, p. 2](https://energyandwater.gov.lb/mediafiles/prices/1-2023-02-01.pdf#page=2) |
| 2023-03-25 | Decision 195. Parallel FX 109,000 LBP/USD, printed USD goods figure 739.53, transport 1,908,000 LBP/kL, station commission 5,450,000 LBP/kL, VAT 11%, retail LBP 1,977,000/20 L. | [Ministry annex, p. 2](https://energyandwater.gov.lb/mediafiles/prices/1-2023-03-25.pdf#page=2) |
| 2024-05-10 | Annex distinguishes product cost, insurance/freight-related components, exchange-rate conversion, road transport, station margin and taxes. FX on the page is 89,700 LBP/USD. | [DGO annex, p. 3](https://en.dgo.gov.lb/upload/4529website%E2%80%8E%E2%81%A8%D8%A3%D8%B3%D8%B9%D8%A7%D8%B1%20%D8%A7%D9%84%D9%85%D8%AD%D8%B1%D9%88%D9%82%D8%A7%D8%AA%20Online%2010-5-2024%E2%81%A9.pdf#page=3) |

Leave uncertain units or OCR numbers unnormalized. A public gasoline delivery tender is evidence of a procurement benchmark and bill-of-lading-based window. The exact current retail averaging window, density, and basis remain unverified. The numerical worksheet examples above do not imply that the printed USD goods figure is a daily Platts assessment. [Procurement specification](https://www.dgo.gov.lb/upload/6626websiteCombi_Diesel_Gasoline95_ToR_Tokhfid.pdf) · [Lebanon Law No. 75, Article 4](https://www.wipo.int/wipolex/en/text/128483)

## Access decisions

| Source | Collection decision | Provenance and authorization |
| --- | --- | --- |
| Eurostat Comext | Collect and retain raw responses plus derived unit values. | Public statistical API, reuse with attribution subject to documented exceptions. [Eurostat terms](https://ec.europa.eu/eurostat/help/copyright-notice) |
| EC Weekly Oil Bulletin | Reuse Italy and Greece from FuelB's existing collector. | EU-owned bulletin content subject to the Commission reuse notice. [Commission legal notice](https://commission.europa.eu/legal-notice_en) |
| Lebanese ministry/DGO | Inventory publicly linked official decisions, capture hashes and short factual metadata. | Respect robots and access responses. Research workflow artifacts contain the inventory rather than raw PDFs. [Official archive](https://www.dgo.gov.lb/prices) |
| Jordan MEMR weekly international 95 | Collection pending rights confirmation. | The national open-data license applies to data published on the open-data platform. Weekly bulletin inclusion and its regional basket were not verified. [Jordan license](https://portal.jordan.gov.jo/OGD-License_en.pdf) · [MEMR contact](https://www.memr.gov.jo/En/Pages/Contact_Us) |
| CommodityScope | Use the provider's API after authorization. | Free key from `desk@commodityscope.com`. Request `CS-MED-MOG10` (FOB) and `CS-MED-MOG10-CIF` (CIF), historical depth, timestamps, revision policy, limits, private cloud storage, and rights for derived outputs. The public specifications flag both assessments as low confidence. [Access terms](https://commodityscope.com/legal) · [FOB](https://commodityscope.com/markets/gasoline-10ppm-mediterranean-fob) · [CIF](https://commodityscope.com/markets/gasoline-10ppm-mediterranean-cif) |
| FIGISC and Platts | No collection pending written rights. | FIGISC claims daily history from 2000, reserves rights, and reproduces Platts CIF Med. If the API history is insufficient, ask `figisc@confcommercio.it` or `segreteria@figisc.it` about research automation, storage, and underlying Platts permission. [FIGISC historical note](https://www.figisc.it/blog/2024/08/13/fondamentali-di-mercato-prezzi-e-fattori-dati-01-01-2000-31-07-2024/) · [Contacts](https://www.figisc.it/sedi-provinciali/) |

## Cloud operation and point-in-time check

The draft workflow validates the handoff without collecting or writing state. Once merged, the Thursday 07:41 UTC schedule on main restores the current verified checkpoint before opening the research database. It uses the same isolated acquisition code and keeps the six-hour production refresh separate.

Durable state lives in ordinary Git under `data/mediterranean-research-v1` plus numbered `fuel-med-state-v1-*` backup tags. The first checkpoint is [generation zero](https://github.com/drew-1423/fuelb/tree/fuel-med-state-v1-00000000), seeded byte-for-byte from the latest valid draft artifact. [Bootstrap run](https://github.com/drew-1423/fuelb/actions/runs/46650038505)

The seed is 1,290,240 bytes, SHA-256 `1f0b921e597cec2e1ba199e4446d4c85caa407af1fd1ca88969e40127e9ede2a`. It contains 1,488 acquisition records, of which 1,440 are Comext sightings. The bootstrap checked every table from the earlier draft against the newer artifact and retained the original first-seen clock, `2026-12-01T12:26:32.096594+00:00`.

A routine run requires a verified Git checkpoint. The checkpoint writer checks SQLite integrity, compares every prior row against the candidate, and pushes the state branch and new backup tag atomically. A missing branch is recovered from the newest backup tag. Missing seed, gaps in tags, branch/tag mismatch, or checksum failure stop the run. If both refs for the same newest generation are externally deleted, restore the last known-good checkpoint from a trusted Git mirror or surviving artifact rather than assuming an older tag is current. The capture and report artifacts remain 90-day diagnostics and job handoff; their expiry leaves the Git checkpoints intact. The state database has a 50 MiB limit and warns at 25 MiB. Raw PDFs and licensed feeds are excluded from the public state. Keep the branch and backup tags when cleaning up Git references.

[Initial decision-1 screen](https://github.com/drew-1423/fuelb/actions/runs/46646015460) compared 98 distinct recorded prospective origins between 2026-11-11 and 2026-12-01 against actual capture clocks. Both existing retail proxy series and NYH had a fresh captured price on all 98 in the availability screen. Comext's first capture occurred after the last origin, so eligible paired Comext coverage was 0/98. MAE, RMSE, bias, improvement and confidence intervals are unset. No target was selected from outcome information.

The earlier PR 4 EU ex-tax gasoline experiment used 31 paired development origins and estimated +0.82% improvement with a 28-day block interval of −0.95% to +1.71%. Repeating the same downstream proxy study offers limited new evidence. The proposed future daily Med ablation freezes an NYH-only baseline and one gasoline-input substitution with identical information cutoffs, anchor, origin, certified target and model specification. Compare MAE, RMSE, bias, coverage and paired block uncertainty versus frozen Hybrid and no-change, subject to PR 4's 5% and independent-evidence criteria. Review settlement at 20 certified outcomes and compare models only when the distinct outcome count and dependence support it. Keep differing Platts-linked sources in the same information family. The Comext monthly benchmark is a separate structural research input.
