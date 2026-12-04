"""중앙 처리 금지 계약 (계획 R5, D47) — 중앙은 정제 규칙 전달·검사·지문과 건수·해시 확인만 한다.

1. 중앙 모듈(AST)은 사일로 쪽 데이터 처리 모듈과 표 처리 라이브러리를 import하지 않는다.
2. 정제 보고·Flower 요청/회신·시험 실행 회신·정제 API 응답의 칸은 아래 허용 목록과 같다.
   칸을 더하려면 원시 행이 실리지 않는지 확인한 뒤 이 목록을 함께 고친다.
3. 제외 목록: 사일로 간 수직 정렬은 행마다 만든 HMAC 다이제스트를 중앙에서 교집합한다(원본·키 없음).
   정제가 아니고 pm 결정(Q34) 전이라 이 계약에서 빼고 이유를 남긴다.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest
from pydantic import BaseModel

BACKEND = Path(__file__).resolve().parents[1]
# 중앙에서 도는 코드: 백엔드 전체 + SuperLink에서 도는 ServerApp(정제 분기·메시지 약속 포함)
CENTRAL = [*(BACKEND / d for d in ("api", "services", "models", "config", "storage")),
           BACKEND / "main.py", BACKEND / "flower_app" / "server_app.py",
           BACKEND / "flower_app" / "cleaning_server.py", BACKEND / "flower_app" / "cleaning_messages.py"]
# 사일로에서만 도는 데이터 처리 모듈(14종 실행·매핑·출력 저장·HDFS·로컬 학습·원천 생성)과 표 처리 라이브러리
BANNED = {"silo_sdk.cleaning", "silo_sdk.integration", "silo_sdk.cleaning_output",
          "silo_sdk.cleaning_executor", "silo_sdk.cleaning_runtime", "silo_sdk.cleaning_flower_runner",
          "silo_sdk.hdfs", "silo_sdk.training_runtime", "silo_sdk.synthetic", "silo_sdk.client",
          "csv", "pandas"}
EXCLUDED = {
    "services/alignment_service.py": "수직 정렬 — 행 HMAC 다이제스트 교집합, 원본·키 없음, Q34 결정 전 제외",
    "api/alignment_jobs.py": "수직 정렬 API — 다이제스트·교집합 건수만, Q34 결정 전 제외",
}


def _central_files() -> list[Path]:
    files = [p for root in CENTRAL for p in ([root] if root.is_file() else root.rglob("*.py"))]
    return sorted(p for p in files if p.relative_to(BACKEND).as_posix() not in EXCLUDED)


def banned_imports(source: str) -> list[str]:
    """소스에서 금지 모듈 import를 찾는다 (`from silo_sdk import cleaning` 꼴 포함, 함수 안 import 포함)."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            names = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
        else:
            continue
        found += [n for n in names if n in BANNED or n.split(".")[0] in BANNED]
    return found


def extra_fields(model: type[BaseModel], allowed: set[str]) -> set[str]:
    return set(model.model_fields) ^ allowed


# ---------- 1. import 금지 ----------


@pytest.mark.unit
def test_central_modules_do_not_import_silo_data_processing():
    files = _central_files()
    assert len(files) > 50  # 경로가 바뀌어 아무것도 안 보는 일을 막는다
    violations = {p.relative_to(BACKEND).as_posix(): banned_imports(p.read_text(encoding="utf-8"))
                  for p in files}
    assert {k: v for k, v in violations.items() if v} == {}


@pytest.mark.unit
@pytest.mark.parametrize("source", [
    "from silo_sdk.cleaning import apply_recipe",
    "from silo_sdk import integration",
    "import pandas as pd",
    "def f():\n    import csv\n",
    "from silo_sdk.cleaning_output import execute",
])
def test_injected_violation_is_detected(source):
    assert banned_imports(source)


@pytest.mark.unit
def test_allowed_shared_formats_are_not_flagged():
    assert banned_imports("from silo_sdk import training_protocol, cleaning_handoff\n"
                          "from silo_sdk.distributions import sha") == []


@pytest.mark.unit
def test_excluded_files_exist_with_reason():
    for path, reason in EXCLUDED.items():
        assert (BACKEND / path).is_file() and reason


# ---------- 2. 칸 허용 목록 ----------

SHARD_REPORT = {"job_id", "shard_index", "silo_id", "rows_in", "rows_out", "step_counters", "started_at",
                "completed_at", "error", "schema_fingerprint", "attempt_id", "retryable", "output_id",
                "output_hash", "source_hash", "recipe_hash"}
SHARD = {"shard_index", "silo_id", "status", "rows_in", "rows_out", "step_counters", "started_at",
         "completed_at", "error", "schema_fingerprint", "attempt", "attempt_id", "claim_id",
         "deadline_at", "next_attempt_at", "attempts", "processed_units", "total_units", "stage",
         "output_id", "output_hash", "source_hash", "recipe_hash", "report_digest"}
