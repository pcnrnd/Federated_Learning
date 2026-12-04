"""F1 query.clean 약속 — 요청·회신 왕복 값이 같고, 원시 행을 담는 칸이 없다."""
from __future__ import annotations

import json

import pytest

from flower_app import cleaning_messages as msgs
from silo_sdk import cleaning_handoff as handoff

HASH = "a" * 64
ATTEMPT = "b" * 32
RECIPE = {"name": "r", "version": "1.0.0", "steps": [{"type": "dedupe", "params": {}}]}
SHARDS = [{"shard": 0, "silo_id": "silo-1", "attempt": ATTEMPT},
          {"shard": 1, "silo_id": "silo-2", "attempt": "c" * 32}]


def config(**overrides):
    values = dict(job_id="job-1", generation=2, shards=SHARDS, recipe=RECIPE, recipe_hash=HASH,
                  recipe_name="r", recipe_version="1.0.0", dataset_label="rows", partitions=4,
                  parallelism=2, deadline=1000.0, dry_run=False)
    return msgs.request_config(**{**values, **overrides})


def completed(**overrides):
    return {"status": "completed", "dry_run": False, "rows_in": 120, "rows_out": 100,
            "step_counters": {"dedupe.removed": 20}, "recipe_hash": HASH, "output_id": "1" * 64,
            "output_hash": "2" * 64, "source_hash": "3" * 64, "schema_fingerprint": "4" * 64,
            **overrides}


def test_request_round_trip_picks_own_shard():
    body = config()
    assert set(body) == msgs.REQUEST_KEYS
    assert all(isinstance(v, (str, int, float, bool)) for v in body.values())  # ConfigRecord 값
    request = msgs.own_request(body, "silo-2")
    assert request == {"job_id": "job-1", "generation": 2, "shard": 1, "attempt": "c" * 32,
                       "silo_id": "silo-2", "recipe": RECIPE, "recipe_hash": HASH,
                       "recipe_name": "r", "recipe_version": "1.0.0", "dataset_label": "rows",
                       "partitions": 4, "parallelism": 2, "deadline": 1000.0, "dry_run": False}
    assert msgs.own_request(body, "silo-9") is None


def test_message_metadata_rules():
    assert msgs.MESSAGE_TYPE == "query.clean" and msgs.ACTION == "clean"
    assert msgs.message_ttl(1000.0, now=900.0) == 160.0  # deadline까지 100초 + 60초
    assert msgs.message_ttl(1000.0, now=2000.0) == 60.0


@pytest.mark.parametrize("change", [
    lambda c: c.pop("deadline"),
    lambda c: c.update(rows="[]"),  # 약속 밖 칸(원시 행)은 받지 않는다
    lambda c: c.update(shards="not json"),
    lambda c: c.update(shards=json.dumps({"silo_id": "silo-1"})),
    lambda c: c.update(shards=json.dumps(SHARDS + [SHARDS[0]])),
    lambda c: c.update(**{"recipe-hash": "short"}),
    lambda c: c.update(**{"dry-run": "yes"}),
    lambda c: c.update(generation=True),
])
def test_bad_request_is_rejected(change):
    body = config()
    change(body)
    with pytest.raises(ValueError):
        msgs.own_request(body, "silo-1")


def test_request_config_checks_before_sending():
    with pytest.raises(ValueError):
        config(shards=[{"shard": 0, "silo_id": "silo-1", "attempt": "x"}])


def test_completed_reply_round_trip():
    request = msgs.own_request(config(), "silo-1")
    metrics, result = msgs.result_reply(request, completed())
    assert set(result) <= msgs.RESULT_KEYS
    assert all(isinstance(v, (int, float)) for v in metrics.values())  # MetricRecord 값
    assert msgs.parse_reply(metrics, result) == {
        "silo_id": "silo-1", "job_id": "job-1", "status": "completed", "generation": 2,
        "shard_index": 0, "attempt_id": ATTEMPT, "dry_run": False, "recipe_hash": HASH,
        "rows_in": 120, "rows_out": 100, "step_counters": {"dedupe.removed": 20},
        "output_id": "1" * 64, "output_hash": "2" * 64, "source_hash": "3" * 64,
        "schema_fingerprint": "4" * 64}


def test_dry_run_reply_has_counts_only():
    request = msgs.own_request(config(dry_run=True), "silo-1")
    dry = {k: v for k, v in completed(dry_run=True).items() if k not in handoff.OUTPUT_FIELDS}
    metrics, result = msgs.result_reply(request, dry)
    parsed = msgs.parse_reply(metrics, result)
    assert parsed["dry_run"] is True and not set(handoff.OUTPUT_FIELDS) & set(parsed)
    with pytest.raises(ValueError):  # 시험 실행 결과에 출력 해시가 끼면 약속 위반
        handoff.validate_result(completed(dry_run=True))
    assert handoff.hide_small({"a": 0, "b": 3, "c": 10}) == {"a": 0, "b": handoff.DRY_RUN_HIDDEN, "c": 10}


