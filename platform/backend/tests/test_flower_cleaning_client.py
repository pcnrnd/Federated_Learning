"""F3 사일로 앱 query.clean 핸들러 — 전달 폴더 원자 저장, deadline 대기·회신, not_participant."""
from __future__ import annotations

import json

import pytest

from flower_app import cleaning_client as client
from flower_app import cleaning_messages as msgs
from silo_sdk import cleaning_handoff as handoff

HASH = "a" * 64
RECIPE = {"name": "r", "version": "1.0.0", "steps": [{"type": "dedupe", "params": {}}]}


def config(deadline=100.0, dry_run=False):
    return msgs.request_config(
        job_id="job-1", generation=0, shards=[{"shard": 0, "silo_id": "silo-1", "attempt": "b" * 32}],
        recipe=RECIPE, recipe_hash=HASH, recipe_name="r", recipe_version="1.0.0", dataset_label="rows",
        partitions=4, parallelism=2, deadline=deadline, dry_run=dry_run)


RESULT = {"status": "completed", "dry_run": False, "rows_in": 30, "rows_out": 20,
          "step_counters": {"dedupe.removed": 10}, "recipe_hash": HASH, "output_id": "1" * 64,
          "output_hash": "2" * 64, "source_hash": "3" * 64, "schema_fingerprint": "4" * 64}


class Clock:
    """가짜 시계: sleep 때 시간이 가고, 정한 시각에 처리기가 결과를 쓴 것처럼 한다."""

    def __init__(self, inbox, write_at=None, result=RESULT):
        self.t, self.inbox, self.write_at, self.result, self.sleeps = 0.0, inbox, write_at, result, []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.t += seconds
        if self.write_at is not None and self.t >= self.write_at:
            [(identity, _)] = handoff.pending_requests(self.inbox)
            handoff.write_result(self.inbox, identity, self.result)
            self.write_at = None


def test_request_saved_atomically_then_waits_for_result(tmp_path):
    clock = Clock(tmp_path, write_at=3.0)
    metrics, result = client.clean_reply(config(), "silo-1", tmp_path, now=clock.now, sleep=clock.sleep)
    [path] = (tmp_path / handoff.REQUESTS).glob("*")
    assert path.suffix == ".json" and not list(tmp_path.rglob("*.pending"))
    saved = json.loads(path.read_bytes())
    assert saved["shard"] == 0 and saved["recipe"] == RECIPE and saved["silo_id"] == "silo-1"
    assert result["status"] == "completed" and result["output-hash"] == "2" * 64
    assert metrics == {"rows-in": 30, "rows-out": 20, "step:dedupe.removed": 10}
    assert clock.t == 3.0 and max(clock.sleeps) <= client.POLL_SECONDS
    assert msgs.parse_reply(metrics, result)["shard_index"] == 0


def test_deadline_passes_without_result_is_retryable_timeout(tmp_path):
    clock = Clock(tmp_path)
    metrics, result = client.clean_reply(config(deadline=2.0), "silo-1", tmp_path,
                                         now=clock.now, sleep=clock.sleep)
    assert result["error"] == "timeout" and result["retryable"] is True and metrics == {}
    assert clock.t == 2.0  # deadline을 넘겨 기다리지 않는다


def test_same_request_again_returns_same_saved_result(tmp_path):
    clock = Clock(tmp_path, write_at=1.0)
    first = client.clean_reply(config(), "silo-1", tmp_path, now=clock.now, sleep=clock.sleep)
    again = client.clean_reply(config(deadline=500.0), "silo-1", tmp_path,
                               now=clock.now, sleep=pytest.fail)  # 결과가 있으면 기다리지 않는다
    assert first == again
    assert len(list((tmp_path / handoff.REQUESTS).glob("*.json"))) == 1


def test_not_participant_writes_nothing(tmp_path):
    inbox = tmp_path / "inbox"
    metrics, result = client.clean_reply(config(), "silo-9", inbox, sleep=pytest.fail)
    assert result == {"silo-id": "silo-9", "job-id": "job-1", "status": "not_participant"}
    assert metrics == {} and not inbox.exists()


def test_bad_request_is_invalid_and_not_saved(tmp_path):
    body = {**config(), "rows": "[]"}
    inbox = tmp_path / "inbox"
    _, result = client.clean_reply(body, "silo-1", inbox, sleep=pytest.fail)
    assert result["error"] == "invalid_request" and result["retryable"] is False
    assert not inbox.exists()


def test_inbox_unavailable_is_retryable(tmp_path):
    blocked = tmp_path / "inbox"
    blocked.write_text("not a folder")
    _, result = client.clean_reply(config(), "silo-1", blocked, sleep=pytest.fail)
    assert result["error"] == "inbox_unavailable" and result["retryable"] is True


def test_broken_result_file_is_not_retried(tmp_path):
    identity = handoff.write_request(tmp_path, msgs.own_request(config(), "silo-1"))
    handoff.result_path(tmp_path, identity).parent.mkdir(parents=True)
    handoff.result_path(tmp_path, identity).write_text("{}")
    _, result = client.clean_reply(config(), "silo-1", tmp_path, sleep=pytest.fail)
    assert result["error"] == "cleaning_failed" and result["retryable"] is False


def test_unreadable_result_is_inbox_unavailable(tmp_path, monkeypatch):
    def broken(*_):
        raise PermissionError("denied")
    monkeypatch.setattr(handoff, "read_result", broken)
    _, result = client.clean_reply(config(), "silo-1", tmp_path, sleep=pytest.fail)
    assert result["error"] == "inbox_unavailable"


def test_flower_routes_query_clean_to_handler(tmp_path, monkeypatch):
    pytest.importorskip("flwr")
    from flwr.app import ConfigRecord, Context, Message, RecordDict
    from flwr.supercore.task_identity import TaskIdentity

    from flower_app import client_app

    TaskIdentity.run_id = TaskIdentity.node_id = TaskIdentity.task_id = 1  # 앱 안처럼 메시지를 만든다
    monkeypatch.setenv("SILO_ID", "silo-9")
    monkeypatch.setenv(handoff.INBOX_ENV, str(tmp_path))
    incoming = Message(RecordDict({"config": ConfigRecord(config())}), dst_node_id=7,
                       message_type=msgs.MESSAGE_TYPE, group_id="job-1", ttl=120)
    incoming.metadata.__dict__["_message_id"] = incoming.object_id  # 받은 메시지처럼 ID를 둔다
    incoming.metadata.__dict__["_src_node_id"] = 1
    context = Context(run_id=1, node_id=7, node_config={}, state=RecordDict(), run_config={})
    reply = client_app.app(incoming, context)  # Flower가 query.clean을 등록 핸들러로 보낸다
    assert reply.metadata.message_type == "query.clean" and reply.metadata.group_id == "job-1"
    assert dict(reply.content["result"]) == {"silo-id": "silo-9", "job-id": "job-1",
                                             "status": "not_participant"}
