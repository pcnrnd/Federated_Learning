"""정제 규칙 시험 실행 (계획 R4) — 중앙은 dry_run query.clean을 보내고 단계별 건수만 받는다.

사일로 쪽 저장·HDFS 쓰기 0건은 test_cleaning_flower_runner(F4)가 본다. 여기서는 중앙 제출·조회,
행 단위 칸 0, 작은 건수(1~9) 가림, 작업·몫 상태를 바꾸지 않음을 본다. flwr 없이 가짜 Grid로 돈다.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from test_flower_cleaning_server import FakeGrid

from config.server_manager import save_servers
from flower_app import cleaning_server
from models.cleaning_schemas import (
    CleaningJobCreate,
    CleaningRecipeRequest,
    CleaningStep,
    DryRunSilo,
)
from models.federated_schemas import SiloGroupRequest
from services import cleaning_job_service, cleaning_recipe_service, flower_engine, silo_group_service

SILOS = ["silo-1", "silo-2"]
URL = "/api/cleaning-recipes/r/1.0.0/dry-runs"


def counted(request: dict, rows_in=120, rows_out=5, steps=None) -> dict:
    """사일로가 가리지 않고 보낸 경우까지 본다 (중앙이 한 번 더 가린다)."""
    return {"status": "completed", "dry_run": True, "rows_in": rows_in, "rows_out": rows_out,
            "step_counters": steps if steps is not None else {"drop_nulls": 3, "dedupe": 0, "cast": 40},
            "recipe_hash": request["recipe_hash"]}


@pytest.fixture()
def world(tmp_path, monkeypatch):
    save_servers({s: {"base_url": f"tcp://{s}:2375", "label": s, "type": "remote", "role": "client",
                      "tls": False} for s in SILOS})
    silo_group_service.create_group(SiloGroupRequest(group_id="g1", member_node_ids=SILOS))
    cleaning_recipe_service.register_recipe(CleaningRecipeRequest(
        name="r", version="1.0.0", steps=[CleaningStep(type="drop_nulls", params={"columns": ["x"]})]))
    monkeypatch.setenv(flower_engine.ENV_SUPERLINK, "superlink:8000")
    monkeypatch.setenv(flower_engine.ENV_EXCHANGE, str(tmp_path / "exchange"))
    monkeypatch.setattr(flower_engine, "_busy", lambda: False)
    state = SimpleNamespace(status="running", behave=lambda silo, request: counted(request), sent=[])
    monkeypatch.setattr(flower_engine, "run_status", lambda run_id: (state.status, ""))

    def fake_submit(round_dir: Path, payload: dict) -> int:
        round_dir.mkdir(parents=True, exist_ok=True)
        grid = FakeGrid(state.behave)
        result = cleaning_server.run(grid, payload, grid.get_node_ids(),
                                     lambda config, node, ttl, group: (config, node, ttl, group))
        state.sent.extend(grid.sent)
        (round_dir / "result.json").write_text(json.dumps(result), encoding="utf-8")
        return 7

    monkeypatch.setattr(flower_engine, "submit_dir", fake_submit)
    from main import app

    state.client = TestClient(app)
    return state


def _submit(world) -> str:
    resp = world.client.post(URL, json={"group_id": "g1", "dataset_label": "patients"})
    assert resp.status_code == 202, resp.text
    assert resp.json()["status"] == "running"
    return resp.json()["dry_run_id"]


@pytest.mark.unit
def test_dry_run_sends_dry_query_and_returns_counts_with_small_values_hidden(world):
    dry_run_id = _submit(world)
    assert world.client.get(f"{URL}/{dry_run_id}").json() == {
        "dry_run_id": dry_run_id, "status": "running", "silos": []}

    world.status = "finished:completed"
    body = world.client.get(f"{URL}/{dry_run_id}").json()

    assert body["status"] == "completed"
    assert body["silos"] == [
        {"silo_id": s, "status": "completed", "rows_in": 120, "rows_out": -1,
         "step_counters": {"drop_nulls": -1, "dedupe": 0, "cast": 40}, "error": None}
        for s in SILOS]
    configs = [config for config, *_ in world.sent]
    assert configs and all(c["dry-run"] is True and c["job-id"] == dry_run_id for c in configs)
    assert {c["recipe-hash"] for c in configs} == {
        cleaning_recipe_service.pinned_hash("r", "1.0.0")}


@pytest.mark.unit
def test_dry_run_response_has_no_row_fields_and_rejects_row_carrying_reply(world):
    def leaky(silo, request):
        if silo == "silo-2":
            return {**counted(request), "rows": [{"x": 1}]}  # 약속 밖 칸 → 결과 형식 오류
        return counted(request)

    world.behave = lambda silo, request: _raises_to_error(leaky, silo, request)
    dry_run_id = _submit(world)
    world.status = "finished:completed"
    body = world.client.get(f"{URL}/{dry_run_id}").json()

    assert body["status"] == "failed"
    assert [s["status"] for s in body["silos"]] == ["completed", "no_reply"]
    for silo in body["silos"]:
        assert set(silo) == set(DryRunSilo.model_fields)
    assert "rows" not in json.dumps(body).replace("rows_in", "").replace("rows_out", "")


def _raises_to_error(fn, silo, request):
    try:
        from flower_app import cleaning_messages as messages

        result = fn(silo, request)
        messages.result_reply(request, result)  # 사일로 쪽 약속 검사와 같은 길
        return result
    except ValueError:
        return "error"


@pytest.mark.unit
def test_dry_run_failure_and_missing_reply_are_reported_per_silo(world):
    world.behave = lambda silo, request: counted(request) if silo == "silo-1" else "input_missing"
    dry_run_id = _submit(world)
    world.status = "finished:completed"

    body = world.client.get(f"{URL}/{dry_run_id}").json()

    assert body["status"] == "failed"
    assert body["silos"][1] == {"silo_id": "silo-2", "status": "failed", "rows_in": None,
                                "rows_out": None, "step_counters": {}, "error": "input_missing"}


@pytest.mark.unit
def test_dry_run_leaves_cleaning_jobs_untouched(world):
    cleaning_job_service.create_job(CleaningJobCreate(
        job_id="j1", recipe_name="r", recipe_version="1.0.0", group_id="g1", dataset_label="patients"))
    before = cleaning_job_service.get_job("j1").model_dump()

    dry_run_id = _submit(world)
    world.status = "finished:completed"
    world.client.get(f"{URL}/{dry_run_id}")

    assert cleaning_job_service.get_job("j1").model_dump() == before


@pytest.mark.unit
def test_dry_run_lookup_needs_matching_recipe_and_known_id(world):
    dry_run_id = _submit(world)

    assert world.client.get(f"/api/cleaning-recipes/r/9.9.9/dry-runs/{dry_run_id}").status_code == 404
    assert world.client.get(f"{URL}/dryrun-nothere").status_code == 404
    assert world.client.get(f"{URL}/..%2F..%2Fetc").status_code == 404


@pytest.mark.unit
def test_dry_run_refused_while_busy_or_without_superlink_or_unknown_group(world, monkeypatch):
    body = {"group_id": "g1", "dataset_label": "patients"}
    monkeypatch.setattr(flower_engine, "_busy", lambda: True)
    assert world.client.post(URL, json=body).status_code == 409
    monkeypatch.setattr(flower_engine, "_busy", lambda: False)
    assert world.client.post(URL, json={**body, "group_id": "nope"}).status_code == 404
    monkeypatch.delenv(flower_engine.ENV_SUPERLINK)
    assert world.client.post(URL, json=body).status_code == 422
