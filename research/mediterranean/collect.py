"""Research-only acquisition using FuelB capture storage and public HTTP policy."""
from argparse import ArgumentParser
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit
from subprocess import SubprocessError
import json
import sqlite3

import httpx
from pypdf.errors import PdfReadError

from lebanon_fuel.ingestion.adapters import collect_ministry
from lebanon_fuel.ingestion.http import AccessStopped, PublicClient
from lebanon_fuel.storage.database import Store

from . import comext, worksheets


SCHEMA = """
CREATE TABLE IF NOT EXISTS med_records (
  capture_id INTEGER NOT NULL REFERENCES captures(id),
  kind TEXT NOT NULL, natural_key TEXT NOT NULL, semantic_hash TEXT NOT NULL,
  payload TEXT NOT NULL, rights TEXT NOT NULL, publication_at TEXT,
  PRIMARY KEY (capture_id,kind,natural_key)
);
CREATE INDEX IF NOT EXISTS med_revisions ON med_records(kind,natural_key,semantic_hash);
CREATE TRIGGER IF NOT EXISTS med_no_update BEFORE UPDATE ON med_records
 BEGIN SELECT RAISE(ABORT,'immutable acquisition records'); END;
CREATE TRIGGER IF NOT EXISTS med_no_delete BEFORE DELETE ON med_records
 BEGIN SELECT RAISE(ABORT,'immutable acquisition records'); END;
"""
SOURCES = (comext.SOURCE, "dgo_research", "official_worksheet")


