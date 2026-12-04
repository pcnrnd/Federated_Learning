"""배깅 XGBoost 나무 이어 붙이기(X3): 4클래스 margin 검산, 구조, 거부 조건."""
from __future__ import annotations

import json

import pytest

np = pytest.importorskip("numpy")
xgb = pytest.importorskip("xgboost")

from silo_sdk import xgb_bagging  # noqa: E402

PARAMS = {"objective": "multi:softprob", "num_class": 4, "max_depth": 4, "eta": 0.3, "seed": 42, "nthread": 1}
SILOS = 6
TREES_PER_SILO = 2


def _silo_data(seed: int = 7):
    rng = np.random.default_rng(seed)
    data = []
    for i in range(SILOS):
        x = rng.normal(loc=i * 0.1, size=(150, 5))
        y = (x[:, 0] + rng.normal(scale=0.8, size=150) > 0).astype(int) + (x[:, 1] > 0.5).astype(int) * 2
        data.append((f"silo-{i + 1}", xgb.DMatrix(x, label=y)))
    return data, rng.normal(size=(200, 5))


def _round(base: bytes, data, params=PARAMS):
    booster = xgb.Booster()
    booster.load_model(bytearray(base))
    silo_models = []
    for silo_id, dtrain in data:
        local = xgb.train(params, dtrain, num_boost_round=TREES_PER_SILO, xgb_model=booster.copy())
        silo_models.append((silo_id, bytes(local.save_raw("json"))))
    return silo_models


def _gbtree(raw: bytes) -> dict:
    return json.loads(raw)["learner"]["gradient_booster"]["model"]


def test_four_class_margin_matches_within_1e6_over_rounds():
    data, probe = _silo_data()
    model = xgb_bagging.start_model(PARAMS, num_feature=5)
    assert xgb_bagging.tree_count(model) == 0
    for rnd in range(1, 4):
        silo_models = _round(model, data)
        merged = xgb_bagging.append_silo_trees(model, list(reversed(silo_models)))
        assert xgb_bagging.margin_gap(model, silo_models, merged, probe) <= 1e-6
        model = merged
        assert xgb_bagging.tree_count(model) == rnd * SILOS * TREES_PER_SILO * 4


def test_margin_check_catches_wrong_class_assignment_and_count():
    data, probe = _silo_data()
    base = xgb_bagging.start_model(PARAMS, num_feature=5)
    grown = xgb_bagging.append_silo_trees(base, _round(base, data))
    silo_models = _round(grown, data)
    merged = json.loads(xgb_bagging.append_silo_trees(grown, silo_models))
    info = merged["learner"]["gradient_booster"]["model"]["tree_info"]
    info[-4:] = [3, 2, 1, 0]
    assert xgb_bagging.margin_gap(grown, silo_models, merged, probe) > 1e-3
    with pytest.raises(ValueError, match="반복 수"):
        xgb_bagging.margin_gap(grown, silo_models[:5], merged, probe)


def test_structure_ids_tree_info_indptr_and_silo_order():
    data, _ = _silo_data()
    base = xgb_bagging.start_model(PARAMS, num_feature=5)
    silo_models = _round(base, data)
    merged = _gbtree(xgb_bagging.append_silo_trees(base, list(reversed(silo_models))))
    n = SILOS * TREES_PER_SILO * 4
    assert [t["id"] for t in merged["trees"]] == list(range(n))
    assert merged["gbtree_model_param"]["num_trees"] == str(n)
    assert merged["tree_info"] == [0, 1, 2, 3] * SILOS * TREES_PER_SILO
    assert merged["iteration_indptr"] == list(range(0, n + 1, 4))
    first = _gbtree(silo_models[0][1])["trees"][0]
    assert {k: v for k, v in merged["trees"][0].items() if k != "id"} == {k: v for k, v in first.items() if k != "id"}


def test_merged_model_reloads_and_predicts_same():
    data, probe = _silo_data()
    base = xgb_bagging.start_model(PARAMS, num_feature=5)
    merged = xgb_bagging.append_silo_trees(base, _round(base, data))
    first, second = xgb.Booster(), xgb.Booster()
    first.load_model(bytearray(merged))
    second.load_model(bytearray(bytes(first.save_raw("json"))))
    assert first.num_boosted_rounds() == SILOS * TREES_PER_SILO
    np.testing.assert_allclose(first.predict(xgb.DMatrix(probe)), second.predict(xgb.DMatrix(probe)), atol=1e-6)


def test_start_model_fixes_base_score_so_silos_share_it():
    data, _ = _silo_data()
    base = xgb_bagging.start_model(PARAMS, num_feature=5)
    scores = {json.loads(raw)["learner"]["learner_model_param"]["base_score"] for _, raw in _round(base, data)}
    assert scores == {json.loads(base)["learner"]["learner_model_param"]["base_score"]}


def test_binary_logistic_neutral_base_score():
    params = {"objective": "binary:logistic", "max_depth": 2, "seed": 1, "nthread": 1}
    base = xgb_bagging.start_model(params, num_feature=3)
    margin = xgb.Booster()
    margin.load_model(bytearray(base))
    assert np.allclose(margin.predict(xgb.DMatrix(np.ones((2, 3))), output_margin=True), 0.0)


def test_rejects_silo_model_not_started_from_base():
    data, _ = _silo_data()
    base = xgb_bagging.start_model(PARAMS, num_feature=5)
    other = xgb_bagging.start_model({**PARAMS, "base_score": 0.25}, num_feature=5)
    with pytest.raises(ValueError, match="base_score"):
        xgb_bagging.append_silo_trees(base, _round(other, data[:1]))
    grown = xgb_bagging.append_silo_trees(base, _round(base, data[:1]))
    stranger = _round(base, data[1:2])
    with pytest.raises(ValueError, match="출발한 모델이 아닙니다"):
        xgb_bagging.append_silo_trees(grown, stranger)


def test_rejects_duplicate_silo_and_bad_json():
    data, _ = _silo_data()
    base = xgb_bagging.start_model(PARAMS, num_feature=5)
    silo_models = _round(base, data[:1])
    with pytest.raises(ValueError, match="두 번"):
        xgb_bagging.append_silo_trees(base, silo_models * 2)
    with pytest.raises(ValueError, match="읽을 수 없습니다"):
        xgb_bagging.append_silo_trees(b"{not json", [])
    with pytest.raises(ValueError, match="XGBoost 모델 JSON이 아닙니다"):
        xgb_bagging.append_silo_trees(b"[]", [])
    broken = json.loads(base)
    broken["learner"]["gradient_booster"]["model"]["tree_info"] = [0]
    with pytest.raises(ValueError, match="맞지 않습니다"):
        xgb_bagging.append_silo_trees(broken, [])
    del broken["learner"]["gradient_booster"]["model"]["trees"]
    with pytest.raises(ValueError, match="gbtree"):
        xgb_bagging.append_silo_trees(broken, [])


def test_start_model_argument_checks():
    with pytest.raises(ValueError, match="num_feature"):
        xgb_bagging.start_model(PARAMS, num_feature=0)
    with pytest.raises(ValueError, match="objective"):
        xgb_bagging.start_model({"objective": "reg:squarederror"}, num_feature=2)
