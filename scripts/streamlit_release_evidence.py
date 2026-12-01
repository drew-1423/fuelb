"""Install CI release evidence only when it verifies for the selected source."""
from argparse import ArgumentParser
from pathlib import Path
import json
import os
import shutil
from unittest.mock import patch

from lebanon_fuel.automation import release


MANIFEST = Path("reports/releases/current.json")
AUDIT = Path("reports/operations/final_verification.json")


def install(root, artifact, revision):
    manifest = json.loads((artifact / MANIFEST).read_bytes())
    audit = json.loads((artifact / AUDIT).read_bytes())
    results = audit["results"]
    reported = json.loads(results["current_release_integrity"]["stdout"])
    if (manifest.get("commit_sha") != revision or manifest.get("base_commit") != revision
            or manifest.get("binding") != "exact CI commit" or manifest.get("production_approved") is not False):
        raise ValueError("CI attestation does not bind the selected source commit")
    if (audit.get("all_passed") is not True or not results
            or any(item.get("returncode") != 0 for item in results.values())
            or reported.get("status") != "passed" or reported.get("commit_sha") != revision
            or reported.get("source_identity") != manifest.get("source_identity")
            or reported.get("model_identity") != manifest.get("model_identity")):
        raise ValueError("Strict CI audit does not match the attestation")
    target = root / MANIFEST
    original = target.read_bytes() if target.exists() else None
    shutil.copyfile(artifact / MANIFEST, target)
    try:
        # The deployment workflow can be triggered by an unrelated event SHA.
        with patch.dict(os.environ, {"GITHUB_SHA": revision}):
            release.verify(root)
    except (OSError, ValueError, AssertionError, KeyError):
        if original is None:
            target.unlink()
        else:
            target.write_bytes(original)
        raise
    shutil.copyfile(artifact / AUDIT, root / AUDIT)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path.cwd())
    parser.add_argument("--artifact", type=Path, required=True)
    parser.add_argument("--revision", required=True)
    args = parser.parse_args()
    install(args.root, args.artifact, args.revision)


if __name__ == "__main__":
    main()