def serial(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def record(store, capture_id, kind, key, payload, rights):
    body = serial(payload)
    digest = sha256(body.encode()).hexdigest()
    existing = store.db.execute(
        "SELECT semantic_hash FROM med_records WHERE capture_id=? AND kind=? AND natural_key=?",
        (capture_id, kind, key)).fetchone()
    if existing and existing[0] != digest:
        raise ValueError("Conflicting payload for immutable capture identity")
    store.db.execute("INSERT OR IGNORE INTO med_records VALUES (?,?,?,?,?,?,NULL)",
                     (capture_id, kind, key, digest, body, rights))


def capture_item(store, capture_id):
    return store.db.execute("SELECT * FROM captures WHERE id=?", (capture_id,)).fetchone()


def collect_comext(store, client):
    cap = client.fetch(comext.URL)
    evidence = capture_item(store, cap.capture_id)
    rows, updates = comext.parse(cap.response.content, retrieved_at=evidence["retrieved_at"])
    with store.db:
        for row in rows:
            key = "/".join(row[k] for k in ("reporter", "partner", "flow", "period"))
            record(store, cap.capture_id, "comext_monthly", key, row, comext.TERMS)
    # Only Eurostat responses that passed parser checks may leave the temporary workspace.
    return {"capture_id": cap.capture_id, "payload": cap.response.content, "provider_update_labels": updates,
            "series": comext.coverage(rows)}


def discover(store, today, start):
    candidates = {}
    errors = {}
    for url in worksheets.SEED_URLS:
        candidates.setdefault(url, set()).add("official_pdf_seed")
    run_id = store.start_run("dgo_research")
    with closing(PublicClient(store, "dgo_research", run_id)) as client:
        try:
            for url in worksheets.DGO_PAGES:
                fetched = client.fetch(url)
                links = worksheets.linked_pdfs(fetched.response.content, url)
                for link in links:
                    candidates.setdefault(link, set()).add(url)
        except (AccessStopped, httpx.HTTPError, ValueError) as exc:
            errors["dgo"] = type(exc).__name__ + ": " + str(exc)
    store.finish_run(run_id, "failed" if "dgo" in errors else "success", {"links": len(candidates)})

    run_id = store.start_run("ministry")
    with closing(PublicClient(store, "ministry", run_id)) as client:
        try:
            collect_ministry(client, start.isoformat(), today.isoformat())
        except (AccessStopped, httpx.HTTPError, ValueError, KeyError) as exc:
            errors["ministry"] = type(exc).__name__ + ": " + str(exc)
    # The existing collector captures public search payloads and can also provide
    # a list of official links before any PDF is downloaded or classified.
    for row in store.db.execute("SELECT * FROM captures WHERE run_id=? AND http_status=200", (run_id,)):
        if "json" not in row["content_type"]:
            continue
        try:
            listing = json.loads((store.root / row["raw_path"]).read_bytes())["html"]
            for link in worksheets.linked_pdfs(listing, row["url"]):
                candidates.setdefault(link, set()).add(row["url"])
        except (ValueError, KeyError, TypeError):
            errors["ministry_listing"] = "Unexpected search payload"
    store.finish_run(run_id, "failed" if "ministry" in errors else "success", {"links": len(candidates)})
    return candidates, errors


def candidate_order(candidates, store):
    seen = dict(store.db.execute("""SELECT c.url,max(c.retrieved_at) FROM med_records m
        JOIN captures c ON c.id=m.capture_id WHERE m.kind='worksheet' GROUP BY c.url"""))
    # Visit new links first, then revisit the least recently captured documents.
    return sorted(candidates, key=lambda url: (seen.get(url, ""), url not in worksheets.SEED_URLS, url))


def collect_worksheets(store, today, limit, start, ocr):
    candidates, errors = discover(store, today, start)
    run_id = store.start_run("official_worksheet")
    blocked_hosts = set()
    attempted = 0
    with closing(PublicClient(store, "official_worksheet", run_id)) as client:
        for url in candidate_order(candidates, store):
            if attempted >= limit:
                break
            host = urlsplit(url).netloc
            if host in blocked_hosts:
                continue
            attempted += 1
            try:
                captured = client.fetch(url)
                evidence = capture_item(store, captured.capture_id)
                cached = store.db.execute("""SELECT m.payload FROM med_records m JOIN captures c
                    ON m.capture_id=c.id WHERE m.kind='worksheet' AND c.sha256=?
                    AND json_extract(m.payload,'$.basis') NOT IN ('ocr_deferred')
                    ORDER BY m.capture_id DESC LIMIT 1""", (evidence["sha256"],)).fetchone()
                try:
                    summary = json.loads(cached[0]) if cached else worksheets.classify(captured.response.content, ocr=ocr)
                except (SubprocessError, OSError) as exc:
                    errors[url] = "OCR unavailable: " + type(exc).__name__
                    summary = worksheets.classify(captured.response.content)
                    summary["basis"] = "ocr_deferred"
                summary["date_label_from_url"] = worksheets.labelled_date(url)
                with store.db:
                    record(store, captured.capture_id, "worksheet", url, summary,
                           "official decision evidence; no raw public redistribution by this workflow")
            except AccessStopped as exc:
                blocked_hosts.add(host)
                errors[url] = str(exc)
            except httpx.HTTPStatusError as exc:
                errors[url] = f"HTTP {exc.response.status_code}"
            except (ValueError, TypeError, PdfReadError, httpx.TransportError, SubprocessError) as exc:
                errors[url] = type(exc).__name__
    store.finish_run(run_id, "partial" if errors else "success", {"attempted": attempted})
    return candidates, errors


def export(store, output, candidates, errors, comext_summary):
    sql = """
      SELECT m.kind, m.natural_key, m.semantic_hash, m.payload, m.rights, m.publication_at,
             c.url, c.sha256, c.retrieved_at,
             (SELECT min(c2.retrieved_at) FROM med_records r2 JOIN captures c2 ON c2.id=r2.capture_id
              WHERE r2.kind=m.kind AND r2.natural_key=m.natural_key AND r2.semantic_hash=m.semantic_hash) AS first_seen_at
      FROM med_records m JOIN captures c ON c.id=m.capture_id ORDER BY c.retrieved_at, c.id
    """
    latest_trade = {}
    documents = {}
    revisions = {}
    captures = set()
    for row in store.db.execute(sql):
        entry = dict(row)
        payload = json.loads(entry.pop("payload"))
        key = entry["natural_key"]
        if entry["kind"] == "comext_monthly":
            versions = revisions.setdefault(key, [])
            if not versions or versions[-1][0] != entry["semantic_hash"]:
                versions.append((entry["semantic_hash"], entry["retrieved_at"]))
            entry["revision"] = len(versions)
            entry["available_at"] = versions[-1][1]
            latest_trade[key] = {**entry, **payload}
        else:
            captures.add(entry["sha256"])
            existing = documents.setdefault(entry["sha256"], {**entry, **payload, "urls": []})
            # Keep the most recent classification of the same document bytes.
            existing.update(payload)
            if entry["url"] not in existing["urls"]:
                existing["urls"].append(entry["url"])
    # A PDF may be served under different URLs or contain more than one annex.
    # The inventory presents hash identity and records printed dates only as candidates.
    result = {
        "comext": comext_summary, "comext_latest_rows": len(latest_trade),
        "comext_changed_keys": sum(len(v) > 1 for v in revisions.values()),
        "worksheet_candidates": len(candidates), "unique_pdf_bytes": len(captures),
        "pdf_classification": dict(Counter(x["classification"] for x in documents.values())),
        "candidate_status": errors,
    }
    output.mkdir(parents=True, exist_ok=True)
    export_files = {
        "summary.json": result,
        "comext_latest.json": list(latest_trade.values()),
        "worksheet_inventory.json": {
            "deduplication": "PDF SHA-256; printed decision fields are unreviewed candidates",
            "candidate_urls": {url: sorted(origins) for url, origins in sorted(candidates.items())},
            "documents": list(documents.values()),
        },
    }
    for name, data in export_files.items():
        (output / name).write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    print("ACQUISITION", serial(result), flush=True)
    print("INVENTORY", serial([{
        "sha256": x["sha256"], "urls": x["urls"], "classification": x["classification"],
        "date_label_from_url": x.get("date_label_from_url"),
        "decisions": x.get("pages"),
    } for x in documents.values()]), flush=True)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--pdf-limit", type=int, default=8, choices=range(1, 25))
    parser.add_argument("--archive-start", type=date.fromisoformat)
    parser.add_argument("--ocr", action="store_true")
    args = parser.parse_args()
    if args.state.resolve() == Path.cwd().resolve():
        raise ValueError("State must be outside the checkout")
    with closing(Store(args.state, "acquisition.sqlite")) as store:
        store.db.executescript(SCHEMA)
        with store.db:
            store.db.executemany("INSERT OR IGNORE INTO sources VALUES (?,?,?)",
                                 ((source, 10, source) for source in SOURCES))
        today = datetime.now(timezone.utc).date()
        run = store.start_run(comext.SOURCE)
        comext_error = None
        details = {}
        try:
            with closing(PublicClient(store, comext.SOURCE, run)) as client:
                details = collect_comext(store, client)
            args.output.mkdir(parents=True, exist_ok=True)
            raw = details.pop("payload")
            (args.output / "comext-source.csv").write_bytes(raw)
        except (AccessStopped, httpx.HTTPError, ValueError) as exc:
            comext_error = type(exc).__name__ + ": " + str(exc)
        store.finish_run(run, "failed" if comext_error else "success", {"error": comext_error})
        start = args.archive_start or today - timedelta(days=28)
        if start > today:
            raise ValueError("Ministry archive start cannot be in the future")
        candidates, errors = collect_worksheets(store, today, args.pdf_limit, start, args.ocr)
        if comext_error:
            errors["comext"] = comext_error
        export(store, args.output, candidates, errors, details)
        if store.db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise sqlite3.DatabaseError("Research state integrity check failed")
        if comext_error:
            raise SystemExit(1)


if __name__ == "__main__":
    main()
