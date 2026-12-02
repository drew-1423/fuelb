"""Collect CommodityScope on a private GitHub-hosted runner."""
import argparse
import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from email.utils import parsedate_to_datetime
import http.client
from io import StringIO
import json
import os
from pathlib import Path
import re
import socket
import sys
import time
from urllib.error import URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from journal import Failure, GitCheckpoint, Journal, digest, git

HOST = "commodityscope.com"
SOURCE = "https://commodityscope.com/"
SERIES = ("CS-MED-MOG10", "CS-MED-MOG10-CIF")
UNITS = {"usd/mt", "usd/t", "usd/tonne", "usd/metric tonne", "usd/metric ton"}
WINDOW = timedelta(hours=24, minutes=2)
BUDGET = 40
ATTEMPTS = 3
LIMIT = 256 * 1024
CSV_LIMIT = 4 * 1024 * 1024
DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
PRICE = re.compile(r"\+?\d+(?:\.\d+)?(?:[eE][+-]?\d{1,3})?")


def now():
    return datetime.now(timezone.utc)


def clock(value):
    return datetime.fromisoformat(value)


def provider_path(series):
    return f"/desk/api/feed/{series}"


def stamp(event, at, **data):
    return dict(kind=event, at=at.isoformat(), **data)


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Failure("duplicate_json_key")
        result[key] = value
    return result


def reject_constant(_):
    raise Failure("nonfinite_json_number")


def decode(raw):
    return json.loads(raw, parse_float=Decimal, object_pairs_hook=unique_keys,
                      parse_constant=reject_constant)


def has_credential(payload, key):
    if isinstance(payload, str):
        return key in payload
    if isinstance(payload, dict):
        return any(key in field or has_credential(value, key) for field, value in payload.items())
    if isinstance(payload, list):
        return any(has_credential(value, key) for value in payload)
    return False


def get(item, path):
    try:
        for key in path:
            if not isinstance(item, dict):
                raise Failure("unexpected_response_schema")
            item = item[key]
    except KeyError:
        raise Failure("unexpected_response_schema") from None
    return item


def load_mapping(path):
    mapping = json.loads(path.read_bytes())
    fields = {"series", "unit", "observations", "date", "price"}
    if (not isinstance(mapping, dict) or set(mapping) != fields
            or any(not isinstance(parts, list) or not 1 <= len(parts) <= 8
                   or any(not isinstance(part, str) or not part for part in parts)
                   for parts in mapping.values())):
        raise Failure("invalid_schema_mapping")
    return mapping


def normalize(series, day, price, today):
    if (series not in SERIES or not isinstance(day, str) or not DATE.fullmatch(day)
            or not date(1900, 1, 1) <= date.fromisoformat(day) <= today):
        raise Failure("invalid_observation_identity_or_date")
    if price is None or price == "":
        return [series, day, None]
    if isinstance(price, bool) or not isinstance(price, (Decimal, int, str)):
        raise Failure("invalid_price")
    value = str(price)
    if len(value) > 48 or not PRICE.fullmatch(value):
        raise Failure("invalid_price")
    amount = Decimal(value)
    if not amount.is_finite() or amount <= 0 or not -12 <= amount.adjusted() <= 12:
        raise Failure("invalid_price")
    value = format(amount, "f")
    return [series, day, value.rstrip("0").rstrip(".") if "." in value else value]


def normalize_rows(rows):
    unique = {}
    duplicates = 0
    for series, day, price in rows:
        key = (series, day)
        if key in unique:
            if unique[key] != price:
                raise Failure("conflicting_duplicate_date")
            duplicates += 1
        unique[key] = price
    if not unique or all(price is None for price in unique.values()):
        raise Failure("no_assessed_prices")
    return [[*key, price] for key, price in sorted(unique.items())], duplicates


def api_rows(payload, series, mapping, today):
    unit = get(payload, mapping["unit"])
    if (get(payload, mapping["series"]) != series or not isinstance(unit, str)
            or unit.strip().casefold() not in UNITS):
        raise Failure("unexpected_series_or_unit")
    rows = get(payload, mapping["observations"])
    if not isinstance(rows, list) or not 1 <= len(rows) <= 45:
        raise Failure("invalid_observation_window")
    return normalize_rows(
        normalize(series, get(row, mapping["date"]), get(row, mapping["price"]), today)
        for row in rows
    )


def csv_rows(raw, today):
    reader = csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if reader.fieldnames != ["series", "unit", "date", "price"]:
        raise Failure("unexpected_csv_headers")

    def rows():
        for row in reader:
            if None in row or None in row.values() or row["unit"].strip().casefold() not in UNITS:
                raise Failure("malformed_csv_row")
            yield normalize(row["series"], row["date"], row["price"], today)

    return normalize_rows(rows())


