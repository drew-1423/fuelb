"""Official decision evidence for a shadow scorer. Never changes the public ledger."""
from contextlib import closing
from datetime import date, datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re
from urllib.parse import urlsplit
import unicodedata

from lebanon_fuel.domain import BEIRUT
from lebanon_fuel.storage.database import Store
from lebanon_fuel.validation.decision_events import clock as event_clock

MANIFEST_VERSION = 1
MAX_EVIDENCE = 20 * 1024 * 1024
GOVERNMENT = {"energyandwater.gov.lb", "www.energyandwater.gov.lb",
              "dgo.gov.lb", "en.dgo.gov.lb", "www.dgo.gov.lb",
              "pcm.gov.lb", "www.pcm.gov.lb", "nna-leb.gov.lb", "www.nna-leb.gov.lb"}
NUMBER = re.compile(r"[0-9]{1,8}(?:[/.-][0-9]{1,8}){0,3}")
HASH = re.compile(r"[a-f0-9]{64}")


def stamp(value):
    result = datetime.fromisoformat(value)
    if result.utcoffset() is None:
        raise ValueError("Timestamp requires an offset")
    return result.astimezone(timezone.utc)


def official_url(url):
    parsed = urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in GOVERNMENT or parsed.port not in (None, 443)
            or parsed.username or parsed.password):
        raise ValueError("Expected a supported government HTTPS source")
    return url


def decision_id(day, number):
    number = unicodedata.normalize("NFKC", number or "")
    number = "".join(str(int(c)) if c.isdecimal() else c for c in number)
    number = re.sub(r"\s+", "", number)
    if not NUMBER.fullmatch(number):
        raise ValueError("Unsupported official decision identifier")
    return f"lb-moew:{date.fromisoformat(day).year}:{number}:sp95"


def bounds(value):
    day, exact = value.get("date"), value.get("timestamp")
    if exact:
        stamp(exact)
    if not (day or exact):
        raise ValueError("Missing explicit official clock evidence")
    return event_clock(exact, day)


def read_blob(path, checksum):
    if not HASH.fullmatch(checksum) or path.stat().st_size > MAX_EVIDENCE:
        raise ValueError("Unsupported official evidence size or checksum")
    data = path.read_bytes()
    if not data or sha256(data).hexdigest() != checksum:
        raise ValueError("Official evidence checksum mismatch")
    return data


def archive_observations(root, now, *, since):
    """Read captured government rows. A decision date or retrieval has no clock semantics."""
    with closing(Store(root, readonly=True)) as store:
        rows = store.db.execute("""SELECT o.id, o.decision_number, o.source_date, o.source_url,
            o.price_lbp_20l, o.publication_timestamp, o.publication_date, o.official_effective_date,
            o.document_verified, o.source_id, o.first_retrieved_at, c.sha256, c.raw_path, c.url,
            c.metadata_json, c.retrieved_at
            FROM observations o JOIN sightings s ON s.observation_id=o.id
            JOIN captures c ON c.id=s.capture_id
            WHERE o.source_id IN ('ministry','official_document')
              AND o.is_valid=1 AND o.unit='LBP/20L' AND o.source_date>=?
              AND c.retrieved_at<? ORDER BY o.id, c.retrieved_at, c.id""", (since.isoformat(), now.isoformat())).fetchall()
        seen = set()
        for row in rows:
            if row["id"] in seen:
                continue
            seen.add(row["id"])
            day = row["source_date"]
            try:
                key = decision_id(day, row["decision_number"])
                source = official_url(row["source_url"])
                capture_url = official_url(row["url"])
            except ValueError:
                continue
            doc = None
            if row["document_verified"]:
                original = json.loads(row["metadata_json"]).get("evidence_capture_id")
                if original is not None:
                    value = store.db.execute("SELECT sha256,raw_path,retrieved_at,url FROM captures WHERE id=?",
                                             (original,)).fetchone()
                    if value and stamp(value["retrieved_at"]) < now:
                        official_url(value["url"])
                        doc = dict(value)
            yield dict(key=key, date=day, price=row["price_lbp_20l"], source=source,
                       source_kind=row["source_id"], observation_id=row["id"],
                       capture=dict(sha256=row["sha256"], path=row["raw_path"], at=row["retrieved_at"],
                                    url=capture_url),
                       document=doc, publication_date=row["publication_date"],
                       publication_timestamp=row["publication_timestamp"], effective_date=row["official_effective_date"])


