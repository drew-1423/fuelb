# PR 3 prospective evaluation review

## Pinned integration baseline

| Input | Commit |
|---|---|
| Common parent on main | `c07401f585aea44ea23d52f3ab9dbc0e3ef13550` |
| PR #44, governance | `27a965de8dd4ba86335f0c89697250481a3b0125` |
| PR #45, data integrity | `b0c585a7ff6aeac59cb3ae80f23cb20faceac6bf` |
| Isolated two-parent integration | `b16f3e7683caa6fbc7b3f25c0dda5196ca190d8e` |
| PR 3 review base | `codex/pr3-integrated-baseline` |

Both prerequisites were unmerged drafts at the time of the pin. The user approved the above combination for evaluation development. Git reported zero conflicting paths. The eight overlapping files were merged and validated together. In `validation/live_score.py`, comparison rows retained PR #44’s separate official and supplier evidence classes, counts and dates. Both decision and calendar entry deadlines retained PR #45’s Beirut wall-clock handling. PR 3 is a separate commit on top of that integration.

## Finding verdicts

| Finding | Independent verdict and correction |
|---|---|
| F006 | Confirmed the same 2,074,000 LBP/20 L repeat-one-change price across all eight frozen live horizons. `forecasting/models.py::Model.predict` applied a different factor to the development benchmark. `validation/scorecard.py::benchmark_prices` defines three models for future scoring. `validation/live_score.py::issuance_protocol` preserves the v3 definitions and freezes v4 prices, inputs and version at issuance. |
| F020, F035 | Confirmed distinct selectors and denominators. `validation/scorecard.py::load_scorecard` uses a complete batch and latest clock-proven official match in each starting-price cohort. `decision_tracking.py::_matched` and `calibration` use separate historical and nonoverlapping calibration rows. V3 selects the first eligible numerical Hybrid issuance per key before matching. The original shadow trial requires a reviewed sequence and deduplicates official decision numbers. V4 uses the first complete eligible issuance including abstentions, and `research/prospective_shadow/prospective.py::scorecard` applies that next-decision rule to five simultaneous predictions on its own certified starting-price cohort. Dashboard labels identify protocol, sample, model, horizon and period. |
| F021 | Reproduced the early-morning supplier rejection. A later capture cannot establish the prevailing price at the earlier endpoint. `validation/provisional.py::select_target` and `validate` retain the exact deadline. Version 4 records it explicitly and rejects disagreement with the original endpoint. Certified government settlement uses proven publication and effective clocks, with later acquisition of the source document recorded as review evidence. |
| F007 | Confirmed the ensemble withheld a numerical result when a weighted constituent or finite point was missing. The historical matched-denominator coverage and saved-bundle availability describe different quantities. `forecasting/pipeline.py::forecast` now records an issuance or abstention for each attempted ensemble development origin. Future development runs export both the attempt rows and their coverage summary. The ensemble weights, component forecasts and missing-input behavior are preserved. |
| L001, L002 | Verified the published ledgers and exact snapshot database hashes. Independent prospective strength remains limited by missing historical vintages and certified official decisions. Existing retrospective labels and provisional supplier agreements provide separate evidence. |

## Canonical prospective rules

- The live v4 protocol applies only to new rows from 30 November 2026 at 00:00 Beirut time. It records all eight horizons. Decision horizons target the 1st, 2nd and 4th distinct provable official announcements after issuance. Calendar horizons target the prevailing price at the original Beirut wall-clock time 1, 3, 7, 14 or 30 calendar days after the origin, with the existing DST resolution. Certified calendar settlement requires both publication and effectiveness by the endpoint and a complete reviewed sequence through the endpoint. Provisional settlement requires both agreeing suppliers to have been captured on the endpoint date by that exact cutoff and the existing later witness. The expiry display never extends the target.
- Decision entry closes at the exclusive Beirut midnight after the day following the starting-price date. Calendar entry closes at noon Beirut on the issuance date. The earliest complete ledger insertion before entry closes owns the key, including when Hybrid abstains. A later refresh does not displace it. Within a horizon, one official decision identity contributes at most one observation, even when several recorded rows or calendar endpoints refer to it. Provisional outcomes use their own supplier identity and their own metrics.
- Benchmark prices use the same eligible anchor and adjacent recorded price as of issuance. No-change equals the anchor. Repeat-one-change adds the most recent signed change once. Horizon-scaled adds that change times the decision count or times calendar days divided by the median eligible update interval, floored at one day. Missing required inputs and nonpositive computed prices produce explicit abstentions. The two momentum benchmarks are numerically identical for `decision_1`.
- The existing shadow workflow now has a versioned five-model next-decision batch. It verifies the active Hybrid artifact against the original seal and reuses the sealed Ridge coefficients. The batch records one input cutoff, anchor, storage capture, feature snapshot and the artifacts, benchmark identities, implementation hashes and environment for all models. A storage-tag retry returns the original IDs atomically. The earliest pre-deadline batch for each anchor date owns its scoring opportunity and each certified decision number is counted once across the cohort. The first certified run–decision assignment is recorded in the append-only ledger. Matching requires preserved government evidence, a certified starting price consistent with the frozen anchor and reviewed complete coverage. Conflicting editions block scoring. Equivalent editions do not add evaluations. The legacy seal, proof files and immutable ledger rows are retained.
- MAE, RMSE, median absolute error and signed bias use LBP/20 L. Direction uses a 3,000 LBP deadband relative to the fixed anchor. Issuance coverage uses all preselected attempts, including abstentions and unsettled targets. Shadow also reports availability across every captured batch, including repeated anchors, missed entry deadlines and missing anchors. Settled accuracy uses the distinct population appropriate to the evidence class. Comparisons use paired absolute losses on the exact same origins. Relative MAE improvement is withheld when persistence MAE is zero. The all-model common sample is shown separately.
- Review settlement quality at 20 distinct certified outcomes. Target 50 distinct certified outcomes and at least 50 all-model common outcomes in the frozen cohort for substantive review. The Ridge–Hybrid comparison carries the original 4- and 8-decision block sensitivity analysis. Review time dependence, interval width, coverage differences and the number of genuinely distinct paired targets. These milestones do not give approval or establish power for a specified effect size.

