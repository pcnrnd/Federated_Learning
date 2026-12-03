"""X4 xgb 부분: XGBoost 배깅이 Flower 엔진으로만 돌고, 라운드마다 6곳 새 나무(+48)가 sha256 사슬로 이어지는지.

실제 ClientApp(train_reply)·ServerApp(summarize·main)·백엔드 반영을 가짜 Grid·가짜 flwr CLI로 거친다.
"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

pytest.importorskip("flwr")
xgb = pytest.importorskip("xgboost")

from flower_app import client_app, server_app  # noqa: E402
from models.federated_schemas import TrainingJobRequest, TrainingRoundCreate, XgbLearning  # noqa: E402
from services import flower_engine  # noqa: E402
from services import training_job_service as jobs  # noqa: E402
from services import training_round_service as rounds  # noqa: E402
from silo_sdk import training_protocol as protocol, training_runtime, xgb_bagging  # noqa: E402
from test_flower_engine import FakeFlower, flower_env  # noqa: E402,F401
from test_live_training import seed  # noqa: E402

LEARNING = XgbLearning(solver="xgboost_v1", features=["x1", "x2"], target="x3", num_class=4)
PER_ROUND = 6 * LEARNING.local_rounds * LEARNING.num_class  # 48


def xgb_round(**extra):
    return TrainingRoundCreate(model_name="m", version="1.0.0", group_id="root", cleaning_job_id="cleaned",
                               min_contributions=extra.pop("min_contributions", 6), learning=LEARNING, **extra)


def xgb_job(**extra):
    return jobs.create_job(TrainingJobRequest(job_id="xgb", model_name="m", version="1.0.0", group_id="root",
        cleaning_job_id="cleaned", learning=LEARNING, engine="flower", min_contributions=6, **extra))


@pytest.mark.usefixtures("flower_env")
def test_two_rounds_add_48_trees_and_chain_model_sha256(tmp_path, monkeypatch):
    ids, _roots, data, _rows = seed(tmp_path, hierarchy=False)
    fake = FakeFlower(data)
    monkeypatch.setattr(flower_engine, "_cli", fake)
    job = xgb_job(max_rounds=2)
    previous = None
    for occurrence in (1, 2):
        assert jobs.tick() == [job.job_id]
        round_id = jobs.get_job(job.job_id).current_round_id
        for _ in range(3):
            flower_engine.tick()
        entry = rounds.get_round(round_id)
        assert entry.status == "completed", entry.error
        assert entry.parent_round_id == (previous.round_id if previous else None)
        start = protocol.decode_model(entry.base_model_b64)
        if previous is None:
            assert xgb_bagging.tree_count(start) == 0
        else:
            assert entry.base_checksum == previous.model_sha256 == protocol.sha256_hex(start)
        result = rounds.get_result(round_id)
        raw = protocol.check_xgb_result(result.model_dump())
        assert result.parameter_dim == PER_ROUND * occurrence == xgb_bagging.tree_count(raw)
        assert result.base_checksum == entry.base_checksum and result.contributor_count == 6
        contributions = rounds.list_contributions(round_id)
        assert {c.silo_id for c in contributions} == set(ids)
        assert all(c.parameter_dim == LEARNING.local_rounds * LEARNING.num_class for c in contributions)
        assert all("trees_b64" not in origin for origin in result.origins)
        # 이어 붙인 모델 margin = 시작 모델 + 사일로별 새 나무(X3 검산)
        leaves = json.loads((tmp_path / "exchange" / round_id / "result.json").read_bytes())["leaves"]
        silos = [(leaf["silo_id"], protocol.prepend_base(start, protocol.decode_model(leaf["trees_b64"])))
                 for leaf in leaves]
        assert xgb_bagging.margin_gap(start, silos, raw, [[0.5, -1.0], [3.0, 20.0]]) <= 1e-6
        booster = xgb.Booster()
        booster.load_model(bytearray(raw))
        assert booster.num_boosted_rounds() * LEARNING.num_class == result.parameter_dim
        previous = result
    jobs.tick()
    assert jobs.get_job(job.job_id).status == "completed"
    assert len(fake.submitted) == 2


def pooled_mlogloss(raw, rows, settings):
    import numpy as np
    xs, ys, _ = training_runtime._xgb_inputs(rows, settings)
    booster = xgb.Booster()
    booster.load_model(bytearray(raw))
    prob = booster.predict(xgb.DMatrix(np.asarray(xs))).reshape(len(ys), settings["num_class"])
    return float(-np.mean(np.log(prob[np.arange(len(ys)), ys])))


@pytest.mark.usefixtures("flower_env")
def test_mlogloss_falls_every_round_with_eta_split_across_silos(tmp_path, monkeypatch):
    # 정답 x3 ∈ {0, 5, 10}(2.5·7.5 행은 제외) → 3개 클래스가 섞인 실제 분류
    learning = XgbLearning(solver="xgboost_v1", features=["x1", "x2"], target="x3", num_class=11, eta=1.0)
    ids, _roots, data, local_rows = seed(tmp_path, hierarchy=False)
    rows = [row for silo in ids for row in local_rows[silo]]
    monkeypatch.setattr(flower_engine, "_cli", FakeFlower(data))
    jobs.create_job(TrainingJobRequest(job_id="xgb", model_name="m", version="1.0.0", group_id="root",
        cleaning_job_id="cleaned", learning=learning, engine="flower", min_contributions=6, max_rounds=4))
    settings = learning.model_dump()
    losses = []
    for _ in range(4):
        jobs.tick()
        round_id = jobs.get_job("xgb").current_round_id
        for _ in range(3):
            flower_engine.tick()
        entry = rounds.get_round(round_id)
        assert entry.status == "completed", entry.error
        if not losses:
            losses.append(pooled_mlogloss(protocol.decode_model(entry.base_model_b64), rows, settings))
        result = rounds.get_result(round_id)
        assert result.learning["eta"] == 1.0  # 기록값은 사용자 값
        losses.append(pooled_mlogloss(protocol.decode_model(result.model_b64), rows, settings))
    assert all(after < before for before, after in zip(losses, losses[1:])), losses
    assert protocol.xgb_params(settings, 6)["eta"] == pytest.approx(1 / 6)


def test_fake_grid_collects_six_replies(tmp_path, monkeypatch):
    ids, _roots, data, _rows = seed(tmp_path, hierarchy=False)
    entry = rounds.create_round(xgb_round(), engine="flower").model_dump(mode="json")
    round_dir = tmp_path / "exchange"
    round_dir.mkdir()
    (round_dir / "request.json").write_text(json.dumps(entry), encoding="utf-8")
    message = lambda content=None, **meta: SimpleNamespace(content=content, metadata=SimpleNamespace(**meta))  # noqa: E731
    monkeypatch.setattr(server_app, "Message", message)
    nodes = dict(zip(range(11, 17), ids))

    class Grid:
        sent: list = []

        def get_node_ids(self):
            return list(nodes)

        def send_and_receive(self, messages, *, timeout=None):
            self.sent = list(messages)
            return [SimpleNamespace(has_error=lambda: False, metadata=SimpleNamespace(src_node_id=m.metadata.dst_node_id),
                    content={"config": client_app.train_reply(m.content["config"]["round"],
                        nodes[m.metadata.dst_node_id], str(data[nodes[m.metadata.dst_node_id]]))})
                    for m in self.sent]

    grid = Grid()
    server_app.main(grid, SimpleNamespace(run_config={"round-dir": str(round_dir), "node-wait-seconds": 0,
                                                      "reply-timeout-seconds": 5}))
    result = json.loads((round_dir / "result.json").read_bytes())
    assert result["status"] == "completed" and len(grid.sent) == 6 and "aggregate" not in result
    assert [leaf["silo_id"] for leaf in result["leaves"]] == sorted(ids)
    assert all(leaf["num_trees"] == 8 for leaf in result["leaves"])
    record = rounds.complete_external_round(entry["round_id"], result["leaves"])
    assert record.parameter_dim == PER_ROUND
    assert rounds.complete_external_round(entry["round_id"], result["leaves"]) == record  # 재시도 그대로


def test_xgb_runs_only_on_flower_and_flat_groups(tmp_path):
    with pytest.raises(ValidationError, match="Flower"):
        TrainingJobRequest(job_id="j", model_name="m", version="1.0.0", group_id="root",
                           cleaning_job_id="cleaned", learning=LEARNING)
    seed(tmp_path, hierarchy=True)
    with pytest.raises(HTTPException) as native:
        rounds.create_round(xgb_round(min_contributions=2))
    assert native.value.status_code == 422 and "Flower" in native.value.detail
    with pytest.raises(HTTPException) as clustered:
        rounds.create_round(xgb_round(min_contributions=2), engine="flower")
    assert clustered.value.status_code == 422 and "집계자" in clustered.value.detail


@pytest.mark.usefixtures("flower_env")
def test_tampered_trees_or_wrong_parent_fail_and_manual_aggregate_is_refused(tmp_path, monkeypatch):
    ids, _roots, data, _rows = seed(tmp_path, hierarchy=False)

    class Tampered(FakeFlower):
        def simulate(self, round_dir):
            super().simulate(round_dir)
            result = json.loads((round_dir / "result.json").read_bytes())
            result["leaves"][0]["trees_b64"] = result["leaves"][1]["trees_b64"]
            server_app.write_result(round_dir / "result.json", result)

    monkeypatch.setattr(flower_engine, "_cli", Tampered(data))
    job = xgb_job(max_rounds=1)
    jobs.tick()
    round_id = jobs.get_job(job.job_id).current_round_id
    with pytest.raises(HTTPException) as manual:
        rounds.aggregate_round(round_id)
    assert manual.value.status_code in (400, 409)
    for _ in range(3):
        flower_engine.tick()
    failed = rounds.get_round(round_id)
    assert failed.status == "failed" and "반영 실패" in failed.error
    with pytest.raises(HTTPException) as parent:
        rounds.create_round(xgb_round(parent_round_id=round_id), engine="flower")
    assert parent.value.status_code == 422


def test_client_reports_error_codes_without_training(tmp_path):
    ids, _roots, data, _rows = seed(tmp_path, hierarchy=False)
    entry = rounds.create_round(xgb_round(), engine="flower").model_dump(mode="json")
    body = json.dumps(entry)
    reply = client_app.train_reply(body, "silo-1", str(data["silo-1"]))
    leaf = json.loads(reply["leaf"])
    assert leaf["rows_excluded"] > 0 and leaf["num_trees"] == 8 and "parameters" not in leaf
    broken = {**entry, "base_checksum": "0" * 64}
    assert client_app.train_reply(json.dumps(broken), "silo-2", str(data["silo-2"]))["error"] == "invalid_model_or_input"
    assert client_app.train_reply(body, "silo-2", str(tmp_path / "empty"))["error"] == "input_missing"
    assert client_app.train_reply(body, "silo-9", str(data["silo-1"]))["error"] == "not_participant"
