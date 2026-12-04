"""정제 규칙 무결성 (계획 R1) — 규칙 지문 고정·대조, 삭제·재사용 금지, 허용값 검사"""
from __future__ import annotations

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from config.cleaning_manager import load_recipes, save_recipes
from config.server_manager import save_servers
from models.cleaning_schemas import (
    CleaningJobCreate,
    CleaningRecipeRequest,
    CleaningStep,
    RegisteredRecipe,
)
from models.federated_schemas import SiloGroupRequest
from services import cleaning_job_service, cleaning_recipe_service, silo_group_service
from silo_sdk import synthetic
from silo_sdk.cleaning import CleaningError, apply_recipe, recipe_hash, verify_recipe
from silo_sdk.cleaning_output import digest, encoded

BASIC = [
    CleaningStep(type="drop_nulls", params={"columns": ["age"]}),
    CleaningStep(type="normalize", params={"column": "age", "method": "minmax"}),
    CleaningStep(type="cast", params={"column": "age", "to": "float"}),
]


def _register(name="hospital", version="1.0.0", steps=None, mapping=None):
    """등록 본문 + 저장된 지문 (서비스는 본문만 돌려준다)"""
    recipe = cleaning_recipe_service.register_recipe(
        CleaningRecipeRequest(name=name, version=version, steps=steps or BASIC, mapping=mapping)
    )
    stored = load_recipes()[name][version]["recipe_hash"]
    return RegisteredRecipe(**recipe.model_dump(), recipe_hash=stored)


def _seed_group():
    save_servers({
        sid: {"base_url": f"tcp://localhost:237{i}", "label": sid, "type": "remote",
              "role": "client", "tls": False}
        for i, sid in enumerate(["silo-1", "silo-2"], start=1)
    })
    silo_group_service.create_group(
        SiloGroupRequest(group_id="g1", member_node_ids=["silo-1", "silo-2"])
    )


def _job(job_id="j1", version="1.0.0"):
    return cleaning_job_service.create_job(CleaningJobCreate(
        job_id=job_id, recipe_name="hospital", recipe_version=version,
        group_id="g1", dataset_label="patients",
    ))


@pytest.fixture()
def client():
    from main import app

    return TestClient(app)


# ---------- 지문: 중앙 등록 = 사일로 재계산 ----------


@pytest.mark.unit
@pytest.mark.parametrize("mapped", [False, True], ids=["basic", "hvc-mapping"])
def test_central_hash_equals_silo_hash_of_fetched_body(client, mapped):
    if mapped:
        registered = _register("silo-hvc", steps=synthetic.HVC_STEPS, mapping=synthetic.HVC_MAPPING)
    else:
        registered = _register()

    body = client.get(f"/api/cleaning-recipes/{registered.name}/1.0.0").json()

    assert "recipe_hash" not in body  # 지문 대상 본문 그대로
    assert recipe_hash(body) == registered.recipe_hash
    assert digest(encoded(body)) == registered.recipe_hash  # REST 정제 매니페스트 지문과도 같다
    listed = client.get("/api/cleaning-recipes").json()
    assert [r["recipe_hash"] for r in listed] == [registered.recipe_hash]
    assert cleaning_recipe_service.recipe_hash(registered) == registered.recipe_hash


@pytest.mark.unit
def test_register_api_returns_hash_and_service_returns_plain_body(client):
    body = {"name": "api", "version": "1.0.0", "steps": [s.model_dump() for s in BASIC]}

    created = client.post("/api/cleaning-recipes", json=body).json()
    fetched = client.get("/api/cleaning-recipes/api/1.0.0").json()

    assert created.pop("recipe_hash") == recipe_hash(fetched)
    assert created == fetched
    plain = cleaning_recipe_service.register_recipe(CleaningRecipeRequest(**{**body, "version": "1.0.1"}))
    assert "recipe_hash" not in plain.model_dump()  # 등록 결과를 규칙 본문으로 쓰는 호출(분포 설정 등) 보호


@pytest.mark.unit
def test_job_pins_registered_hash():
    _seed_group()
    registered = _register()

    job = _job()

    assert job.recipe_hash == registered.recipe_hash
    assert cleaning_job_service.get_job("j1").recipe_hash == registered.recipe_hash


@pytest.mark.unit
def test_job_refuses_recipe_changed_after_registration():
    _seed_group()
    _register()
    raw = load_recipes()
    raw["hospital"]["1.0.0"]["steps"][0]["params"]["columns"] = ["weight"]
    save_recipes(raw)

    with pytest.raises(HTTPException) as exc:
        _job()

    assert exc.value.status_code == 409
    assert cleaning_job_service.list_jobs() == []


