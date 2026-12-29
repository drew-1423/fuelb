"""Public snapshot status and non-blocking startup."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from html import escape
from functools import lru_cache
import logging
import os
from pathlib import Path
import sqlite3
import tarfile
from threading import Lock
import time

import streamlit as st

from lebanon_fuel.automation import dashboard_snapshot as cloud, release
from . import data

LOGGER = logging.getLogger(__name__)


SNAPSHOT_ERRORS = (OSError, ValueError, KeyError, IndexError, TypeError, RuntimeError,
                   sqlite3.Error, tarfile.TarError)


@st.cache_resource
def workers():
    return ThreadPoolExecutor(max_workers=2, thread_name_prefix="fuel-publication"), Lock(), {}


def background_job(key, function, *args, success_ttl=0, failure_ttl=5):
    executor, lock, jobs = workers()
    with lock:
        now = time.monotonic()
        for identity, (future, expires) in list(jobs.items()):
            if expires and now >= expires[0]:
                jobs.pop(identity)
        if key not in jobs:
            expires = []
            future = executor.submit(function, *args)
            future.add_done_callback(lambda done: expires.append(
                time.monotonic() + (failure_ttl if done.exception() else success_ttl)
            ))
            jobs[key] = future, expires
        return jobs[key][0]


def restore_job(root, record):
    return background_job((root, record["identity"]), cloud.restore, root, record)


def report_path(root, relative):
    relative = Path(relative)
    loaded = st.session_state.get("_report_snapshot_root")
    if loaded and relative in (*cloud.REPORTS, *cloud.OPTIONAL_REPORTS):
        return Path(loaded) / relative
    return root / relative


@lru_cache(maxsize=1)
def served_code():
    """Identify the running checkout independently of the data release."""
    try:
        return release.identity(release.files(Path(__file__).resolve().parents[3]))
    except (OSError, release.VerificationError):
        LOGGER.warning("Cannot attest the running code inventory")
        return ""


def public_status(record, canonical, state, *, summary=False):
    tag = escape(record["tag"] if record else "")
    identity = escape(record["identity"] if record else "")
    latest = escape(canonical["tag"] if canonical else "")
    loaded_at = escape(record["created_at"] if record else "")
    st.html(f'<span id="fuel-publication" data-served-code="{served_code()}" data-served-release="{tag}" data-snapshot-id="{identity}" '
            f'data-latest-release="{latest}" data-served-at="{loaded_at}" data-publication-state="{escape(state)}"></span>')
    if record:
        label = "Bundled summary" if summary else "Loaded snapshot"
        st.caption(f"{label} · {record['tag']} · {data.beirut_time(record['created_at'])}")
    if canonical and (not record or canonical["identity"] != record["identity"]):
        st.caption(f"Latest publication manifest · {data.beirut_time(canonical['created_at'])}")
    if state == "behind":
        hours = (datetime.fromisoformat(canonical["created_at"]) -
                 datetime.fromisoformat(record["created_at"])).total_seconds() / 3600
        st.warning(f"An earlier snapshot is loaded. The latest publication manifest is {hours:.1f} hours newer.")
        st.link_button("Open latest public price summary", cloud.PUBLIC_SUMMARY)
    elif state == "unverified":
        st.caption("Could not check the latest publication. The loaded snapshot keeps its original dates.")
    elif state == "behind_failed":
        st.warning("A newer publication exists, but its database failed verification or download. "
                   "The loaded prices retain their original dates.")
        st.link_button("Open latest public price summary", cloud.PUBLIC_SUMMARY)
    elif state == "failed":
        st.warning("The newest database download failed. The loaded snapshot keeps its original dates.")
        st.link_button("Open latest public price summary", cloud.PUBLIC_SUMMARY)
    if record:
        age = datetime.now(timezone.utc) - datetime.fromisoformat(record["created_at"])
        if age.total_seconds() > 12 * 3600:
            st.warning(f"The loaded publication is {age.total_seconds() / 3600:.0f} hours old.")


@st.fragment(run_every=2)
def _wait_for_snapshot(pending):
    if pending.done():
        st.rerun(scope="app")
    st.info("Checking the published price snapshot. This can take a moment after startup.")


def _summary(root, local, canonical, failed):
    st.title("Lebanon gasoline 95")
    st.caption("Published summary · LBP per 20 L · Beirut time")
    verified = None
    if local:
        try:
            price, issued, anchor = cloud.verified_anchor(root, local)
            verified = local
            if price is not None:
                st.metric("Recorded price in this publication", f"{price:,} LBP")
                st.caption(f"Observation date {anchor.get('source_date') or 'unavailable'} · "
                           + data.STATUS.get(anchor.get('verification_status'), 'Source status unavailable'))
            if issued:
                st.caption("Forecast check issued · " + data.beirut_time(datetime.fromtimestamp(issued, timezone.utc)))
        except SNAPSHOT_ERRORS:
            LOGGER.warning("Bundled summary could not be verified", exc_info=True)
    public_status(verified, canonical, "unavailable" if failed else "hydrating", summary=True)
    st.link_button("Open public price summary", cloud.PUBLIC_SUMMARY)


def _read_pending(future):
    if not future.done():
        return None, False
    try:
        return future.result(), False
    except SNAPSHOT_ERRORS:
        LOGGER.warning("Publication discovery or restoration failed", exc_info=True)
        return None, True


def select_snapshot(root):
    """Choose one complete generation and keep verified data available during retries."""
    st.session_state["_report_snapshot_root"] = None
    if (data.refresh_writer(root) != "github_actions"
            or os.environ.get("LEBANON_FUEL_LOCAL_STORAGE") == "1"):
        return root
    try:
        local = cloud.repository_publication(root)
    except SNAPSHOT_ERRORS:
        local = None
    lookup = background_job("canonical", cloud.canonical_publication, success_ttl=120)
    canonical, _ = _read_pending(lookup)
    before = datetime.now(timezone.utc)
    if canonical and (datetime.fromisoformat(canonical["created_at"]) > before
                      or (local and datetime.fromisoformat(canonical["created_at"]) <
                          datetime.fromisoformat(local["created_at"]))):
        canonical = None
    cached = cloud.previous_snapshot(root, before=before.isoformat())
    preferred = canonical or local
    same_publication = bool(cached and preferred and cached[1]["identity"] == preferred["identity"])
    canonical_cache = bool(same_publication and canonical and cached[1]["revision"] == canonical["revision"])
    if cached and (not preferred or canonical_cache or (same_publication and canonical is None)
                   or datetime.fromisoformat(cached[1]["created_at"]) >
                   datetime.fromisoformat(preferred["created_at"])):
        path, record = cached
        st.session_state["_report_snapshot_root"] = path
        public_status(record, canonical if canonical_cache else None, "current" if canonical_cache else "unverified")
        if not lookup.done():
            _wait_for_snapshot(lookup)
        return path
    failed = False
    restoring = None
    if lookup.done() and preferred:
        restoring = restore_job(root, preferred)
        path, failed = _read_pending(restoring)
        if path and cloud.ready(path, preferred["identity"], revision=preferred["revision"]):
            st.session_state["_report_snapshot_root"] = path
            public_status(preferred, canonical, "current" if canonical else "unverified")
            return path
    if cached:
        path, record = cached
        st.session_state["_report_snapshot_root"] = path
        if canonical and not same_publication:
            public_status(record, canonical, "behind_failed" if failed else "behind")
        else:
            public_status(record, None, "failed" if failed else "unverified")
    else:
        _summary(root, local, canonical, failed or (lookup.done() and not preferred))
    if not lookup.done():
        _wait_for_snapshot(lookup)
    elif restoring and not failed:
        _wait_for_snapshot(restoring)
    elif not cached:
        st.error("The full snapshot is unavailable. Reload to retry or open the public price summary.")
    return cached[0] if cached else None
