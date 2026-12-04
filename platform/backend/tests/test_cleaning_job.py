"""정제 잡 오케스트레이션 테스트"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from config.server_manager import save_servers
from models.cleaning_schemas import (
    CleaningJobCreate,
    CleaningRecipeRequest,
    CleaningStep,
    ShardReport,
)
from models.federated_schemas import SiloGroupRequest
from config import cleaning_manager
from services import (
    cleaning_execution,
    cleaning_job_service,
    cleaning_recipe_service,
    silo_group_service,
)


@pytest.fixture(autouse=True)
def _seed():
    save_servers(
        {
            "silo-1": {
                "base_url": "tcp://localhost:2371",
                "label": "silo-1",
                "type": "remote",
                "role": "client",
                "tls": False,
            },
            "silo-2": {
                "base_url": "tcp://localhost:2372",
                "label": "silo-2",
                "type": "remote",
                "role": "client",
                "tls": False,
            },
        }
    )
    silo_group_service.create_group(
        SiloGroupRequest(group_id="g1", member_node_ids=["silo-1", "silo-2"])
    )
    cleaning_recipe_service.register_recipe(
        CleaningRecipeRequest(
            name="hospital",
            version="1.0.0",
            steps=[CleaningStep(type="drop_nulls", params={"columns": ["age"]})],
        )
    )


def _create_job() -> str:
    job = cleaning_job_service.create_job(
        CleaningJobCreate(
            job_id="j1",
            recipe_name="hospital",
            recipe_version="1.0.0",
            group_id="g1",
            dataset_label="patients_2026",
        )
    )
    return job.job_id


def _report(silo_id: str, shard: int, rows_in: int, rows_out: int) -> ShardReport:
    return ShardReport(
        job_id="j1",
        shard_index=shard,
        silo_id=silo_id,
        rows_in=rows_in,
        rows_out=rows_out,
        step_counters={"drop_nulls": rows_in - rows_out},
        started_at="2026-05-14T00:00:00Z",
        completed_at="2026-05-14T00:01:00Z",
    )


def _accept(report: ShardReport):
    """Flower 경로처럼 몫을 시작해 받은 attempt로 보고한다(시작 안 한 몫이면 먼저 시작)."""
    shard = cleaning_job_service.get_job(report.job_id).shards[report.shard_index]
    if shard.status != "running":
        shard = cleaning_execution.start(report.job_id, report.shard_index, report.silo_id).shards[
            report.shard_index]
    return cleaning_execution.report(report.model_copy(update={"attempt_id": shard.attempt_id}))


@pytest.mark.unit
def test_create_job_assigns_one_shard_per_member():
    _create_job()
    job = cleaning_job_service.get_job("j1")

    assert len(job.shards) == 2
    assert {s.silo_id for s in job.shards} == {"silo-1", "silo-2"}
    assert {s.shard_index for s in job.shards} == {0, 1}
    assert all(s.status == "pending" for s in job.shards)


@pytest.mark.unit
def test_create_job_requires_existing_recipe():
    with pytest.raises(HTTPException) as exc:
        cleaning_job_service.create_job(
            CleaningJobCreate(
                job_id="j-bad",
                recipe_name="ghost",
                recipe_version="1.0.0",
                group_id="g1",
                dataset_label="x",
            )
        )
    assert exc.value.status_code == 404


@pytest.mark.unit
def test_start_shard_only_by_assigned_silo():
    _create_job()
    with pytest.raises(HTTPException) as exc:
        cleaning_execution.start("j1", 0, "silo-2")  # 잘못된 사일로
    assert exc.value.status_code == 403


@pytest.mark.unit
def test_report_rejects_rows_out_greater_than_in():
    _create_job()
    with pytest.raises(HTTPException) as exc:
        _accept(
            ShardReport(
                job_id="j1",
                shard_index=0,
                silo_id="silo-1",
                rows_in=100,
                rows_out=200,
                started_at="2026-05-14T00:00:00Z",
                completed_at="2026-05-14T00:01:00Z",
            )
        )
    assert exc.value.status_code == 400


@pytest.mark.unit
def test_report_without_current_attempt_is_rejected():
    _create_job()
    cleaning_execution.start("j1", 0, "silo-1")
    for token in (None, "other"):
        with pytest.raises(HTTPException) as exc:
            cleaning_execution.report(_report("silo-1", 0, 10, 8).model_copy(update={"attempt_id": token}))
        assert exc.value.status_code == 409


@pytest.mark.unit
def test_unchanged_ledger_is_not_reparsed(monkeypatch):
    _create_job()
    parses = []
    original = cleaning_job_service.load_jobs
    monkeypatch.setattr(cleaning_job_service, "load_jobs", lambda: parses.append(1) or original())
    cleaning_job_service.list_jobs()
    cleaning_job_service.list_jobs()
    cleaning_job_service.get_job("j1")
    assert len(parses) <= 1
    cleaning_execution.start("j1", 0, "silo-1")  # 쓰기 뒤에는 새 내용을 읽는다.
    assert cleaning_job_service.get_job("j1").shards[0].status == "running"
    raw = cleaning_manager.JOBS_FILE.read_text(encoding="utf-8")
    cleaning_manager.JOBS_FILE.write_text(raw.replace("status: running", "status: pending"),
                                         encoding="utf-8")  # 외부 교체도 감지한다.
    assert cleaning_job_service.get_job("j1").shards[0].status == "pending"

    def broken_save(_data):
        raise OSError("disk full")
    monkeypatch.setattr(cleaning_job_service, "save_jobs", broken_save)
    changed = cleaning_job_service.get_job("j1").model_copy(update={"status": "failed"})
    try:
        cleaning_job_service._save(changed)
    except OSError:
        pass
    assert cleaning_job_service.get_job("j1").status == "pending"  # 실패한 쓰기가 캐시를 오염시키지 않는다.


@pytest.mark.unit
def test_full_job_completes_after_all_shards_report():
    _create_job()
    cleaning_execution.start("j1", 0, "silo-1")
    cleaning_execution.start("j1", 1, "silo-2")
    _accept(_report("silo-1", 0, 1000, 950))
    final = _accept(_report("silo-2", 1, 800, 700))

    assert final.status == "completed"
    assert final.total_rows_in == 1800
    assert final.total_rows_out == 1650
    assert final.aggregated_counters["drop_nulls"] == 150


@pytest.mark.unit
def test_partial_status_when_one_shard_fails():
    _create_job()
    cleaning_execution.start("j1", 0, "silo-1")
    cleaning_execution.start("j1", 1, "silo-2")
    _accept(_report("silo-1", 0, 100, 90))
    failed_report = _report("silo-2", 1, 100, 100).model_copy(
        update={"error": "disk full"}
    )
    final = _accept(failed_report)

    assert final.status == "partial"
    assert final.shards[1].status == "failed"
    assert final.shards[1].error == "disk full"


# ---------- 스키마 지문 비교 (F3) ----------

FP_A = "a" * 64
FP_B = "b" * 64


def _fp_report(silo_id: str, shard: int, fingerprint: str | None) -> ShardReport:
    base = _report(silo_id, shard, 10, 8).model_dump()
    return ShardReport.model_validate({**base, "schema_fingerprint": fingerprint})


@pytest.mark.unit
def test_report_stores_schema_fingerprint():
    _create_job()
    job = _accept(_fp_report("silo-1", 0, FP_A))

    assert job.shards[0].schema_fingerprint == FP_A


@pytest.mark.unit
def test_schema_fingerprint_must_be_sha256_hex():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _fp_report("silo-1", 0, "E00123")  # 원본 값 같은 문자열은 지문이 아니다


@pytest.mark.unit
def test_schema_consistency_matches_identical_fingerprints():
    _create_job()
    _accept(_fp_report("silo-1", 0, FP_A))

    waiting = cleaning_job_service.schema_consistency("j1")
    assert waiting.consistent is None
    assert waiting.missing == ["silo-2"]

    _accept(_fp_report("silo-2", 1, FP_A))
    result = cleaning_job_service.schema_consistency("j1")

    assert result.consistent is True
    assert result.groups == {FP_A: ["silo-1", "silo-2"]}
    assert result.missing == []


@pytest.mark.unit
def test_schema_consistency_flags_mismatch():
    _create_job()
    _accept(_fp_report("silo-1", 0, FP_A))
    _accept(_fp_report("silo-2", 1, FP_B))

    result = cleaning_job_service.schema_consistency("j1")

    assert result.consistent is False
    assert result.groups == {FP_A: ["silo-1"], FP_B: ["silo-2"]}
    assert result.fingerprints == {"silo-1": FP_A, "silo-2": FP_B}


@pytest.mark.unit
def test_schema_consistency_api(monkeypatch):
    from fastapi.testclient import TestClient

    from cleaning_main import app

    _create_job()
    _accept(_fp_report("silo-1", 0, FP_A))
    _accept(_fp_report("silo-2", 1, FP_A))

    body = TestClient(app).get("/api/cleaning-jobs/j1/schema-consistency").json()

    assert body["consistent"] is True
    assert body["fingerprints"] == {"silo-1": FP_A, "silo-2": FP_A}