## Before and after evidence

The baseline origin was 29 November 2026 at 08:49:33 Beirut. Point prices are rounded here to the nearest LBP. Exact prices, signed changes, tiers, endpoints, all artifact hashes and the v3 scorecard replay matched byte for byte on the same local database copy after PR 3. The 164 tracked model files and original shadow seal are unchanged.

| Horizon | Integrated baseline | PR 3 | Hybrid SHA-256 prefix |
|---|---:|---:|---|
| decision_1 | 2,110,706 | 2,110,706 | `fbd34b3d4dad` |
| decision_2 | 2,088,098 | 2,088,098 | `b50640d13af8` |
| decision_4 | 2,068,201 | 2,068,201 | `b4f2d76bb9c2` |
| day_1 | 2,145,616 | 2,145,616 | `34aaede583a9` |
| day_3 | 2,121,834 | 2,121,834 | `d0289ebedc30` |
| day_7 | 2,085,430 | 2,085,430 | `f0afdf92c824` |
| day_14 | 2,029,075 | 2,029,075 | `461e1fe1925f` |
| day_30 | 1,987,536 | 1,987,536 | `a0207757c08a` |

| Source and protocol | Certified official outcomes | Provisional supplier outcomes | Other counts |
|---|---:|---:|---|
| Published forecast ledger, all prospective research | 0 | 3 distinct supplier keys | 48 provisional evaluation rows and 407 unsettled numerical prospective rows |
| Live v3, published storage snapshot | 0 | 0 | 13 selected pending keys across eight horizons |
| Published original shadow trial | 0 | 0 | 3 batches and 9 unsettled numerical forecasts |
| Versioned competition, isolated issuance on published inputs | 0 | 0 | One complete batch of five forecasts. Identical retry IDs. Its decision entry deadline had passed. |
| Versioned competition, synthetic reviewed fixture | 1 | 0 | First Hybrid abstention retained. Four issued benchmark/challenger scores, one official decision. A later conflicting edition withheld scoring in the new assessment. |

Published inputs were `fuel-storage-46235063509-1` and `fuel-shadow-46235298330-1`. The first archive’s three databases matched its manifest and passed SQLite integrity checks. The public ledger hash chain contained 45,651 forecasts and 44,976 evaluations including retrospective evidence. The shadow ledger’s nine forecast hashes verified against its checksum-bound archive. The isolated five-model issue produced 2,110,705.66 for Hybrid, 2,158,000 for no-change, 2,074,000 for each last-change definition and 2,116,712.92 for Ridge. This was an issuance and repeatability check on a disposable ledger.

The independent scorecard arithmetic fixture used errors of +5,000 and −10,000 LBP. They give MAE and median absolute error of 7,500 LBP, RMSE of 7,905.694 LBP, bias of −2,500 LBP and two correct direction calls. Persistence MAE on those exact two cases was 15,000 LBP. The paired absolute-loss differences were −5,000 and −10,000 LBP. One additional certified case had a Hybrid abstention, and a separate supplier case did not enter the official metrics.

## Verification

- Initial integration attempt returned 419 passed, one failure and 11 skips due to the frozen design CSV missing from the fresh checkout. `PYTHONPATH=src python -m lebanon_fuel.automation.release prepare-design` restored the exact input with SHA-256 `660426cf6abcf621ae245d1a743d84c0f77056e0bcb094ddca226361df2cc2b1`. The combined baseline then passed **431 tests** with `python -m pytest -q Tests/fuel research/prospective_shadow/test_competition.py`.
- PR 3 regression suite used `python -m pytest -q Tests/fuel research/prospective_shadow/test_competition.py research/prospective_shadow/test_prospective.py` with the exact design and PDF fixtures, local storage mode, and the GitHub Actions test environment flag. The suite passed **447 tests**, including 16 new cases.
- The original GitHub workflow’s pinned runtime passed `python cloud.py --verify-seed` in an isolated copy. The original three rows, package identities and hashes verified. A disposable cloud cycle also restored the published v1 archive, appended one v2 batch and packed both report versions. A separate effective-v4 refresh attached all eight benchmark records while matching the active generator on every numerical output. `git diff --check` and the eight-horizon frozen replay passed.
- The actual evidence is currently too sparse to compare forecasting skill. Current official coverage, first-publication and effectiveness evidence still require reviewed primary records. The longer calendar horizons are more dependent and can reuse the same prevailing official price. Separate review still needs a meaningful paired effect size and dependence assessment.

Production approval is false. PR 3 changes issuance metadata and evaluation infrastructure. Hybrid and Ridge use their original fitted parameters.
