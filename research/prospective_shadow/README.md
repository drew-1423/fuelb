# FuelB cloud shadow competition

The GitHub Actions workflow runs separately from the public forecast. It checks after successful FuelB refreshes and hourly as a recovery path. GitHub-hosted runners use the frozen code, Hybrid artifact, Ridge coefficients and promotion rules from the original seal. The three Mac-issued forecasts retain their original times, inputs and immutable hashes. A new FuelB data snapshot can produce one new batch, recorded atomically. The run never reissues an already recorded batch.

Each changed ledger is published as a separately named `fuel-shadow-*` GitHub Release with a checksum manifest and scorecard. The previous release remains intact. The workflow restores the last published shadow release and verifies its archive, ledger, original seal and first batch. The dashboard reads a different release namespace and pointer.

## Official decision review

Use the decision and coverage templates. Preserve the original government PDF and the source evidence for both publication and effective clocks. Use an exact timezone offset and the official decision number. One decision counts once. A missing clock or a gap in the official sequence keeps the case pending.

Put documents approved for public storage under `research/prospective_shadow/reviews/<case>/` on main. Each decision manifest is named `decision-<id>.json` and refers to files in that folder. Use `coverage.json` for a named review of complete official coverage. Run the workflow manually with that folder's name. The import and ledger scoring take place on GitHub. This repository and its release assets are public. Use only public government source material and an appropriate reviewer identifier.

## Review rules

Begin a review after 20 certified distinct outcomes and target 50 for a substantive comparison. The candidate must clear the original frozen 5% paired MAE improvement threshold against both Hybrid and no-change, and the coverage, bias, direction and fiscal regime gates. The scorecard reports the February 2026 excise regime separately. The workflow records evidence and does not replace the public model.

[Workflow](https://github.com/drew-1423/fuelb/actions/workflows/shadow-competition.yml) · [GitHub Releases](https://github.com/drew-1423/fuelb/releases)
