"""사일로 워커 수직 정렬(align) — 정제 결과의 엔터티 id를 HMAC 다이제스트로만 보내고 교집합을 로컬에 남긴다.

정제(clean·clean-loop) HTTP 경로 시험은 3단계에서 REST 정제와 함께 지웠다. 정제는 Flower 전달만 있다.
"""
from __future__ import annotations

import argparse
import json

import pytest

from scripts import silo_worker
from silo_sdk import synthetic


class _CleanClient:
    """레시피 조회 대역."""

    def __init__(self, recipe: dict) -> None:
        self.recipe = recipe

    def fetch_cleaning_recipe(self, name, version):
        return self.recipe


def _install(monkeypatch, client: _CleanClient) -> None:
    monkeypatch.setattr(silo_worker, "SiloClient", lambda *_a, **_k: client)


# ---------- 사일로 간 수직 정렬 (align, F4) ----------

ALIGN_RECIPE = {
    "steps": [
        {"type": "map_schema", "params": {"sources": ["period_a", "period_b", "entity"]}},
        {"type": "union_sources",
         "params": {"sources": ["period_a", "period_b"], "into": "periods"}},
        {"type": "join_sources", "params": {"left": "periods", "right": "entity", "into": "base"}},
        {"type": "validate_schema", "params": {}},
    ],
    "mapping": {**synthetic.HVC_MAPPING, "common_schema": {
        k: v for k, v in synthetic.HVC_MAPPING["common_schema"].items() if k != "x2"}},
}


class _AlignClient(_CleanClient):
    def __init__(self) -> None:
        super().__init__(ALIGN_RECIPE)
        self.submitted: list[str] = []
        self.polls = 0
        self.align_report: dict = {}

    def submit_alignment_keys(self, alignment_id, hashed_keys):
        self.submitted = list(hashed_keys)
        return {}

    def get_alignment_intersection(self, alignment_id):
        from silo_sdk.client import SiloClientError

        self.polls += 1
        if self.polls == 1:
            raise SiloClientError(409, "다른 사일로 대기")
        return {"status": "ready", "hashed_keys": sorted(self.submitted)[:5]}

    def report_alignment(self, alignment_id, matched, excluded, order_digest):
        self.align_report = {"matched": matched, "excluded": excluded,
                             "order_digest": order_digest}
        return {}


def _align_args(tmp_path) -> argparse.Namespace:
    return argparse.Namespace(central="http://c", silo_id="silo-4", alignment_id="a1",
                              recipe_name="r", recipe_version="1.0.0", data_dir=str(tmp_path),
                              wait=5.0, poll_interval=0.0)


@pytest.mark.unit
def test_align_sends_only_hmac_digests_and_keeps_intersection(tmp_path, monkeypatch, capsys):
    import csv
    import re

    monkeypatch.setenv("FED_ALIGN_KEY", "silo-shared-align-key-for-tests")
    client = _AlignClient()
    _install(monkeypatch, client)

    silo_worker.run_align(_align_args(tmp_path))

    assert client.submitted and all(re.fullmatch(r"[0-9a-f]{64}", h) for h in client.submitted)
    raw_ids = {r["eid"] for r in silo_worker.load_local_sources("silo-4", str(tmp_path))["entity"]}
    assert not raw_ids & set(client.submitted)
    assert client.align_report["matched"] == 5
    assert client.align_report["excluded"] == len(client.submitted) - 5
    with (tmp_path / "aligned-a1.csv").open(encoding="utf-8", newline="") as f:
        aligned = list(csv.DictReader(f))
    assert len(aligned) == 5  # 교집합 엔터티만, 서버가 준 순서대로 로컬에 남긴다
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert out["intersection"] == 5 and out["order_digest"] == client.align_report["order_digest"]


@pytest.mark.unit
def test_align_requires_silo_key_before_any_request(tmp_path, monkeypatch):
    monkeypatch.delenv("FED_ALIGN_KEY", raising=False)
    client = _AlignClient()
    _install(monkeypatch, client)

    with pytest.raises(SystemExit, match="FED_ALIGN_KEY"):
        silo_worker.run_align(_align_args(tmp_path))
    assert client.submitted == []


# ---------- align 재개 (R-F1 D6) ----------


class _ResumeClient(_AlignClient):
    """이미 제출한 상태(409)를 흉내 낸다. server_keys = 서버에 남아 있는 이전 제출."""

    def __init__(self, server_keys=None) -> None:
        super().__init__()
        self.server_keys = server_keys

    def submit_alignment_keys(self, alignment_id, hashed_keys):
        from silo_sdk.client import SiloClientError

        self.submitted = list(hashed_keys)
        raise SiloClientError(409, "이미 제출함")

    def get_alignment(self, alignment_id):
        from silo_sdk.alignment import order_digest

        keys = sorted(set(self.server_keys if self.server_keys is not None else self.submitted))
        return {"participants": [{"silo_id": "silo-4", "submitted": len(keys),
                                  "submitted_digest": order_digest(keys)}]}


