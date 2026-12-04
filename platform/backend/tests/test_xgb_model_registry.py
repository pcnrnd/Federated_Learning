"""XGBoost 모델 등록(X7): 결과 결속·중복 거부·파일 sha256·3.2.0 예측 대조·나무/잎/분기 수."""
from __future__ import annotations

import base64
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

pytest.importorskip("numpy")
xgb = pytest.importorskip("xgboost")

from models.packaging_schemas import ModelRegisterRequest  # noqa: E402
from services import model_registry, training_round_service  # noqa: E402

FIXTURE = json.loads((Path(__file__).parent / "contracts" / "xgb_round_result.json").read_text("utf-8"))


@pytest.fixture
def xgb_round(tmp_path, monkeypatch):
    result = json.loads(json.dumps(FIXTURE["result"]))
    rounds = {result["round_id"]: SimpleNamespace(status="completed", result=result)}
    monkeypatch.setattr(training_round_service, "get_round", lambda round_id: rounds[round_id])
    path = tmp_path / "model.json"
    path.write_bytes(base64.b64decode(result["model_b64"]))
    return SimpleNamespace(result=result, rounds=rounds, path=path)


def _request(xgb_round, version="1.0.0", **metadata):
    meta = {"round_id": xgb_round.result["round_id"], "result_id": xgb_round.result["result_id"], **metadata}
    return ModelRegisterRequest(name="student-health-xgb", version=version, framework="xgboost",
                                weights_path=str(xgb_round.path), metadata=meta)


def _status(call) -> int:
    with pytest.raises(HTTPException) as exc:
        call()
    return exc.value.status_code


def test_register_binds_result_and_counts_trees(xgb_round):
    entry = model_registry.register_model(_request(xgb_round))
    meta = entry.metadata
    assert entry.framework == "xgboost"
    assert meta["model_sha256"] == xgb_round.result["model_sha256"]
    assert meta["result_id"] == xgb_round.result["result_id"] and meta["format"] == "xgb-bagging-v1"
    assert meta["num_trees"] == xgb_round.result["parameter_dim"] == 48
    assert meta["num_leaves"] == meta["num_splits"] + meta["num_trees"] > meta["num_trees"]
    assert meta["predict_gap"] <= 1e-6 and meta["xgboost_version"] == "3.2.0"
    assert meta["features"] == ["grade", "sex", "school_level"] and meta["num_class"] == 4
    assert model_registry.get_model("student-health-xgb", "1.0.0").metadata["model_sha256"] == meta["model_sha256"]


def test_tree_stats_match_xgboost_dump(xgb_round):
    booster = xgb.Booster()
    booster.load_model(str(xgb_round.path))
    dump = booster.get_dump()
    stats = model_registry.xgb_tree_stats(xgb_round.path.read_bytes())
    assert stats["num_trees"] == len(dump)
    assert stats["num_leaves"] == sum(tree.count("leaf=") for tree in dump)


def test_same_result_cannot_register_twice(xgb_round):
    model_registry.register_model(_request(xgb_round))
    assert _status(lambda: model_registry.register_model(_request(xgb_round, version="1.0.1"))) == 409


def test_rejects_file_and_identity_mismatches(xgb_round):
    assert _status(lambda: model_registry.register_model(_request(xgb_round, result_id="0" * 64))) == 409
    original = xgb_round.path.read_bytes()
    xgb_round.path.write_bytes(original + b" ")
    assert _status(lambda: model_registry.register_model(_request(xgb_round))) == 409
    xgb_round.path.unlink()
    assert _status(lambda: model_registry.register_model(_request(xgb_round))) == 409
    xgb_round.path.write_bytes(original)
    request = ModelRegisterRequest(name="n", version="1.0.0", framework="xgboost", weights_path=str(xgb_round.path))
    assert _status(lambda: model_registry.register_model(request)) == 422
    assert model_registry.list_models() == []


def test_rejects_tampered_or_unfinished_result(xgb_round):
    xgb_round.result["model_sha256"] = "f" * 64
    assert _status(lambda: model_registry.register_model(_request(xgb_round))) == 409
    xgb_round.rounds[xgb_round.result["round_id"]].status = "running"
    assert _status(lambda: model_registry.register_model(_request(xgb_round))) == 409


def test_predict_gap_detects_different_model_and_wrong_version(xgb_round, monkeypatch):
    start = base64.b64decode(FIXTURE["start_model_b64"])
    assert model_registry.xgb_predict_gap(xgb_round.path.read_bytes(), start) > 1e-6
    monkeypatch.setattr(xgb, "__version__", "3.0.5")
    assert _status(lambda: model_registry.register_model(_request(xgb_round))) == 409


def test_from_training_saves_model_and_registers_xgb(xgb_round):
    from services import training_model_service

    round_id = xgb_round.result["round_id"]
    entry = training_model_service.register_completed_result(round_id)
    assert entry.framework == "xgboost" and entry.name == "student-health-xgb" and entry.version == "1.0.1"
    assert entry.metadata["model_sha256"] == xgb_round.result["model_sha256"] and entry.metadata["num_trees"] == 48
    assert training_model_service.register_completed_result(round_id).version == entry.version
    assert _status(lambda: training_model_service.register_completed_result(round_id, version="2.0.0")) == 409
