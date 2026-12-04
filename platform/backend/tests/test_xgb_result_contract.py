"""X4 약속: XGBoost 배깅 라운드 결과 형식(xgb-bagging-v1)과 모델 공간(xgboost_v1) 고정."""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from models.federated_schemas import (
    AggregateResult,
    LiveLearning,
    TrainingRoundCreate,
    XgbLearning,
)
from silo_sdk import training_protocol as protocol

FIXTURE = json.loads((Path(__file__).parent / "contracts" / "xgb_round_result.json").read_text("utf-8"))


def result():
    return json.loads(json.dumps(FIXTURE["result"]))


def test_fixture_is_valid_xgb_bagging_result():
    body = result()
    parsed = AggregateResult(**body)
    raw = protocol.check_xgb_result(parsed.model_dump())
    assert parsed.format == protocol.XGB_FORMAT == "xgb-bagging-v1"
    assert parsed.learning["solver"] == protocol.XGB_SOLVER == "xgboost_v1"
    assert parsed.parameters == [] and parsed.parameter_dim == protocol.model_tree_count(raw) == 48
    assert protocol.sha256_hex(raw) == parsed.model_sha256 == parsed.checksum
    assert parsed.result_id == protocol.digest({"round_id": parsed.round_id, "checksum": parsed.checksum,
        "samples": parsed.total_samples, "origins": sorted(o["contribution_id"] for o in parsed.origins)})


def test_start_model_chain_and_origins():
    body = result()
    start = protocol.decode_model(FIXTURE["start_model_b64"])
    assert protocol.model_tree_count(start) == 0
    assert body["base_checksum"] == protocol.sha256_hex(start)
    learning = body["learning"]
    per_silo = learning["local_rounds"] * learning["num_class"]
    assert len(body["origins"]) == 6 and sum(o["num_trees"] for o in body["origins"]) == body["parameter_dim"]
    for origin in body["origins"]:
        assert set(origin) == protocol.XGB_LEAF_FIELDS - {"trees_b64"} and origin["num_trees"] == per_silo
        assert origin["base_checksum"] == body["base_checksum"]


@pytest.mark.parametrize("change", [
    {"model_sha256": "0" * 64}, {"checksum": "0" * 64}, {"parameter_dim": 47}, {"parameters": [1.0]},
    {"format": "ridge-v1"}, {"base_checksum": "zz"}, {"model_b64": "not base64!"},
    {"learning": {"solver": "ridge_gradient_v1"}},
])
def test_tampered_result_is_rejected(change):
    with pytest.raises(ValueError):
        protocol.check_xgb_result({**result(), **change})


def test_learning_union_keeps_ridge_default_and_selects_xgb():
    ridge = TrainingRoundCreate(model_name="m", version="1", group_id="g", learning={"features": ["a"],
        "target": "y", "initial_parameters": [0.0, 0.0]})
    assert isinstance(ridge.learning, LiveLearning) and ridge.learning.solver == "ridge_gradient_v1"
    xgb = TrainingRoundCreate(model_name="m", version="1", group_id="g",
                              learning={"solver": "xgboost_v1", "features": ["a"], "target": "y"})
    assert isinstance(xgb.learning, XgbLearning)
    assert xgb.learning.model_dump() == {"solver": "xgboost_v1", "features": ["a"], "target": "y",
        "num_class": 4, "max_depth": 4, "eta": 0.3, "local_rounds": 2, "seed": 0}
    assert protocol.is_xgb(xgb.model_dump()) and not protocol.is_xgb(ridge.model_dump())


@pytest.mark.parametrize("learning", [
    {"features": ["a", "y"], "target": "y"}, {"features": [], "target": "y"},
    {"features": ["a", "a"], "target": "y"}, {"features": ["a"], "target": "y", "num_class": 1},
    {"features": ["a"], "target": "y", "eta": 0}, {"features": ["a"], "target": "y", "local_rounds": 0},
])
def test_xgb_learning_space_is_validated(learning):
    with pytest.raises(ValidationError):
        XgbLearning(solver="xgboost_v1", **learning)


def test_fixture_reopens_with_xgboost():
    xgb = pytest.importorskip("xgboost")
    booster = xgb.Booster()
    booster.load_model(bytearray(protocol.decode_model(result()["model_b64"])))
    assert booster.num_boosted_rounds() * 4 == 48