@pytest.mark.unit
def test_align_rerun_resumes_after_duplicate_submit(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("FED_ALIGN_KEY", "silo-shared-align-key-for-tests")
    client = _ResumeClient()
    _install(monkeypatch, client)

    silo_worker.run_align(_align_args(tmp_path))

    assert client.align_report["matched"] == 5
    events = [json.loads(x) for x in capsys.readouterr().out.strip().splitlines()]
    assert events[0]["event"] == "already_submitted"


@pytest.mark.unit
@pytest.mark.parametrize("server_keys", [
    ["a" * 64, "b" * 64, "c" * 64],  # 건수가 다름
    None,  # 아래에서 같은 건수·다른 집합으로 바꾼다
], ids=["different-count", "same-count-different-set"])
def test_align_rerun_with_different_submission_stops(tmp_path, monkeypatch, server_keys):
    monkeypatch.setenv("FED_ALIGN_KEY", "silo-shared-align-key-for-tests")
    if server_keys is None:  # 지금 제출할 다이제스트와 건수는 같고 하나만 다른 집합
        from silo_sdk.alignment import hash_ids

        rows = silo_worker.clean_local("silo-4", str(tmp_path), ALIGN_RECIPE)[1]
        mine = sorted(hash_ids((r["id"] for r in rows), b"silo-shared-align-key-for-tests"))
        server_keys = mine[1:] + ["f" * 64]
        assert len(server_keys) == len(mine) and set(server_keys) != set(mine)
    client = _ResumeClient(server_keys=server_keys)
    _install(monkeypatch, client)

    with pytest.raises(SystemExit, match="다릅니다"):
        silo_worker.run_align(_align_args(tmp_path))
    assert client.align_report == {}  # 보고·정렬 파일까지 가지 않는다
    assert not (tmp_path / "aligned-a1.csv").exists()


@pytest.mark.unit
def test_align_rerun_after_local_data_changed_stops_against_real_service(tmp_path, monkeypatch):
    """N1 — 대기 초과 뒤 로컬 원천이 바뀐 채 재실행하면 이전 제출과 다른 집합이므로 중단한다."""
    from silo_sdk import synthetic

    monkeypatch.setenv("FED_ALIGN_KEY", "silo-shared-align-key-for-tests")
    _service_clients(monkeypatch)
    from models.alignment_schemas import AlignmentJobCreate
    from services import alignment_service

    alignment_service.create_alignment(AlignmentJobCreate(alignment_id="a1",
                                                          silo_ids=["silo-4", "silo-5"]))
    args4 = _align_args(tmp_path / "4")
    args4.wait = 0.0
    with pytest.raises(SystemExit, match="다시 실행"):
        silo_worker.run_align(args4)
    args5 = _align_args(tmp_path / "5")
    args5.silo_id = "silo-5"
    silo_worker.run_align(args5)

    # silo-4 원천을 silo-5 것으로 바꿔 놓는다 (같은 레시피, 다른 엔터티 집합)
    synthetic.write_sources("silo-5", tmp_path / "4")
    with pytest.raises(SystemExit, match="다릅니다"):
        silo_worker.run_align(args4)

    job = alignment_service.get_alignment("a1")
    silo4 = next(p for p in job.participants if p.silo_id == "silo-4")
    assert silo4.matched is None and job.order_consistent is None
    assert not (tmp_path / "4" / "aligned-a1.csv").exists()


def _service_clients(monkeypatch) -> None:
    """워커의 SiloClient를 실제 정렬 서비스에 바로 잇는다 (HTTP 대신 함수 호출)."""
    from fastapi import HTTPException

    from models.alignment_schemas import AlignmentReport, AlignmentSubmit
    from services import alignment_service
    from silo_sdk.client import SiloClientError

    def call(fn, *a):
        try:
            return fn(*a).model_dump()
        except HTTPException as exc:
            raise SiloClientError(exc.status_code, str(exc.detail)) from exc

    class _ServiceClient:
        def __init__(self, silo_id):
            self.silo_id = silo_id

        def fetch_cleaning_recipe(self, name, version):
            return ALIGN_RECIPE

        def submit_alignment_keys(self, alignment_id, hashed_keys):
            return call(alignment_service.submit_hashes, alignment_id,
                        AlignmentSubmit(silo_id=self.silo_id, hashed_keys=hashed_keys))

        def get_alignment_intersection(self, alignment_id):
            return call(alignment_service.get_intersection, alignment_id, self.silo_id)

        def get_alignment(self, alignment_id):
            return call(alignment_service.get_alignment, alignment_id)

        def report_alignment(self, alignment_id, matched, excluded, order_digest):
            return call(alignment_service.report_alignment, alignment_id, AlignmentReport(
                silo_id=self.silo_id, matched=matched, excluded=excluded,
                order_digest=order_digest))

    monkeypatch.setattr(silo_worker, "SiloClient", lambda _c, silo_id, **_k: _ServiceClient(silo_id))


@pytest.mark.unit
def test_align_timeout_then_rerun_completes_against_real_service(tmp_path, monkeypatch):
    """대기 한계 초과 → 상대 사일로 제출 → 같은 명령 재실행이 교집합·정렬·보고까지 끝난다."""
    from models.alignment_schemas import AlignmentJobCreate
    from services import alignment_service

    monkeypatch.setenv("FED_ALIGN_KEY", "silo-shared-align-key-for-tests")
    _service_clients(monkeypatch)
    alignment_service.create_alignment(AlignmentJobCreate(alignment_id="a1",
                                                          silo_ids=["silo-4", "silo-5"]))
    args4 = _align_args(tmp_path / "4")
    args4.wait = 0.0

    with pytest.raises(SystemExit, match="다시 실행"):
        silo_worker.run_align(args4)
    args5 = _align_args(tmp_path / "5")
    args5.silo_id = "silo-5"
    silo_worker.run_align(args5)
    silo_worker.run_align(args4)  # 재실행 — 409 중복 제출에서 멈추지 않고 이어서 진행

    job = alignment_service.get_alignment("a1")
    assert job.order_consistent is True
    assert all(p.matched == job.intersection_size > 0 for p in job.participants)