class History:
    def __init__(self, events):
        self.first_seen = {}
        self.current = {}
        self.api_dates = set()
        self.revisions = []
        for event in events:
            if event["kind"] in {"api", "csv"}:
                self.apply(event)

    def apply(self, event):
        for series, day, price in event["rows"]:
            if price is None:
                continue
            key = (series, day)
            self.first_seen.setdefault(key, event["at"])
            if event["kind"] == "csv" and key in self.api_dates:
                continue
            if key in self.current and self.current[key] != price:
                self.revisions.append({
                    "series": series, "date": day, "previous": self.current[key], "price": price,
                    "seen_at": event["at"], "evidence_sha256": event["evidence_sha256"],
                })
            self.current[key] = price
            if event["kind"] == "api":
                self.api_dates.add(key)

    def coverage(self):
        result = {}
        for series in SERIES:
            days = sorted(day for code, day in self.current if code == series)
            result[series] = {
                "count": len(days), "earliest": days[0] if days else None,
                "latest": days[-1] if days else None,
                "revisions": sum(revision["series"] == series for revision in self.revisions),
            }
        return result


def gaps(series, rows, history):
    """Weekday candidates only. Holidays and publication calendars are unconfirmed."""
    dates = {date.fromisoformat(day) for code, day, _ in rows if code == series}
    if not dates:
        return []
    first, last = min(dates), max(dates)
    known = {date.fromisoformat(day) for code, day in history.current if code == series}
    known.update(date.fromisoformat(day) for code, day, value in rows if code == series and value is not None)
    missing = []
    # A disconnected prior window is recorded separately, without filling it.
    for offset in range(min((last - first).days + 1, 120)):
        day = first + timedelta(days=offset)
        if day.weekday() < 5 and day not in known:
            missing.append(day.isoformat())
    return missing


def wait_until(header, at):
    try:
        if header and re.fullmatch(r"\d{1,9}", header.strip()):
            return at + timedelta(seconds=max(60, int(header)))
        if header:
            when = parsedate_to_datetime(header)
            if when.tzinfo is not None:
                return max(when, at + timedelta(minutes=1))
    except (ValueError, TypeError, OverflowError):
        pass
    return at + WINDOW


def request(series, key):
    connection = http.client.HTTPSConnection(HOST, timeout=10)
    try:
        connection.request("GET", provider_path(series), headers={
            "X-Api-Key": key, "Accept": "application/json", "Accept-Encoding": "identity",
        })
        response = connection.getresponse()
        if response.status != 200:
            return response.status, response.getheader("Retry-After"), None
        raw = response.read(LIMIT + 1)
        if len(raw) > LIMIT:
            raise Failure("response_size_limit")
        if key.encode() in raw:
            raise Failure("credential_in_response")
        return response.status, None, raw
    finally:
        connection.close()


def reserve(journal, series, at):
    cooldowns = [clock(event["until"]) for event in journal.events if event["kind"] == "rate_limit"]
    if cooldowns and at < max(cooldowns):
        raise Failure("provider_cooldown_active")
    attempts = [clock(event["at"]) for event in journal.events if event["kind"] == "reserve"]
    if attempts and at < max(attempts):
        raise Failure("request_clock_regressed")
    if sum(value > at - WINDOW for value in attempts) >= BUDGET:
        raise Failure("rolling_request_budget_exhausted")
    journal.append(stamp("reserve", at, series=series))
    return journal.tip


def ingest(journal, kind, raw, rows, duplicates, at, **extra):
    history = History(journal.events)
    series = extra.get("series")
    if series:
        old = set(day for code, day in history.current if code == series)
        incoming = {day for _, day, value in rows if value is not None}
        extra["window_disconnected"] = bool(old and incoming and min(incoming) > max(old))
        extra["weekday_gap_candidates"] = gaps(series, rows, history)
    journal.append(stamp(kind, at, rows=rows, duplicate_rows=duplicates,
                         explicit_missing=sum(row[2] is None for row in rows), **extra), raw)


