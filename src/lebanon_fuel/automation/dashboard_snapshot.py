"""Read-only dashboard publication discovery and atomic snapshot caching."""
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import re
import shutil
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from . import publication

REPOSITORY = "drew-1423/fuelb"
PUBLIC_SUMMARY = "https://drew-1423.github.io/fuelb/"
REPORTS = (
    publication.WIDGET,
    Path("reports/operations/current_forecast_check.json"),
    Path("reports/operations/latest_run.json"),
    Path("reports/operations/monitoring.json"),
    Path("reports/data_quality.json"),
    Path("reports/model_validation/production_selection.json"),
    Path("reports/gap_candidates.csv"),
    Path("reports/cross_source_missing_dates.csv"),
    Path("reports/market_reported_missing.csv"),
    Path("reports/market_suspicious_changes.csv"),
)
FORECAST_CHECK = Path("reports/operations/current_forecast_check.json")
LATEST_RUN = Path("reports/operations/latest_run.json")
OPTIONAL_REPORTS = (Path("data/exports/options_chain_latest.json"),)
META = "dashboard-snapshot.json"
LIMIT = 2 * 1024 * 1024


def _get(url, limit=LIMIT):
    request = Request(url, headers={"Accept": "application/json", "User-Agent": "fuelb-dashboard"})
    with urlopen(request, timeout=3) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Dashboard publication response exceeds size limit")
    return data


def publication_record(content, revision=None):
    manifest = json.loads(content)
    publication.validate_manifest(manifest)
    if manifest["repository"] != REPOSITORY or datetime.fromisoformat(manifest["created_at"]).utcoffset() is None:
        raise ValueError("Unexpected dashboard publication identity")
    return dict(tag=manifest["tag"], created_at=manifest["created_at"], identity=sha256(content).hexdigest(),
                revision=revision, manifest=manifest)


def pinned_url(revision, path):
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("Dashboard publication requires an immutable Git commit")
    return f"https://raw.githubusercontent.com/{REPOSITORY}/{revision}/{path.as_posix()}"


def canonical_publication():
    ref = json.loads(_get(f"https://api.github.com/repos/{REPOSITORY}/git/ref/heads/main", 16384))
    revision = ref["object"]["sha"]
    pointer = pinned_url(revision, publication.POINTER)
    history = json.loads(_get(f"https://api.github.com/repos/{REPOSITORY}/commits?"
                              f"sha={revision}&path={publication.POINTER.as_posix()}&per_page=1"))
    publication_revision = history[0]["sha"]
    published = _get(pinned_url(publication_revision, publication.POINTER), 100000)
    if publication_revision != revision and _get(pointer, 100000) != published:
        raise ValueError("Publication commit and current pointer disagree")
    return publication_record(published, publication_revision)


def repository_publication(root):
    return publication_record((root / publication.POINTER).read_bytes())


def cache_dir(root):
    return root / "data/cache/dashboard-snapshots"


def verified_widget(path, record):
    raw = path.read_bytes()
    if sha256(raw).hexdigest() != record["manifest"]["widget_sha256"]:
        raise ValueError("Dashboard summary checksum mismatch")
    price, forecast, issued = json.loads(raw)
    if (any(value is not None and (type(value) is not int or not 0 < value < 2**53) for value in (price, forecast))
            or (price is None and forecast is not None)
            or type(issued) is not int or not 0 <= issued < 2**53):
        raise ValueError("Dashboard summary values are invalid")
    return price, forecast, issued


def verified_anchor(folder, record):
    price, forecast, issued = verified_widget(folder / publication.WIDGET, record)
    inputs = json.loads((folder / FORECAST_CHECK).read_bytes())
    origin = datetime.fromisoformat(inputs["origin"])
    anchor = inputs.get("anchor") or {}
    original = anchor.get("price_lbp_20l")
    if (origin.utcoffset() is None or issued != round(origin.timestamp())
            or price != (round(original) if original is not None else None)):
        raise ValueError("Published price summary and forecast check disagree")
    if forecast is not None and not any(
        row.get("horizon") == "decision_1" and row.get("status") == "issued"
        and row.get("base_price") == original and row.get("predicted_price") is not None
        and round(row["predicted_price"]) == forecast for row in inputs.get("forecasts", [])
    ):
        raise ValueError("Published forecast summary and forecast check disagree")
    return price, issued, anchor


def restore(root, record):
    """Install databases and matching Git reports together, each on the same release."""

    def build(stage):
        for name in (*REPORTS, *OPTIONAL_REPORTS):
            dest = stage / name
            dest.parent.mkdir(parents=True, exist_ok=True)
            try:
                if record["revision"]:
                    dest.write_bytes(_get(pinned_url(record["revision"], name)))
                else:
                    shutil.copyfile(root / name, dest)
            except (HTTPError, FileNotFoundError) as exc:
                if name not in OPTIONAL_REPORTS or (isinstance(exc, HTTPError) and exc.code != 404):
                    raise
                continue
            if name.suffix == ".json":
                value = json.loads(dest.read_bytes())
                if name != publication.WIDGET and not isinstance(value, dict):
                    raise ValueError(f"Expected an object in {name}")
        verified_anchor(stage, record)
        check = json.loads((stage / FORECAST_CHECK).read_bytes())
        run = json.loads((stage / LATEST_RUN).read_bytes())
        forecast_check = next((step for step in run["steps"] if step["name"] == "refresh_forecast_decision"), {})
        if forecast_check.get("status") != "success" or forecast_check.get("result") != check:
            raise ValueError("Published forecast check and refresh cycle disagree")
        if record["revision"] is None and repository_publication(root)["identity"] != record["identity"]:
            raise ValueError("Bundled publication changed during restoration")
        publication.hydrate(record["manifest"], stage, database_only=True)
        paths = (*publication.DATABASES, *REPORTS,
                 *(name for name in OPTIONAL_REPORTS if (stage / name).is_file()))
        publication.write_json(stage / META, dict(record, files=publication.fingerprints(stage, paths)))

    return publication.install_generation(
        cache_dir(root), record["identity"],
        lambda path: ready(path, record["identity"], revision=record["revision"]), build
    )


def ready(path, identity=None, *, revision=None):
    try:
        record = json.loads((path / META).read_bytes())
        known = (*publication.DATABASES, *REPORTS,
                 *(name for name in OPTIONAL_REPORTS if (path / name).is_file()))
        return (record["identity"] == (identity or path.name)
                and (revision is None or record["revision"] == revision)
                and record["manifest"]["tag"] == record["tag"]
                and record["manifest"]["created_at"] == record["created_at"]
                and record["files"] == publication.fingerprints(path, known))
    except (OSError, ValueError, KeyError, TypeError):
        return False


def previous_snapshot(root, *, before):
    candidates = []
    for path in cache_dir(root).glob("*"):
        if not re.fullmatch(r"[0-9a-f]{64}", path.name) or not ready(path):
            continue
        try:
            record = json.loads((path / META).read_text())
            created = datetime.fromisoformat(record["created_at"])
            if path.name == record["identity"] and created <= datetime.fromisoformat(before):
                candidates.append((created, path, record))
        except (ValueError, OSError, KeyError, TypeError):
            continue
    if candidates:
        _, path, record = max(candidates)
        return path, record
    return None