@pytest.mark.parametrize("code", sorted(handoff.NON_RETRYABLE | handoff.RETRYABLE))
def test_error_codes_carry_retryable(code):
    request = msgs.own_request(config(), "silo-1")
    metrics, result = msgs.error_reply(request, code)
    parsed = msgs.parse_reply(metrics, result)
    assert parsed["error"] == code and parsed["retryable"] is (code in handoff.RETRYABLE)
    assert not handoff.NON_RETRYABLE & handoff.RETRYABLE
    assert {"recipe_hash_mismatch", "invalid_recipe"} <= handoff.NON_RETRYABLE
    assert "timeout" in handoff.RETRYABLE


def test_failed_result_file_reply_drops_message():
    request = msgs.own_request(config(), "silo-1")
    failed = {"status": "failed", "dry_run": False, "rows_in": 0, "rows_out": 0, "step_counters": {},
              "recipe_hash": HASH, "error": "invalid_recipe", "retryable": False, "message": "허용값 밖"}
    _, result = msgs.result_reply(request, failed)
    assert result["error"] == "invalid_recipe" and "message" not in result
    with pytest.raises(ValueError):
        msgs.error_reply(request, "made_up")


def test_not_participant_reply():
    metrics, result = msgs.not_participant_reply("silo-9", "job-1")
    assert msgs.parse_reply(metrics, result) == {"silo_id": "silo-9", "job_id": "job-1",
                                                 "status": "not_participant"}


@pytest.mark.parametrize("change", [
    lambda m, r: r.update(rows="[]"),
    lambda m, r: m.update(sample=1.0),
    lambda m, r: r.update(shard="0"),
    lambda m, r: r.update(attempt=None),
    lambda m, r: r.pop("output-hash"),
    lambda m, r: r.update(retryable=True),
])
def test_bad_reply_is_rejected(change):
    request = msgs.own_request(config(), "silo-1")
    metrics, result = msgs.result_reply(request, completed())
    change(metrics, result)
    with pytest.raises(ValueError):
        msgs.parse_reply(metrics, result)


def test_no_raw_row_fields_anywhere():
    names = {*msgs.REQUEST_KEYS, *msgs.RESULT_KEYS, *msgs.METRIC_KEYS}
    assert not names & {"rows", "data", "records", "values", "path", "message", "exception"}


def test_handoff_files_are_atomic_and_idempotent(tmp_path):
    request = msgs.own_request(config(), "silo-1")
    identity = handoff.write_request(tmp_path, request)
    assert identity == handoff.request_id({**request, "deadline": 5.0})  # 재전송도 같은 요청
    assert handoff.write_request(tmp_path, request) == identity
    assert handoff.pending_requests(tmp_path) == [(identity, handoff.request_path(tmp_path, identity))]
    assert not list(tmp_path.rglob("*.pending"))
    assert handoff.read_result(tmp_path, identity) is None
    handoff.write_result(tmp_path, identity, completed())
    assert handoff.read_result(tmp_path, identity)["output_hash"] == "2" * 64
    assert handoff.pending_requests(tmp_path) == []
    other = handoff.result_path(tmp_path, "f" * 64)
    other.write_bytes(handoff.encoded({**completed(), "request_id": identity}))
    with pytest.raises(ValueError):
        handoff.read_result(tmp_path, "f" * 64)


def test_handoff_inbox_from_env(monkeypatch):
    monkeypatch.delenv(handoff.INBOX_ENV, raising=False)
    assert str(handoff.inbox_dir()).replace("\\", "/") == handoff.DEFAULT_INBOX
    monkeypatch.setenv(handoff.INBOX_ENV, "/tmp/x")
    assert str(handoff.inbox_dir()).replace("\\", "/") == "/tmp/x"


@pytest.mark.parametrize("bad", [
    {"status": "done"},
    {**completed(), "dry_run": "no"},
    {**completed(), "rows": []},
    {**completed(), "step_counters": {"a": "1"}},
    {**completed(), "rows_in": 1.5},
    {**completed(), "output_hash": "x"},
    {"status": "failed", "dry_run": False, "rows_in": 0, "rows_out": 0, "step_counters": {},
     "recipe_hash": HASH, "error": "timeout", "retryable": False},
])
def test_bad_result_file_is_rejected(bad):
    with pytest.raises(ValueError):
        handoff.validate_result(bad)