@pytest.mark.unit
def test_legacy_recipe_without_stored_hash_gets_computed_hash():
    registered = _register()
    raw = load_recipes()
    del raw["hospital"]["1.0.0"]["recipe_hash"]
    save_recipes(raw)

    assert cleaning_recipe_service.pinned_hash("hospital", "1.0.0") == registered.recipe_hash
    assert cleaning_recipe_service.list_versions("hospital")[0].recipe_hash == registered.recipe_hash


# ---------- 삭제·재사용 ----------


@pytest.mark.unit
def test_delete_refused_while_job_references_recipe(client):
    _seed_group()
    _register()
    _job()

    resp = client.delete("/api/cleaning-recipes/hospital/1.0.0")

    assert resp.status_code == 409
    assert "j1" in resp.text
    assert client.get("/api/cleaning-recipes/hospital/1.0.0").status_code == 200


@pytest.mark.unit
def test_deleted_name_version_cannot_be_reused(client):
    _register()
    _register(version="1.1.0")

    assert client.delete("/api/cleaning-recipes/hospital/1.0.0").json() == {"ok": True}

    assert client.get("/api/cleaning-recipes/hospital/1.0.0").status_code == 404
    assert client.delete("/api/cleaning-recipes/hospital/1.0.0").status_code == 404
    assert [r["version"] for r in client.get("/api/cleaning-recipes/hospital/versions").json()] \
        == ["1.1.0"]
    assert [r["version"] for r in client.get("/api/cleaning-recipes").json()] == ["1.1.0"]
    with pytest.raises(HTTPException) as exc:
        _register(steps=[CleaningStep(type="dedupe", params={"keys": ["id"]})])
    assert exc.value.status_code == 409
    assert "지운" in exc.value.detail
    _seed_group()
    with pytest.raises(HTTPException) as job_exc:
        _job()
    assert job_exc.value.status_code == 404


@pytest.mark.unit
def test_versions_404_when_every_version_deleted():
    _register()
    cleaning_recipe_service.delete_recipe("hospital", "1.0.0")

    with pytest.raises(HTTPException) as exc:
        cleaning_recipe_service.list_versions("hospital")
    assert exc.value.status_code == 404


# ---------- 허용값: 중앙·사일로 둘 다 ----------

BAD_VALUES = [
    CleaningStep(type="normalize", params={"column": "age", "method": "min-max"}),
    CleaningStep(type="cast", params={"column": "age", "to": "date"}),
]


@pytest.mark.unit
@pytest.mark.parametrize("step", BAD_VALUES, ids=["normalize-min-max", "cast-date"])
def test_central_rejects_value_outside_allowed(step):
    with pytest.raises(HTTPException) as exc:
        _register(steps=[step])
    assert exc.value.status_code == 400
    assert "허용값" in exc.value.detail


@pytest.mark.unit
@pytest.mark.parametrize("step", BAD_VALUES, ids=["normalize-min-max", "cast-date"])
def test_silo_rejects_value_outside_allowed_before_running(step):
    with pytest.raises(CleaningError, match="허용값"):
        apply_recipe([{"age": "1"}], [{"type": "drop_nulls", "params": {"columns": ["age"]}},
                                      step.model_dump()])


@pytest.mark.unit
def test_silo_normalize_minmax_and_default_zscore_still_run():
    rows = [{"x": 0}, {"x": 10}]

    minmax, _ = apply_recipe(rows, [{"type": "normalize", "params": {"column": "x", "method": "minmax"}}])
    zscore, _ = apply_recipe(rows, [{"type": "normalize", "params": {"column": "x"}}])

    assert [r["x"] for r in minmax] == [0.0, 1.0]
    assert [r["x"] for r in zscore] == [-1.0, 1.0]


# ---------- 사일로 실행 전 대조 ----------


@pytest.mark.unit
def test_verify_recipe_detects_hash_mismatch(client):
    registered = _register()
    body = client.get("/api/cleaning-recipes/hospital/1.0.0").json()
    verify_recipe(body, registered.recipe_hash)  # 같으면 통과

    tampered = {**body, "steps": [{**body["steps"][0], "params": {"columns": ["weight"]}},
                                  *body["steps"][1:]]}
    with pytest.raises(CleaningError, match="지문 불일치"):
        verify_recipe(tampered, registered.recipe_hash)


@pytest.mark.unit
def test_verify_recipe_rejects_disallowed_value_even_with_matching_hash():
    recipe = {"name": "r", "steps": [{"type": "normalize",
                                      "params": {"column": "x", "method": "robust"}}]}

    with pytest.raises(CleaningError, match="허용값"):
        verify_recipe(recipe, recipe_hash(recipe))
