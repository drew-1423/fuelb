# FuelB cloud shadow competition

The GitHub Actions workflow runs separately from the public forecast. It checks after successful FuelB refreshes and hourly as a recovery path. The original seal and all earlier issuance batches remain available as the historical protocol. The versioned next-decision protocol uses the current pinned Hybrid artifact, the sealed Ridge coefficients, no-change persistence, one repeated change, and horizon-scaled last change. Each snapshot can produce one atomically recorded batch. See the [PR 3 protocol and audit](../../docs/pr3_prospective_evaluation_review.md).

Each changed ledger is published as a separately named `fuel-shadow-*` GitHub Release with a checksum manifest and scorecard. The previous release remains intact. The workflow restores the last published shadow release and verifies its archive, ledger, original seal and first batch. The dashboard reads a different release namespace and pointer.

## Official decision review

Use the decision and coverage templates. Preserve the original government PDF and the source evidence for both publication and effective clocks. Use an exact timezone offset and the official decision number. One decision counts once. A missing clock or a gap in the official sequence keeps the case pending.

Put documents approved for public storage under `research/prospective_shadow/reviews/<case>/` on main. Each decision manifest is named `decision-<id>.json` and refers to files in that folder. Use `coverage.json` for a named review of complete official coverage. Run the workflow manually with that folder's name. The import and ledger scoring take place on GitHub. This repository and its release assets are public. Use only public government source material and an appropriate reviewer identifier.

## Review rules

Begin a review after 20 certified distinct outcomes and target 50 for a substantive comparison. The original sealed evaluation retains its 5% paired MAE rule, fiscal-regime guard and its other review criteria. The versioned scorecard compares common origins and reports issuance and abstention coverage separately. Review considers distinct outcomes, paired sample size, serial dependence and uncertainty. The workflow only records research evidence.

[Workflow](https://github.com/drew-1423/fuelb/actions/workflows/shadow-competition.yml) · [GitHub Releases](https://github.com/drew-1423/fuelb/releases)