def collect(journal, key, mapping, revision, *, send=request, current_time=now, sleep=time.sleep):
    errors = []
    for series in SERIES:
        for attempt in range(ATTEMPTS):
            reservation = reserve(journal, series, current_time())
            if current_time() > clock(journal.events[-1]["at"]) + timedelta(minutes=2):
                raise Failure("reservation_expired_before_request")
            context = dict(series=series, source=SOURCE, endpoint=provider_path(series),
                           reservation=reservation, code_revision=revision)
            raw = None
            try:
                status, retry_after, raw = send(series, key)
            except (socket.timeout, OSError, http.client.HTTPException):
                status, retry_after = 0, None
            except Failure as exc:
                journal.append(stamp("failed", current_time(), reason=str(exc), **context))
                errors.append(str(exc))
                break
            at = current_time()
            if status in {401, 403}:
                journal.append(stamp("failed", at, reason="authentication_rejected",
                                     status=status, **context))
                raise Failure("authentication_rejected")
            if status == 429 or (status == 503 and retry_after):
                journal.append(stamp("rate_limit", at, until=wait_until(retry_after, at).isoformat(),
                                     status=status, **context))
                raise Failure("provider_rate_limited")
            if status != 200:
                journal.append(stamp("failed", at, reason="http_or_transport",
                                     status=status, **context))
                if (status in {0, 408} or 500 <= status <= 599) and attempt + 1 < ATTEMPTS:
                    sleep(2 ** attempt)
                    continue
                errors.append("http_or_transport")
                break
            try:
                payload = decode(raw)
                if has_credential(payload, key):
                    raise Failure("credential_in_response")
                if mapping is not None:
                    rows, duplicates = api_rows(payload, series, mapping, at.date())
            except (Failure, ValueError, TypeError, ArithmeticError, RecursionError):
                journal.append(stamp("failed", at, reason="payload_validation_failed",
                                     rejected_body_sha256=digest(raw), **context))
                errors.append("payload_validation_failed")
                break
            if mapping is None:
                # Probe retains the original successful JSON privately for field mapping.
                journal.append(stamp("probe", at, **context), raw)
            else:
                ingest(journal, "api", raw, rows, duplicates, at, **context)
            break
    if errors:
        raise Failure(errors[0])


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def verify_private(root):
    repository = os.environ.get("GITHUB_REPOSITORY", "")
    branch = os.environ.get("GITHUB_REF", "").removeprefix("refs/heads/")
    token = os.environ.get("GH_TOKEN")
    if (not token or os.environ.get("GITHUB_ACTIONS") != "true"
            or os.environ.get("GITHUB_SERVER_URL") != "https://github.com"
            or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository)
            or repository.casefold() == "drew-1423/fuelb"):
        raise Failure("private_runner_required")
    opener = build_opener(ProxyHandler({}), NoRedirect())
    req = Request(f"https://api.github.com/repos/{repository}", headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
        "User-Agent": "fuelb-private-commodityscope",
    })
    with opener.open(req, timeout=10) as response:
        meta = json.loads(response.read(LIMIT))
    origin = git("remote", "get-url", "--push", "origin", root=root).decode().strip()
    if (meta.get("private") is not True or meta.get("visibility") != "private"
            or meta.get("full_name") != repository or meta.get("default_branch") != branch
            or os.environ.get("GITHUB_REF") != f"refs/heads/{branch}"
            or origin not in {f"https://github.com/{repository}", f"https://github.com/{repository}.git"}):
        raise Failure("private_repository_check_failed")
    return branch


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("init", "probe", "collect", "import", "coverage"))
    mode = parser.parse_args().mode
    key = os.environ.pop("COMMODITYSCOPE_API_KEY", "")
    try:
        root = Path.cwd()
        branch = verify_private(root)
        checkpoint = GitCheckpoint(root, branch)
        journal = Journal(root, checkpoint.publish)
        checkpoint.check_anchor(journal)
        if mode == "init":
            if journal.tip is not None:
                raise Failure("checkpoint_already_initialized")
            journal.append({"kind": "genesis", "format": 1})
            return 0
        if journal.tip is None:
            raise Failure("checkpoint_initialization_required")
        if mode == "coverage":
            print(json.dumps(History(journal.events).coverage(), sort_keys=True))
            return 0
        revision = git("rev-parse", "HEAD", root=root).decode().strip()
        if mode == "import":
            with (root / "incoming/history.csv").open("rb") as incoming:
                raw = incoming.read(CSV_LIMIT + 1)
            if len(raw) > CSV_LIMIT:
                raise Failure("csv_size_limit")
            checksum = digest(raw)
            if not any(event["kind"] == "csv" and event["evidence_sha256"] == checksum
                       for event in journal.events):
                at = now()
                rows, duplicates = csv_rows(raw, at.date())
                ingest(journal, "csv", raw, rows, duplicates, at, source=SOURCE, code_revision=revision)
            return 0
        if not key or not key.isascii() or not key.isprintable():
            raise Failure("missing_or_invalid_api_key")
        mapping = load_mapping(root / "schema.json") if mode == "collect" else None
        collect(journal, key, mapping, revision)
        print("CommodityScope request and private checkpoint completed.")
        return 0
    except Failure as exc:
        print(str(exc), file=sys.stderr)
    except (OSError, ValueError, KeyError, TypeError, ArithmeticError, csv.Error,
            URLError, RecursionError, TimeoutError):
        print("private_operation_failed", file=sys.stderr)
    except Exception:
        print("unexpected_private_operation_failure", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
