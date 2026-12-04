"""Read official public FuelB captures and inventory settlement evidence."""
import hashlib
import json
from pathlib import Path
import sys
from contextlib import closing

from lebanon_fuel.storage.database import Store


def inventory(root):
    with closing(Store(root, readonly=True)) as store:
        db = store.db
        current = db.execute("""SELECT source_id,COUNT(*) AS records,
            SUM(publication_timestamp IS NOT NULL) AS exact_publish,
            SUM(publication_date IS NOT NULL) AS publish_day,
            SUM(official_effective_date IS NOT NULL) AS effective_day,
            SUM(document_verified) AS signed_document
            FROM observations WHERE is_valid=1 GROUP BY source_id""").fetchall()
        rows = db.execute("""SELECT o.source_id,o.source_date,o.decision_number,
            o.publication_timestamp,o.publication_date,o.official_effective_date,o.price_lbp_20l,
            o.raw_json, MIN(c.retrieved_at) AS retrieved_at
            FROM observations o JOIN sightings s ON s.observation_id=o.id
            JOIN captures c ON c.id=s.capture_id
            WHERE o.source_id IN ('ministry','official_document') AND o.is_valid=1
            GROUP BY o.id ORDER BY o.source_date DESC LIMIT 20""").fetchall()
        searches = db.execute("""SELECT run_id,retrieved_at,raw_path,sha256,metadata_json
            FROM captures WHERE source_id='ministry' AND http_status=200
            ORDER BY id DESC LIMIT 35""").fetchall()
        proceedings = db.execute("""SELECT id,started_at,finished_at,status,details
            FROM collection_runs WHERE source_id='ministry' ORDER BY id DESC LIMIT 5""").fetchall()
        recent = []
        for row in rows:
            record = dict(row)
            raw = json.loads(record.pop("raw_json"))
            record["links"] = raw.get("links", [])
            recent.append(record)
        raw = []
        for row in searches:
            record = dict(row)
            metadata = json.loads(record.pop("metadata_json"))
            request = metadata.get("form")
            if not request:
                continue
            path = root / record["raw_path"]
            if not path.is_file():
                continue
            payload = path.read_bytes()
            if hashlib.sha256(payload).hexdigest() != record["sha256"]:
                raise ValueError("Invalid raw archive checksum")
            html = json.loads(payload).get("html", "")
            from bs4 import BeautifulSoup
            table = BeautifulSoup(html, "html.parser").select_one("table")
            raw.append(dict(run_id=record["run_id"], at=record["retrieved_at"], request=request,
                            size=len(payload), tables=int(table is not None),
                            row_count=len(table.select("tbody tr")) if table else 0,
                            first_tokens=list(BeautifulSoup(html, "html.parser").stripped_strings)[:9],
                            links=[a.get('href') for a in table.select('a[href]')][:4] if table else []))
        return dict(sources=[dict(r) for r in current], recent=recent, searches=raw,
                    collection_runs=[dict(r) for r in proceedings])


if __name__ == "__main__":
    print(json.dumps(inventory(Path(sys.argv[1]).resolve()), ensure_ascii=False, indent=2))
