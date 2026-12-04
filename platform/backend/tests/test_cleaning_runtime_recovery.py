"""G2-F4: 마지막 몫 보고의 저장 중단 복구 (중앙 상태 모델).

사일로 REST 실행기(G2-F1~F3: 점유·취소·오류 분류) 시험은 3단계에서 REST 정제와 함께 지웠다.
"""
from __future__ import annotations

import importlib

import pytest

from config.server_manager import save_servers
from models.cleaning_schemas import CleaningJobCreate, CleaningRecipeRequest, ShardReport
from models.federated_schemas import SiloGroupRequest, TrainingRoundCreate
from services import cleaning_execution as runtime, cleaning_job_service as jobs
from services import cleaning_recipe_service as recipes, silo_group_service
from silo_sdk import synthetic


@pytest.fixture(autouse=True)
def seed(tmp_path):
    save_servers({"silo-1": {"base_url": "tcp://silo-1:2375", "role": "client"}})
    silo_group_service.create_group(SiloGroupRequest(group_id="g", member_node_ids=["silo-1"]))
    recipes.register_recipe(CleaningRecipeRequest(name="r", version="1.0.0",
        steps=synthetic.HVC_STEPS, mapping=synthetic.HVC_MAPPING))
    synthetic.write_sources("silo-1", tmp_path)


def create(identity):
    return jobs.create_job(CleaningJobCreate(job_id=identity, recipe_name="r",
        recipe_version="1.0.0", group_id="g", dataset_label="silo-sources"))


@pytest.mark.parametrize("recovery", ["tick", "same_report"])
def test_G2_F4_interrupted_legacy_last_save_recovers_without_recleaning(recovery, tmp_path, monkeypatch):
    create("j")
    token = runtime.start("j", 0, "silo-1").shards[0].attempt_id
    payload = ShardReport(job_id="j", shard_index=0, silo_id="silo-1", attempt_id=token,
        rows_in=10, rows_out=8, step_counters={"excluded": 2}, started_at="t", completed_at="t",
        schema_fingerprint="a" * 64, output_id="b" * 64, output_hash="c" * 64,
        source_hash="d" * 64, recipe_hash="e" * 64)
    original = jobs._save
    def interrupt(finalized):
        # 이전 두 단계 저장 중 첫 저장만 남은 중단 상태를 명시적으로 만든다.
        original(finalized.model_copy(update={"status": "pending", "total_rows_in": 0,
            "total_rows_out": 0, "aggregated_counters": {}}))
        raise OSError("last shard persisted; final publication interrupted")
    monkeypatch.setattr(jobs, "_save", interrupt)
    with pytest.raises(OSError):
        runtime.report(payload)
    importlib.reload(jobs)
    assert jobs.get_job("j").status == "pending"
    if recovery == "tick":
        runtime.tick()
    else:
        runtime.report(payload)
    final = jobs.get_job("j")
    assert final.status == "completed" and final.total_rows_in == 10 and final.total_rows_out == 8
    assert final.aggregated_counters == {"excluded": 2} and not final.events
    assert final.shards[0].output_id == "b" * 64 and final.shards[0].output_hash == "c" * 64
    runtime.tick()
    assert runtime.report(payload).model_dump() == jobs.get_job("j").model_dump()
    from services import model_registry, training_round_service
    from models.packaging_schemas import ModelRegisterRequest
    weights = tmp_path / "model.pt"
    weights.write_bytes(b"test-only")
    model_registry.register_model(ModelRegisterRequest(name="m", version="1.0.0",
        framework="pytorch", weights_path=str(weights)))
    round_entry = training_round_service.create_round(TrainingRoundCreate(model_name="m", version="1.0.0",
        group_id="g", cleaning_job_id="j", min_contributions=1))
    assert round_entry.cleaning_snapshot["silo-1"]["output_hash"] == "c" * 64


def test_G2_F4_last_report_publishes_shard_and_terminal_job_in_one_save(monkeypatch):
    create("j")
    shard = runtime.start("j", 0, "silo-1").shards[0]
    calls = []
    original = jobs._save
    def observed(job):
        calls.append(job.model_dump())
        original(job)
    monkeypatch.setattr(jobs, "_save", observed)
    runtime.report(ShardReport(job_id="j", shard_index=0, silo_id="silo-1", attempt_id=shard.attempt_id,
        rows_in=0, rows_out=0, started_at="t", completed_at="t", error="permanent"))
    assert len(calls) == 1 and calls[0]["status"] == "failed"
    assert calls[0]["shards"][0]["status"] == "failed" and len(calls[0]["events"]) == 1
    runtime.tick()
    assert len(jobs.get_job("j").events) == 1
