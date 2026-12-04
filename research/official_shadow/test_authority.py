from datetime import date
import hashlib
import json

import pytest

from research.official_shadow.authority import authority_case, bounds, decision_id, official_url, stamp


def test_government_identifiers_and_boundaries():
    assert decision_id("2026-11-20", "٤٧ / ٢") == "lb-moew:2026:47/2:sp95"
    assert decision_id("2027-11-20", "٤٧ / ٢") != decision_id("2026-11-20", "٤٧ / ٢")
    with pytest.raises(ValueError):
        official_url("https://energyandwater.gov.lb.evil.example/notice")
    with pytest.raises(ValueError):
        official_url("https://energyandwater.gov.lb@other.example/")
    publication = bounds({"date":"2026-12-04"})
    assert publication.after(stamp("2026-12-03T20:00:00+00:00"))
    assert not publication.after(stamp("2026-12-04T06:00:00+00:00"))
    assert publication.strictly_before(stamp("2026-12-05T00:00:00+02:00"))


def setup_case(tmp_path):
    body = b"%PDF-1.7 synthetic official decision"
    checksum = hashlib.sha256(body).hexdigest()
    path = tmp_path / checksum
    path.write_bytes(body)
    proof = {"sha256":checksum, "url":"https://energyandwater.gov.lb/fixture.pdf"}
    key = decision_id("2026-12-04", "257")
    decision = {"number":"257", "decision_date":"2026-12-04", "price":2121000,
                "original":{"evidence":proof},
                "effective":{"date":"2026-12-04","evidence":proof},
                "publication":{"date":"2026-12-04","evidence":proof}}
    case = dict(version=1,issuer="lb-moew",grade="gasoline_95",unit="LBP/20L",
                reviewer="Synthetic test", decisions=[decision],
                coverage=[{"from":"2026-12-03T23:00:00+02:00", "through":"2026-12-05T00:00:00+02:00",
                           "decision_keys":[key], "complete":True, "evidence":proof}])
    filename = tmp_path / "fixture.json"
    filename.write_text(json.dumps(case))
    return case, filename, path


def test_original_review_preserves_clock_precision(tmp_path):
    _, filename, _ = setup_case(tmp_path)
    result, bodies = authority_case(filename, tmp_path, stamp("2026-12-06T00:00:00Z"))
    assert len(bodies) == 1
    assert result["decisions"][0]["publication"] == {"date":"2026-12-04","timestamp":None}
    assert result["coverage"][0]["keys"] == ["lb-moew:2026:257:sp95"]


def test_no_complete_window_without_every_ordered_decision(tmp_path):
    case, filename, _ = setup_case(tmp_path)
    case["coverage"][0]["decision_keys"] = []
    filename.write_text(json.dumps(case))
    with pytest.raises(ValueError, match="roster"):
        authority_case(filename, tmp_path, stamp("2026-12-06T00:00:00Z"))


def test_missing_clock_and_corrupted_raw_body_fail(tmp_path):
    case, filename, path = setup_case(tmp_path)
    case["decisions"][0]["publication"].pop("date")
    filename.write_text(json.dumps(case))
    with pytest.raises(ValueError, match="explicit"):
        authority_case(filename, tmp_path, stamp("2026-12-06T00:00:00Z"))
    _, filename, path = setup_case(tmp_path)
    path.write_bytes(b"Corrupt body")
    with pytest.raises(ValueError, match="checksum"):
        authority_case(filename, tmp_path, stamp("2026-12-06T00:00:00Z"))
