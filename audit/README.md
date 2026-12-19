# FuelB independent audit utilities

This directory is an offline snapshot analysis. Its base is commit `1686276fa2618b8db0342ea7fe03e1dacab1e5aa`. Study design was recorded in `8dc5f8d`. No application, publication code, artifact, configuration or ledger is modified. Use a full clone with the original history, an isolated environment and fresh output directories outside the checkout. Git history matters for cross-checking publication.

## Reproduce the public part

Use Linux, Git, Node and Python 3.13. The replay used 3.13.5 and the versions below. Do not use Python optimization flags. This is a diagnostic environment with no authority to issue. Fetching missing public release assets requires network access. Preserve the cache for future runs if GitHub rotates releases. Artifacts are loaded only from the trusted, pinned checkout.

```bash
set -euo pipefail
uv venv --python 3.13 ../audit-env
source ../audit-env/bin/activate
uv pip install beautifulsoup4==4.15.0 catboost==1.2.10 httpx==0.29.0 joblib==1.6.0 lightgbm==4.7.0 numpy==2.5.5 pandas==3.1.2 pypdf==6.21.4 scikit-learn==1.9.1 scipy==1.18.1 statsmodels==0.15.0 streamlit==1.68.0 tzdata==2026.6 pytest==9.2.0 openpyxl==3.1.5 xlrd==2.0.2
export PYTHONPATH="$PWD/src:$PWD:$PWD/audit" OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1
cache="$PWD/../audit-cache"
out="$PWD/../audit-public"
mkdir -p "$out"
python audit/restore.py "$cache"
for script in history publication_check parity protocol_check experiment; do
    python "audit/$script.py" "$cache" "$out"
done
cmp audit/align_protocol.patch "$out/align_protocol.patch"
git apply --check "$out/align_protocol.patch"
python audit/score.py "$out"
python audit/controls.py "$out"
python -m pytest -p no:cacheprovider -q audit/test_audit.py Tests/fuel/test_live_forecasting.py Tests/fuel/test_scorecard.py Tests/fuel/test_shadow.py Tests/fuel/test_decision_tracking.py research/prospective_shadow/test_prospective.py research/official_shadow/test_authority.py
node --test Tests/widget/FuelB95.test.cjs
```

## Reading the output

* Start with public_history.csv for the original issue records and first.csv for the leading next-decision diagnostic. Use the book, ID and snapshot together. Only the main book is in public_history.csv. The public competition is in history.csv.
* Keep abstentions and overlapping observations for audit. A target price can be filled retrospectively for diagnostics even if an issue fails the timely cut. No case is certified. The real public matches and all supersessions are in public_evaluations.csv and public_attempts.csv.
* The first-issue scope uses the first eligible record per target. Decision horizons count observed updates. Calendar outcomes are end-of-day proxies when witnessed by a later observation. Do not promote on these labels.
* Compare like horizons, populations and clocks in prospective.csv, leaderboard.csv and frozen_comparison.csv. Experiments are counterfactuals. An issued-input replay can reuse a real input set without being an original forecast.
* The patch file is a review artifact. protocol_check.py exercises it in memory and asserts continued withholding. No deployment or auto-application is included. controls.py detects incomplete model grids and checks publication before the recorded target date.
* The runner in score.py can also accept an owner-provided private_history.csv in the output directory. Use a clean directory for the public analysis. Do not publish mixed results.

The independent controls do not modify the existing validation or promotion requirements.
