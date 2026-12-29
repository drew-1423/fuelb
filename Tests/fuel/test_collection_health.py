from email.message import Message
from pathlib import Path
from urllib.error import HTTPError
import json
import os
import sqlite3

import pytest
from lebanon_fuel.automation import runner, publication


@pytest.mark.parametrize("msg,category", [
    ("Cannot establish robots policy", "robots_unverified"),
    ("Request denied by robots policy", "robots_denied"),
    ("[Errno 101] Network is unreachable", "network"),
    ("Collector exceeded 300s", "timeout"),
    ("HTTP 429", "rate_limit"),
    ("HTTP 403", "access_restricted"),
    ("EIA header drift", "source_schema"),
    ("other", "unknown_failure"),
])
def test_failure_isolation(msg, category):
    r = dict(status="failed", stderr=msg)
    assert runner.collection_health(r) == category
    assert not publication.publication_allowed(r["status"], "success")


def test_outage_cooldown():
    at = "2026-12-01T13:00:00+00:00"
    class Store:
        db = sqlite3.connect(":memory:")
    try:
        Store.db.execute("create table captures(source_id,retrieved_at,http_status,metadata_json)")
        for retry in ["1200","Tue, 01 Dec 2026 15:00:00 GMT","invalid"]:
            Store.db.execute("insert into captures values(?,?,?,?)",
                             ("ipt",at,503,json.dumps({"headers":{"retry-after":retry}})))
        assert runner.access_cooldown(Store,"ipt",at,{"collection":{"access_failure_pause_hours":24}}) == "2026-12-01T15:00:00+00:00"
    finally:
        Store.db.close()


def test_hydration_stops_at_provider_deadline(monkeypatch,tmp_path):
    calls=[]
    def denied(*a,**k):
        calls.append(1)
        headers=Message()
        headers["Retry-After"]="7200"
        raise HTTPError("https://example.org",503,"busy",headers,None)
    monkeypatch.setattr(publication,"urlopen",denied)
    with pytest.raises(HTTPError):
        publication.download("https://example.org",tmp_path/"part")
    assert len(calls)==1


def test_same_bytes_across_host_metadata(tmp_path):
    name=Path("data/raw/ipt/sample")
    src=tmp_path/name
    src.parent.mkdir(parents=True)
    src.write_bytes(b"receipt")
    one=publication._archive(tmp_path,[name],tmp_path,"captures")
    os.utime(src,(946684800,946684800))
    assert publication._archive(tmp_path,[name],tmp_path,"captures")==one
    src.write_bytes(b"new receipt")
    assert publication._archive(tmp_path,[name],tmp_path,"captures")!=one


def test_mixed_case_retry_header():
    at = "2026-12-01T13:00:00+00:00"
    class Store:
        db = sqlite3.connect(":memory:")
    try:
        Store.db.execute("create table captures(source_id,retrieved_at,http_status,metadata_json)")
        Store.db.execute("insert into captures values(?,?,?,?)",
                         ("ipt",at,503,json.dumps({"headers":{"Retry-After":" 900 "}})))
        cfg={"collection":{"access_failure_pause_hours":24}}
        assert runner.access_cooldown(Store,"ipt",at,cfg) == "2026-12-01T13:15:00+00:00"
    finally:
        Store.db.close()
