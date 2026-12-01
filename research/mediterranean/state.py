"""Durable research state. Git checkpoints never write to the app branch."""
from argparse import ArgumentParser
from contextlib import closing
from dataclasses import dataclass
from hashlib import file_digest, sha256
from pathlib import Path
from subprocess import run
from tempfile import TemporaryDirectory
import json
import re
import sqlite3
import sys


STATE_REF = "refs/heads/data/mediterranean-research-v1"
TAG_PREFIX = "refs/tags/fuel-med-state-v1-"
SEED_COMMIT = "d75d599501f1660897587da566cfcca6ab0fd1b1"
SEED_DB_SHA = "1f0b921e597cec2e1ba199e4446d4c85caa407af1fd1ca88969e40127e9ede2a"
FORMAT = "fuelb-med-research-v1"
MAX_DATABASE_BYTES = 50 * 1024**2
CORE = {"captures", "collection_runs", "med_records", "observations", "sightings", "sources"}
FILES = {"acquisition.sqlite", "manifest.json"}


@dataclass(frozen=True)
class Checkpoint:
    commit: str
    generation: int
    from_backup: bool


def git(*args, input_bytes=None):
    return run(["git", *args], input=input_bytes, capture_output=True, check=True).stdout


def tag_ref(generation):
    return f"{TAG_PREFIX}{generation:08d}"


def newest(remote):
    lines = git("ls-remote", "--refs", remote, STATE_REF, TAG_PREFIX + "*").decode().splitlines()
    refs = dict(line.split()[::-1] for line in lines)
    tags = {
        int(name.removeprefix(TAG_PREFIX)): rev
        for name, rev in refs.items()
        if re.fullmatch(re.escape(TAG_PREFIX) + r"\d{8}", name)
    }
    if tags.get(0) != SEED_COMMIT:
        raise ValueError("Verified durable seed tag missing or changed; stop for recovery")
    generation = max(tags)
    if len(tags) != generation + 1:
        raise ValueError("Research checkpoint tag history has a gap")
    commit = tags[generation]
    branch = refs.get(STATE_REF)
    if branch is not None and branch != commit:
        raise ValueError("State branch and newest backup tag disagree; stop for recovery")
    return Checkpoint(commit, generation, branch is None)


def file_hash(path):
    with path.open("rb") as f:
        return file_digest(f, "sha256").hexdigest()


def connect(path):
    path = path.resolve()
    if not path.is_file():
        raise ValueError("Required acquisition database is missing")
    return sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)


def tables(connection, name):
    return {row[0] for row in connection.execute(
        f"SELECT name FROM {name}.sqlite_schema WHERE type='table' AND name NOT LIKE 'sqlite_%'")}


def verify_database(path):
    if (not path.is_file() or not 0 < path.stat().st_size <= MAX_DATABASE_BYTES):
        raise ValueError("Research database missing, empty or above the Git storage limit")
    with closing(connect(path)) as db:
        if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Research database integrity check failed")
        if db.execute("PRAGMA foreign_key_check").fetchone():
            raise ValueError("Research database foreign key check failed")
        if not CORE <= tables(db, "main") or not db.execute("SELECT 1 FROM med_records LIMIT 1").fetchone():
            raise ValueError("Research database has no verified acquisition history")
    return file_hash(path)


def quote(identifier):
    return '"' + identifier.replace('"', '""') + '"'


def preserve_history(parent, candidate):
    """Compare every old table and row, including the clocks behind first seen."""
    with closing(connect(candidate)) as db:
        db.execute("ATTACH DATABASE ? AS prior", (parent.resolve().as_uri() + "?mode=ro",))
        prior_tables = tables(db, "prior")
        if not prior_tables <= tables(db, "main"):
            raise ValueError("A research history table disappeared")
        for name in sorted(prior_tables):
            table = quote(name)
            columns = [row[1] for row in db.execute(f"PRAGMA prior.table_info({table})")]
            names = ", ".join(map(quote, columns))
            # Include multiplicity so the proof also applies to tables without unique rows.
            query = (f"SELECT {names}, count(*) FROM prior.{table} GROUP BY {names} "
                     f"EXCEPT SELECT {names}, count(*) FROM main.{table} GROUP BY {names}")
            if db.execute(query).fetchone():
                raise ValueError(f"Prior research rows changed or disappeared in {name}")