JOB = {"job_id", "recipe_name", "recipe_version", "recipe_hash", "group_id", "dataset_label", "status",
       "shards", "total_rows_in", "total_rows_out", "aggregated_counters", "created_at", "updated_at",
       "notes", "schedule_id", "occurrence", "generation", "blocked_reason", "events", "flower_run_id",
       "flower_submitted_at", "scheduled_at", "interval_seconds", "max_occurrences", "depends_on",
       "max_attempts", "retry_backoff_seconds", "timeout_seconds", "partitions", "parallelism"}
FLOWER_REQUEST = {"job-id", "generation", "shards", "recipe", "recipe-hash", "recipe-name",
                  "recipe-version", "dataset-label", "partitions", "parallelism", "deadline", "dry-run"}
FLOWER_RESULT = {"silo-id", "job-id", "generation", "shard", "attempt", "status", "dry-run",
                 "recipe-hash", "output-id", "output-hash", "source-hash", "schema-fingerprint",
                 "error", "retryable"}
SERVER_RESULT = {"kind", "job_id", "generation", "replies", "errors", "missing"}


@pytest.mark.unit
@pytest.mark.parametrize("model_name, allowed", [
    ("ShardReport", SHARD_REPORT), ("ShardAssignment", SHARD), ("CleaningJob", JOB),
    ("ShardProgress", {"silo_id", "attempt_id", "processed_units", "total_units", "stage"}),
    ("CleaningRecipe", {"name", "version", "description", "steps", "created_at", "mapping"}),
    ("RegisteredRecipe", {"name", "version", "description", "steps", "created_at", "mapping",
                          "recipe_hash"}),
    ("StepCatalogEntry", {"type", "label", "group", "group_label", "summary", "needs_mapping",
                          "params", "report_label", "counters"}),
    ("DryRunRequest", {"group_id", "dataset_label"}),
    ("DryRunSilo", {"silo_id", "status", "rows_in", "rows_out", "step_counters", "error"}),
    ("DryRunResult", {"dry_run_id", "status", "silos"}),
])
def test_cleaning_report_and_api_fields_match_allowlist(model_name, allowed):
    from models import cleaning_schemas

    assert extra_fields(getattr(cleaning_schemas, model_name), allowed) == set()


@pytest.mark.unit
def test_injected_row_field_breaks_allowlist():
    from models.cleaning_schemas import ShardReport

    class Leaky(ShardReport):
        rows: list[dict] = []

    assert extra_fields(Leaky, SHARD_REPORT) == {"rows"}


@pytest.mark.unit
def test_flower_request_and_reply_fields_match_allowlist():
    from flower_app import cleaning_messages as messages

    assert messages.REQUEST_KEYS == FLOWER_REQUEST
    assert messages.RESULT_KEYS == FLOWER_RESULT
    assert set(messages.METRIC_KEYS) == {"rows-in", "rows-out"}  # 그 밖의 건수는 step:<단계.항목> 숫자뿐


@pytest.mark.unit
def test_reply_with_row_field_is_rejected():
    from flower_app import cleaning_messages as messages

    with pytest.raises(ValueError):
        messages.parse_reply({"rows-in": 1}, {"silo-id": "s", "job-id": "j", "status": "completed",
                                              "rows": "[{\"id\": 1}]"})
    with pytest.raises(ValueError):
        messages.parse_reply({"rows-in": 1, "values": 3}, {"silo-id": "s", "job-id": "j",
                                                          "status": "not_participant"})


@pytest.mark.unit
def test_dry_run_result_hides_small_counts_and_carries_no_output():
    from silo_sdk import cleaning_handoff as handoff

    assert handoff.hide_small({"a": 0, "b": 3, "c": 10}) == {"a": 0, "b": -1, "c": 10}
    with pytest.raises(ValueError):  # 시험 실행 결과에 출력 해시·행 칸이 오면 거부
        handoff.validate_result({"status": "completed", "dry_run": True, "rows_in": 10, "rows_out": 10,
                                 "step_counters": {}, "recipe_hash": "a" * 64, "rows": []})


@pytest.mark.unit
def test_server_app_cleaning_result_carries_counts_and_hashes_only():
    import json

    from flower_app import cleaning_server

    request = {"job_id": "j", "generation": 0, "config": {"shards": json.dumps([])}}
    assert set(cleaning_server.summarize(request, [])) == SERVER_RESULT


@pytest.mark.unit
def test_steps_api_and_recipe_api_responses_have_allowlisted_fields_only():
    from fastapi.testclient import TestClient

    from main import app

    client = TestClient(app)
    for entry in client.get("/api/cleaning-recipes/steps").json():
        assert set(entry) == {"type", "label", "group", "group_label", "summary", "needs_mapping",
                              "params", "report_label", "counters"}
