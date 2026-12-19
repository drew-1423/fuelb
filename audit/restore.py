"""Restore the audit snapshot from verified GitHub release parts, outside the repository."""

import hashlib
import json
import pathlib
import shutil
import sys
import tarfile
import urllib.request
import zipfile

P = pathlib.Path
base = P(sys.argv[1]).resolve()
base.mkdir(exist_ok=True, parents=True)
manifest = json.loads(
    (
        P(__file__).resolve().parents[1] / "reports/operations/published_storage.json"
    ).read_text()
)
assert manifest["tag"] == "fuel-storage-50537363257-1"


def fetch(tag, name):
    path = base / name
    if not path.exists():
        urllib.request.urlretrieve(
            f"https://github.com/drew-1423/fuelb/releases/download/{tag}/{name}", path
        )
    return path


def check(path, spec):
    assert path.stat().st_size == spec["bytes"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == spec["sha256"]


for group, parts in manifest["assets"].items():
    bundle = base / (group + ".tgz")
    with bundle.open("wb") as dst:
        for part in parts:
            src = fetch(manifest["tag"], part["name"])
            check(src, part)
            with src.open("rb") as f:
                shutil.copyfileobj(f, dst)
    with tarfile.open(bundle) as archive:
        names = archive.getmembers()
        assert len(names) == (3 if group == "databases" else manifest["capture_count"])
        assert len({x.name for x in names}) == len(names)
        assert all(x.isfile() and x.name.startswith("data/") for x in names)
        archive.extractall(base, filter="data")
for name, spec in manifest["databases"].items():
    check(base / "data" / name, spec)
tag = "fuel-shadow-50537827064-1"
m = json.loads(fetch(tag, "shadow-manifest.json").read_text())
z = fetch(tag, "shadow-state.zip")
assert (
    hashlib.sha256(z.read_bytes()).hexdigest()
    == m["archive_sha256"]
    == "e218e0efb1ff5d956b9f80d0c83ef6f5de7e5e0da1a90ffa0685ad49d33e5d5a"
)
with zipfile.ZipFile(z) as s:
    b = s.read("competition.sqlite")
    assert hashlib.sha256(b).hexdigest() == m["ledger_sha256"]
    (base / "competition.sqlite").write_bytes(b)