def proof_ref(raw, directory):
    checksum = raw["sha256"]
    official_url(raw["url"])
    body = read_blob(directory / checksum, checksum)
    return {"sha256": checksum, "url": raw["url"]}, body


def authority_case(path, evidence_dir, observed_at):
    """Validate a reviewed source export. Evidence bytes stay in the private caller's store.

    The reviewer attests the correspondence of scanned documents and any complete
    registry window. The adapter does not infer an issuance clock from PDF metadata.
    """
    data = json.loads(path.read_bytes())
    if (data.get("version") != MANIFEST_VERSION or data.get("issuer") != "lb-moew"
            or data.get("grade") != "gasoline_95" or data.get("unit") != "LBP/20L"
            or not data.get("reviewer", "").strip()):
        raise ValueError("Invalid official evidence manifest identity")
    if set(data) - {"version", "issuer", "grade", "unit", "reviewer", "decisions", "coverage"}:
        raise ValueError("Unexpected official evidence manifest fields")
    bodies = {}
    records = []
    previous = {}
    for raw in data.get("decisions", []):
        key = decision_id(raw["decision_date"], raw["number"])
        price = raw["price"]
        if type(price) is not int or not 0 < price <= 100_000_000:
            raise ValueError("Invalid 95 RON price")
        pub, effective = bounds(raw["publication"]), bounds(raw["effective"])
        if (pub.lower.astimezone(BEIRUT).date().isoformat() < raw["decision_date"]
                or pub.lower > observed_at or effective.upper < pub.lower):
            raise ValueError("Inconsistent decision, publication or effective clock")
        if "previous" in raw:
            previous[key] = raw["previous"]
        refs = {}
        for field in ("original", "publication", "effective"):
            refs[field], blob = proof_ref(raw[field]["evidence"], evidence_dir)
            if field == "original" and not blob.startswith(b"%PDF-"):
                raise ValueError("Evidence must include the original official PDF")
            bodies[refs[field]["sha256"]] = blob
        records.append(dict(key=key, date=raw["decision_date"], price=price, publication={k: raw["publication"].get(k)
                            for k in ("date", "timestamp")}, effective={k: raw["effective"].get(k)
                            for k in ("date", "timestamp")}, refs=refs, origin="reviewed_official_document"))
    if len({r["key"] for r in records}) != len(records):
        raise ValueError("Conflicting official editions must be reviewed in separate manifests")
    windows = []
    for raw in data.get("coverage", []):
        left, right = stamp(raw["from"]), stamp(raw["through"])
        if raw.get("complete") is not True or not left < right < observed_at:
            raise ValueError("Coverage must attest the closed, complete official decision register")
        declared = raw["decision_keys"]
        if not isinstance(declared, list) or len(set(declared)) != len(declared):
            raise ValueError("Coverage requires an explicit ordered ID list")
        inside = [r for r in records if bounds(r["publication"]).lower <= right and bounds(r["publication"]).upper >= left]
        if any(bounds(r["publication"]).lower < left or not bounds(r["publication"]).by(right) for r in inside):
            raise ValueError("A clock overlaps the completeness boundary")
        inside.sort(key=lambda r: bounds(r["publication"]).lower)
        if [r["key"] for r in inside] != declared:
            raise ValueError("Coverage roster disagrees with preserved decisions")
        if any(not bounds(new["publication"]).after(bounds(old["publication"])) for old, new in zip(inside, inside[1:])):
            raise ValueError("Coverage order is ambiguous")
        proof, blob = proof_ref(raw["evidence"], evidence_dir)
        bodies[proof["sha256"]] = blob
        windows.append(dict(start=left.isoformat(), end=right.isoformat(), keys=declared, proof=proof))
    return dict(reviewer=data["reviewer"], decisions=records, coverage=windows), bodies
