"""No network keep-alive. Preserve failed verification on an unchanged scheduled sync."""

import json
import os
import sys


def require_success(runs, number, sha):
    prior = [r for r in runs if r["run_number"] == number - 1]
    if (
        len(prior) != 1
        or prior[0]["head_sha"] != sha
        or prior[0]["head_branch"] != "main"
        or prior[0]["conclusion"] != "success"
    ):
        raise SystemExit(
            "Unverified deployment. Check the prior failure and run manual sync on main for a fresh browser check."
        )
    print("No publication change. Prior successful sync:", prior[0]["html_url"])


if __name__ == "__main__":
    require_success(
        json.load(sys.stdin)["workflow_runs"],
        int(os.environ["GITHUB_RUN_NUMBER"]),
        sys.argv[1],
    )
