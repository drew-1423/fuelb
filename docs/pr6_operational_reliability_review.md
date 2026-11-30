# PR 6 operational reliability and dashboard integrity

This draft is stacked on [PR #46](https://github.com/drew-1423/fuelb/pull/46) at `bec8a9aa869ff23a4fbaffda02d9c015ef0914ef`. Its integration base is `b16f3e7683caa6fbc7b3f25c0dda5196ca190d8e`. PRs #44, #45, and #46 remained drafts during development. The release used for the replay is `fuel-storage-46295824731-1`, published from main at `3134982aab819e9d2621761a3e0a7c05ec223187`. The replay used the issue time of November 29, 2026 at 20:35:49.923429 in Beirut.

## Audit findings

| Finding | Disposition | Evidence and correction |
| --- | --- | --- |
| F014 | Confirmed | The dashboard review cards now identify the testimonials as fictional satire. |
| F015 | Prior correction retained | The dashboard continues to report release hash verification separately from prediction range validation. Its integrity language now names the software and artifact scope. |
| F018 | Confirmed | The static HTML prototype has a persistent sample-data notice and a dashboard link. |
| F024 | Confirmed | A nonempty partial cache reproduced POSIX error 66. Restore now locks cache generation installation, stages and verifies the database and report set, and replaces an incomplete generation only after validation. Successful lookups retain the 120-second cache. Failed work can retry after five seconds on a subsequent visit or rerun. |
| F025 | Confirmed | An offline widget now shows stale saved data explicitly. The widget rejects unusable inputs and older publications. Its projector accepts eligible Tier 1 and Tier 2 next-decision points. Tier 3 scenarios and Tier 4 persistence produce a null widget point. |
| F026 | Confirmed | Default regression fixtures use deterministic local data and reject accidental network requests. The six original captured-PDF and database cases ran in the full suite. Beirut and New York boundary tests use fixed clock fixtures. |
| F027 | Confirmed | The ledger audit opens SQLite read-only. Tests cover an absent ledger and an attempted write through the read-only connection. |
| F029, F030 | Confirmed | Scenario FX assumptions and reference conversions are explicit. The dashboard distinguishes provisional prices, displays aligned change figures and reads mutable reports from the selected snapshot. |
| F031 | Verified as historical provenance | The previously issued release attestation and frozen references are byte-identical to PR #46. A new draft needs its own candidate CI verification. |
| F032 | Confirmed | The deserializer authenticates the exact in-memory bytes against an independently pinned SHA-256 before invoking joblib. The adjacent manifest is an additional consistency check. |
| F033, F034 | Confirmed | Malformed or unavailable review inputs generate monitoring alerts, and privileged refresh uses constant-time passcode comparison with fail-closed behavior. |
| F035 | Confirmed | The scheduled operations view identifies its count as evaluated forecast rows and points to distinct settlements by cohort. The short volatility metric keeps its full explanatory text in a caption. |

## Forecast and data invariants

Two independent code runs used the same published databases, issuance time and eight frozen model bundles. The JSON results were identical across PR #46 and PR 6. Prices also matched the original publication exactly. The archived 30-day change scalar differs from the replay by one floating-point step (about `2.91e-11` LBP). Both code versions replayed the same scalar.

| Horizon | PR #46 replay and PR 6 replay | PR 6 minus PR #46 |
| --- | ---: | ---: |
| Next decision | 2,110,705.6631466867 | 0 |
| Second decision | 2,088,097.6632159322 | 0 |
| Fourth decision | 2,068,200.896809607 | 0 |
| 1 day | 2,145,616.314307533 | 0 |
| 3 days | 2,121,834.006470368 | 0 |
| 7 days | 2,085,429.5845801185 | 0 |
| 14 days | 2,029,075.4183737189 | 0 |
| 30 days | 1,987,536.482046955 | 0 |

Prices are LBP per 20 liters. Target timestamps, tiers, changes and artifact hashes matched across the replays. All eight forecasts withheld intervals and probabilities. Both production-approval controls stayed false.

All 164 tracked model files match PR #46 byte for byte. The 72 joblib pins match the independently read Git blobs. The published `lebanon_fuel.sqlite`, `forecast_ledger.sqlite` and `operations.sqlite` matched their release SHA-256 checksums before and after read-only SQLite integrity and foreign-key checks. The ledger hash chain passed across 45,659 forecasts and 44,982 evaluations, with 62 legacy signed-zero matches.

The dashboard preflight matched the widget to the price and archived next-decision issue. Both versions produced `[2158000,2110706,1795977350]`. The SHA-256 of those compact bytes matched the publication manifest. The widget and the publication workflow still use six-hour scheduling. The widget keeps the three-number-or-null array shape.

## Verification

Run these commands from the checkout with the repository dependencies installed. The published-fixture suite expects the checksum-pinned databases and captured PDFs restored locally. The separate offline command exercises checked-in and generated fixtures.

```sh
GITHUB_ACTIONS=true FUELB_TEST_PUBLISHED_SNAPSHOT=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 \
  python -m pytest -q Tests/fuel research/prospective_shadow/test_competition.py \
  research/prospective_shadow/test_prospective.py
OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 python -m pytest -q -m 'not published_snapshot' \
  Tests/fuel research/prospective_shadow/test_competition.py research/prospective_shadow/test_prospective.py
node --test Tests/widget/FuelB95.test.cjs
git diff --check
```

**Results**

- Published-fixture Python suite passed 464 tests in 71.56 seconds.
- Offline Python suite passed 458 tests in 29.81 seconds. Six captured-evidence tests ran in the published-fixture suite.
- Scriptable JavaScript suite passed all five tests. `pip check` and `git diff --check` passed.
- A fresh source-only checkout passed the same 458 offline tests in 27.63 seconds.
- GitHub exposed an API compatibility issue in the first draft. Shadow verification uses a separately sealed runtime at `bbe98df146995b0315380289c81671460708ea61`. The verifier uses that runtime’s original ledger constructor on its private copy. Three competition tests, the sealed-seed integrity check, and three prospective tests passed with the pinned runtime and dependencies.
- The widget tests emulated Scriptable. A physical iPhone refresh remains untested.

## Recovery and remaining limits

- A failed publication leaves the previous Git pointer available. A candidate release remains identified as a prerelease with its workflow reference for investigation. Only the canonical Git pointer determines the published generation.
- To retry after a dashboard cache failure, rerun the dashboard after the retry cooldown. It keeps a verified fallback generation with age and freshness disclosed. On first run or if no usable cache exists, it can show the verified bundled summary while it restores the database.
- A warm restore reuses the installed database without network asset requests. Cold restores fetch more report files to avoid mixing dates. The measurements below represent local transport simulation using a real published database archive. They exclude live GitHub latency and manifest discovery.
- Release and cache retention still need a separately approved policy. The widget stays within the legacy schema and refers users to the dashboard for source verification. The forecast skill and data-vintage limitations from PRs #44, #45, and #46 still apply.
- Before merge, close this draft or switch the review checkout to the pinned PR #46 parent to roll back. If approved and deployed later, revert the merged PR 6 change on a new branch, rerun verification, and redeploy through the normal approved process. Keep all historical releases, attestations and ledger rows. Leave the canonical pointer in place unless a separate data incident requires a verified pointer rollback.

| Restore measurement | PR #46 | PR 6 |
| --- | ---: | ---: |
| Cold restore, seconds | 1.451 | 1.989 |
| Warm restore, milliseconds | 0.178 | 0.369 |
| Installed snapshot, bytes | 251,545,557 | 251,679,728 |
| Peak process RSS, bytes | 190,447,616 | 191,692,800 |
| Successful cold asset transfers | 6 | 11 |
| Cold asset bytes | 54,862,660 | 54,994,563 |
| Warm asset transfers | 0 | 0 |
| Repair of nonempty partial cache | Failed with error 66 | Restored |
