"""Flower 정제 전달 중앙 쪽 (계획 F2) — 노드마다 query.clean, 회신을 몫 보고 검증·실패 모델로

flwr 없이 돈다: ServerApp 정제 분기(cleaning_server.run)를 가짜 Grid로 돌려 result.json을 쓰고,
백엔드 tick(flower_cleaning)이 그 결과를 기존 몫 보고 검증에 넣는지 본다.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from config.server_manager import save_servers
from flower_app import cleaning_messages as messages
from flower_app import cleaning_server
from models.cleaning_schemas import CleaningJobCreate, CleaningRecipeRequest, CleaningStep
from models.federated_schemas import SiloGroupRequest
from services import (
    cleaning_job_service,
    cleaning_recipe_service,
    flower_cleaning,
    flower_engine,
    silo_group_service,
)

SILOS = ["silo-1", "silo-2"]
SHA = "a" * 64


class FakeMessage(SimpleNamespace):
    def has_error(self) -> bool:
        return self.error is not None


class FakeGrid:
    """노드 번호 → 사일로. behave(silo, request) → 결과 파일 dict | 'error' | None(회신 없음)"""

    def __init__(self, behave, extra_nodes=()):
        self.nodes = {i + 1: silo for i, silo in enumerate([*SILOS, *extra_nodes])}
        self.behave = behave
        self.sent: list[tuple] = []

    def get_node_ids(self):
        return list(self.nodes)

    def send_and_receive(self, outgoing, timeout):
        self.sent.extend(outgoing)
        replies = []
        for config, node, _ttl, _group in outgoing:
            silo = self.nodes[node]
            request = messages.own_request(config, silo)
            if request is None:
                metrics, result = messages.not_participant_reply(silo, config["job-id"])
            else:
                outcome = self.behave(silo, request)
                if outcome is None:
                    continue
                if outcome == "error":
                    replies.append(FakeMessage(metadata=SimpleNamespace(src_node_id=node),
                                               error=SimpleNamespace(code=3), content={}))
                    continue
                metrics, result = (messages.error_reply(request, outcome) if isinstance(outcome, str)
                                   else messages.result_reply(request, outcome))
            replies.append(FakeMessage(metadata=SimpleNamespace(src_node_id=node), error=None,
                                       content={"metrics": metrics, "result": result}))
        return replies


def completed(request: dict, *, recipe_hash: str | None = None) -> dict:
    return {"status": "completed", "dry_run": False, "rows_in": 10, "rows_out": 8,
            "step_counters": {"drop_nulls": 2}, "recipe_hash": recipe_hash or request["recipe_hash"],
            "output_id": SHA, "output_hash": "b" * 64, "source_hash": "c" * 64,
            "schema_fingerprint": "d" * 64}


@pytest.fixture()
def world(tmp_path, monkeypatch):
    save_servers({s: {"base_url": f"tcp://{s}:2375", "label": s, "type": "remote", "role": "client",
                      "tls": False} for s in SILOS})
    silo_group_service.create_group(SiloGroupRequest(group_id="g1", member_node_ids=SILOS))
    cleaning_recipe_service.register_recipe(CleaningRecipeRequest(
        name="r", version="1.0.0", steps=[CleaningStep(type="drop_nulls", params={"columns": ["x"]})]))
    cleaning_job_service.create_job(CleaningJobCreate(
        job_id="j1", recipe_name="r", recipe_version="1.0.0", group_id="g1",
        dataset_label="d", retry_backoff_seconds=0))
    monkeypatch.setenv(flower_engine.ENV_SUPERLINK, "superlink:8000")
    monkeypatch.setenv(flower_engine.ENV_EXCHANGE, str(tmp_path / "exchange"))
    monkeypatch.delenv(flower_cleaning.ENV_TRANSPORT, raising=False)
    monkeypatch.setattr(flower_engine, "_busy", lambda: False)
    monkeypatch.setattr(flower_engine, "run_status", lambda run_id: ("finished:completed", ""))
    state = SimpleNamespace(grid=None, runs=0, behave=lambda silo, request: completed(request))

    def fake_submit(round_dir: Path, payload: dict) -> int:
        """ServerApp 정제 분기를 그대로 돌려 result.json을 쓴다 (SuperLink 대신)."""
        state.runs += 1
        round_dir.mkdir(parents=True, exist_ok=True)
        state.grid = FakeGrid(state.behave, getattr(state, "extra", ()))
        result = cleaning_server.run(state.grid, payload, state.grid.get_node_ids(),
                                     lambda config, node, ttl, group: (config, node, ttl, group))
        (round_dir / "result.json").write_text(json.dumps(result), encoding="utf-8")
        return state.runs

    monkeypatch.setattr(flower_engine, "submit_dir", fake_submit)
    return state


def _shards():
    return cleaning_job_service.get_job("j1").shards


def _run_until_settled(limit=10):
    for _ in range(limit):
        flower_cleaning.tick()
        if cleaning_job_service.get_job("j1").status in ("completed", "failed", "partial"):
            return


@pytest.mark.unit
def test_every_node_gets_query_clean_and_replies_complete_the_job(world):
    world.extra = ("silo-9",)  # 몫 없는 노드는 not_participant로 답하고 무시된다

    assert flower_cleaning.tick() == ["j1"]  # 제출
    assert cleaning_job_service.get_job("j1").flower_run_id == 1
    assert flower_cleaning.tick() == ["j1"]  # 다음 tick: 실행 끝 확인 → 회신 반영

    job = cleaning_job_service.get_job("j1")
    assert job.status == "completed" and job.flower_run_id is None
    assert [(s.status, s.attempt, s.output_id, s.rows_out) for s in job.shards] == [
        ("completed", 1, SHA, 8)] * 2
    assert len(world.grid.sent) == 3
    for config, _node, ttl, group in world.grid.sent:
        assert group == "j1" and ttl > messages.TTL_MARGIN_SECONDS
        assert config["recipe-hash"] == job.recipe_hash
        assert set(config) == messages.REQUEST_KEYS


@pytest.mark.unit
@pytest.mark.parametrize("outcome", ["timeout", "inbox_unavailable", "execution_interrupted", None],
                         ids=["timeout", "inbox", "interrupted", "no-reply"])
def test_retryable_failures_retry_up_to_three_attempts(world, outcome):
    world.behave = lambda silo, request: completed(request) if silo == "silo-1" else outcome

    _run_until_settled()

    shards = _shards()
    assert shards[0].status == "completed" and shards[0].attempt == 1
    assert (shards[1].status, shards[1].attempt) == ("failed", 3)
    assert world.runs == 3
    assert cleaning_job_service.get_job("j1").status == "partial"


@pytest.mark.unit
@pytest.mark.parametrize("outcome", ["recipe_hash_mismatch", "invalid_recipe", "cleaning_failed"])
def test_non_retryable_failures_stop_after_one_attempt(world, outcome):
    world.behave = lambda silo, request: completed(request) if silo == "silo-1" else outcome

    _run_until_settled()

    assert (_shards()[1].status, _shards()[1].attempt, _shards()[1].error) == ("failed", 1, outcome)
    assert world.runs == 1


@pytest.mark.unit
def test_success_reply_with_other_recipe_hash_is_rejected_without_retry(world):
    world.behave = lambda silo, request: completed(request, recipe_hash="e" * 64)

    _run_until_settled()

    assert [(s.status, s.attempt, s.error) for s in _shards()] == [
        ("failed", 1, "recipe_hash_mismatch")] * 2


@pytest.mark.unit
def test_client_error_message_counts_as_no_reply(world):
    world.behave = lambda silo, request: completed(request) if silo == "silo-1" else "error"

    flower_cleaning.tick()
    flower_cleaning.tick()

    assert (_shards()[1].status, _shards()[1].error) == ("retry_wait", "timeout")


@pytest.mark.unit
def test_rest_transport_leaves_cleaning_to_http_path(world, monkeypatch):
    monkeypatch.setenv(flower_cleaning.ENV_TRANSPORT, "rest")

    assert flower_cleaning.tick() == []
    assert world.runs == 0 and [s.status for s in _shards()] == ["pending"] * 2


@pytest.mark.unit
def test_unknown_transport_is_an_error(world, monkeypatch):
    monkeypatch.setenv(flower_cleaning.ENV_TRANSPORT, "http")

    with pytest.raises(ValueError):
        flower_cleaning.tick()


@pytest.mark.unit
def test_recipe_changed_after_pin_is_not_sent(world):
    from config.cleaning_manager import load_recipes, save_recipes

    raw = load_recipes()
    raw["r"]["1.0.0"]["steps"][0]["params"]["columns"] = ["y"]
    save_recipes(raw)

    flower_cleaning.tick()

    assert world.runs == 0
    assert [(s.status, s.error) for s in _shards()] == [("failed", "invalid_recipe")] * 2


@pytest.mark.unit
def test_busy_superlink_or_missing_address_submits_nothing(world, monkeypatch):
    monkeypatch.setattr(flower_engine, "_busy", lambda: True)
    flower_cleaning.tick()
    monkeypatch.setattr(flower_engine, "_busy", lambda: False)
    monkeypatch.delenv(flower_engine.ENV_SUPERLINK)
    flower_cleaning.tick()

    assert world.runs == 0 and [s.status for s in _shards()] == ["pending"] * 2


@pytest.mark.unit
def test_running_submission_waits_then_times_out(world, monkeypatch):
    monkeypatch.setattr(flower_engine, "run_status", lambda run_id: ("running", ""))
    stopped = []
    monkeypatch.setattr(flower_engine, "stop_run", stopped.append)
    world.behave = lambda silo, request: None
    flower_cleaning.tick()
    assert flower_cleaning.tick() == [] and cleaning_job_service.get_job("j1").flower_run_id == 1

    monkeypatch.setattr(flower_cleaning, "RUN_MARGIN_SECONDS", -10_000.0)
    flower_cleaning.tick()

    assert stopped == [1]
    assert [s.status for s in _shards()] == ["retry_wait"] * 2


@pytest.mark.unit
def test_summarize_drops_duplicates_and_unexpected_replies():
    request = {"job_id": "j1", "generation": 0, "config": {"shards": json.dumps([
        {"shard": 0, "silo_id": "silo-1", "attempt": "1" * 32},
        {"shard": 1, "silo_id": "silo-2", "attempt": "2" * 32}])}}
    good = {"job_id": "j1", "silo_id": "silo-1", "status": "completed", "shard_index": 0,
            "attempt_id": "1" * 32}

    result = cleaning_server.summarize(request, [
        ("node-1", good, None), ("node-1", dict(good), None),
        ("node-2", {**good, "silo_id": "silo-2", "attempt_id": "9" * 32}, None),
        ("node-3", None, "invalid_reply"),
        ("node-4", {"job_id": "j1", "silo_id": "silo-7", "status": "not_participant"}, None)])

    assert result["replies"] == [good]
    assert result["errors"] == {"silo-1": "duplicate_reply", "silo-2": "unexpected_reply",
                                "node-3": "invalid_reply"}
    assert result["missing"] == ["silo-2"]


@pytest.mark.unit
def test_dry_run_reply_is_not_a_shard_report(world):
    from fastapi import HTTPException

    from services import cleaning_execution

    with pytest.raises(HTTPException) as exc:
        cleaning_execution.apply_flower_reply({"dry_run": True, "job_id": "j1"})
    assert exc.value.status_code == 422


@pytest.mark.unit
def test_flower_engine_tick_runs_cleaning_even_without_training_rounds(world):
    assert flower_engine.tick() == ["j1"]
    assert flower_engine.tick() == ["j1"]
    assert cleaning_job_service.get_job("j1").status == "completed"