def restore(remote, destination):
    checkpoint = newest(remote)
    git("fetch", "--no-tags", remote, tag_ref(checkpoint.generation))
    fetched = git("rev-parse", "FETCH_HEAD").decode().strip()
    if fetched != checkpoint.commit:
        raise ValueError("Research checkpoint moved while fetching")
    git("merge-base", "--is-ancestor", SEED_COMMIT, fetched)
    if set(git("ls-tree", "--name-only", fetched).decode().splitlines()) != FILES:
        raise ValueError("Unexpected research checkpoint tree")
    manifest = json.loads(git("show", f"{fetched}:manifest.json"))
    if manifest.get("format") != FORMAT or manifest.get("generation") != checkpoint.generation:
        raise ValueError("Research checkpoint identity mismatch")
    expected = manifest.get("database_sha256")
    if not re.fullmatch(r"[0-9a-f]{64}", expected or ""):
        raise ValueError("Invalid research checkpoint digest")
    if checkpoint.generation == 0 and expected != SEED_DB_SHA:
        raise ValueError("Seed database does not match the approved draft artifact")
    ref = f"{fetched}:acquisition.sqlite"
    if int(git("cat-file", "-s", ref)) > MAX_DATABASE_BYTES:
        raise ValueError("Research checkpoint exceeds the Git storage limit")
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists():
        raise ValueError("Refusing to replace existing local research state")
    with TemporaryDirectory(dir=destination.parent) as tmp:
        path = Path(tmp) / "acquisition.sqlite"
        path.write_bytes(git("show", ref))
        if file_hash(path) != expected or verify_database(path) != expected:
            raise ValueError("Research checkpoint SQLite checksum mismatch")
        path.replace(destination)
    return checkpoint, expected


def publish(remote, parent_commit, candidate, source):
    """Commit the full checkpoint with a new ordinal and a non-forced atomic push."""
    with TemporaryDirectory() as tmp:
        before = Path(tmp) / "acquisition.sqlite"
        parent, old_sha = restore(remote, before)
        if parent.commit != parent_commit:
            raise ValueError("Research state advanced while collecting; collect again from the new checkpoint")
        new_sha = verify_database(candidate)
        if new_sha == old_sha:
            return parent
        preserve_history(before, candidate)
    generation = parent.generation + 1
    document = {
        "format": FORMAT, "generation": generation, "database_sha256": new_sha,
        "parent_checkpoint": parent.commit, "source": source,
    }
    database = git("hash-object", "-w", str(candidate)).decode().strip()
    metadata = git("hash-object", "-w", "--stdin",
                   input_bytes=(json.dumps(document, sort_keys=True) + "\n").encode()).decode().strip()
    tree = git("mktree", input_bytes=(
        f"100644 blob {database}\tacquisition.sqlite\n100644 blob {metadata}\tmanifest.json\n").encode()).decode().strip()
    commit = git("commit-tree", tree, "-p", parent.commit,
                 "-m", f"Checkpoint Mediterranean research generation {generation}").decode().strip()
    git("push", "--atomic", remote, f"{commit}:{STATE_REF}", f"{commit}:{tag_ref(generation)}")
    observed = newest(remote)
    if observed.commit != commit or observed.from_backup:
        raise ValueError("Published research checkpoint could not be verified")
    if candidate.stat().st_size >= 25 * 1024**2:
        print("::warning::Research SQLite has reached 25 MiB; review retention capacity.", file=sys.stderr)
    return observed


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--remote", default="origin")
    commands = parser.add_subparsers(dest="command", required=True)
    get = commands.add_parser("restore")
    get.add_argument("--database", required=True, type=Path)
    get.add_argument("--receipt", required=True, type=Path)
    put = commands.add_parser("publish")
    put.add_argument("--database", required=True, type=Path)
    put.add_argument("--parent-receipt", required=True, type=Path)
    put.add_argument("--source", required=True)
    args = parser.parse_args()
    if args.command == "restore":
        state, digest = restore(args.remote, args.database)
        receipt = {**state.__dict__, "database_sha256": digest}
        args.receipt.write_text(json.dumps(receipt, sort_keys=True) + "\n")
        print("RESEARCH_STATE_RESTORED", json.dumps(receipt, sort_keys=True), flush=True)
    else:
        parent = json.loads(args.parent_receipt.read_text())["commit"]
        state = publish(args.remote, parent, args.database, args.source)
        print("RESEARCH_STATE_PUBLISHED", json.dumps(state.__dict__, sort_keys=True), flush=True)


if __name__ == "__main__":
    main()
