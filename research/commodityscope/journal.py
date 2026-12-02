"""Checksum-verified, append-only journal for the private collector."""
import hashlib
import json
from pathlib import Path
import re
import subprocess

STATE = Path("state")
BACKUP = "refs/heads/commodityscope-checkpoint"
SHA256 = re.compile(r"[0-9a-f]{64}")


class Failure(Exception):
    """A caller-safe operational error code."""


def digest(data):
    return hashlib.sha256(data).hexdigest()


def encoded(record):
    return (json.dumps(record, sort_keys=True, separators=(",", ":")) + "\n").encode()


def git(*args, root, optional=False):
    result = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, timeout=30, check=False
    )
    if result.returncode and not optional:
        raise Failure("git_checkpoint_operation_failed")
    return result.stdout if result.returncode == 0 else None


class Journal:
    def __init__(self, root, publish):
        self.root = root / STATE
        self.publish = publish
        self.events = []
        self.tip = None
        if self.root.exists():
            self.restore()

    def restore(self):
        expected = None
        evidence_verified = set()
        event_dir = self.root / "events"
        for sequence, path in enumerate(sorted(event_dir.iterdir())):
            raw = path.read_bytes()
            checksum = digest(raw)
            record = json.loads(raw)
            if (path.name != f"{sequence:09d}-{checksum}.json"
                    or record["previous"] != expected
                    or record["sequence"] != sequence
                    or (sequence == 0 and record != {
                        "kind": "genesis", "format": 1, "previous": None, "sequence": 0
                    })):
                raise Failure("journal_chain_invalid")
            evidence = record.get("evidence_sha256")
            if evidence is not None and evidence not in evidence_verified:
                if (not SHA256.fullmatch(evidence)
                        or digest((self.root / "evidence" / evidence).read_bytes()) != evidence):
                    raise Failure("evidence_checksum_invalid")
                evidence_verified.add(evidence)
            self.events.append(record)
            expected = checksum
        if expected is None or (self.root / "head").read_text().strip() != expected:
            raise Failure("journal_head_invalid")
        self.tip = expected

    def append(self, record, evidence=None):
        record = dict(record, sequence=len(self.events), previous=self.tip)
        files = []
        if evidence is not None:
            checksum = digest(evidence)
            path = self.root / "evidence" / checksum
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(evidence)
                files.append(path)
            elif digest(path.read_bytes()) != checksum:
                raise Failure("evidence_checksum_invalid")
            record["evidence_sha256"] = checksum
        raw = encoded(record)
        checksum = digest(raw)
        entry = self.root / "events" / f"{len(self.events):09d}-{checksum}.json"
        entry.parent.mkdir(parents=True, exist_ok=True)
        entry.write_bytes(raw)
        tip = self.root / "head"
        tip.write_text(checksum + "\n")
        self.publish(files + [entry, tip])
        self.events.append(record)
        self.tip = checksum


class GitCheckpoint:
    """Publish only journal files, advancing both private refs or neither."""
    def __init__(self, root, branch):
        self.root = root
        self.ref = f"refs/heads/{branch}"
        if self.ref == BACKUP or git("status", "--porcelain", root=root):
            raise Failure("unexpected_checkpoint_checkout")

    def check_anchor(self, journal):
        backup = git("ls-remote", "--refs", "origin", BACKUP, root=self.root)
        if not backup:
            if journal.tip is not None or git("log", "--all", "-1", "--format=%H",
                                              "--", str(STATE), root=self.root):
                raise Failure("private_recovery_anchor_missing")
            return
        if journal.tip is None:
            raise Failure("private_primary_checkpoint_missing")
        remote_revision = backup.decode().split()[0]
        git("fetch", "--no-tags", "origin", BACKUP, root=self.root)
        fetched = git("rev-parse", "FETCH_HEAD", root=self.root).decode().strip()
        if fetched != remote_revision:
            raise Failure("private_checkpoint_advanced")
        git("merge-base", "--is-ancestor", fetched, "HEAD", root=self.root)
        if git("diff", "--name-only", fetched, "HEAD", "--", str(STATE), root=self.root):
            raise Failure("private_primary_checkpoint_diverged")

    def publish(self, files):
        git("add", "--", *(str(path.relative_to(self.root)) for path in files), root=self.root)
        git("-c", "user.name=github-actions[bot]",
            "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "commit", "--quiet", "-m", "Append private CommodityScope checkpoint", root=self.root)
        git("push", "--quiet", "--atomic", "origin", f"HEAD:{self.ref}", f"HEAD:{BACKUP}",
            root=self.root)
