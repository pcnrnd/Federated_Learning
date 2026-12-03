"""자원 샘플 storage 선택 필드(H3) — 사일로 안 HDFS 구성 값 수집·저장·요약"""
from __future__ import annotations

import argparse
import io
import json

import pytest

from models.resource_schemas import ResourceSample
from scripts import silo_worker
from services import resource_service
from silo_sdk.client import SiloClient

TS = "2026-12-03T00:00:00Z"


@pytest.fixture(autouse=True)
def _clean():
    resource_service.clear_samples()
    yield
    resource_service.clear_samples()


def _summary(silo_id: str):
    return next(s for s in resource_service.usage_summary() if s.silo_id == silo_id)


@pytest.mark.unit
def test_storage_is_optional_and_reaches_the_summary():
    resource_service.ingest_sample(ResourceSample(silo_id="silo-1", timestamp=TS))
    resource_service.ingest_sample(ResourceSample(
        silo_id="silo-2", timestamp=TS, storage={"datanodes": 1, "disks": 2, "blocks": 5}))

    assert _summary("silo-1").storage is None
    assert _summary("silo-2").storage.model_dump() == {"datanodes": 1, "disks": 2, "blocks": 5}


@pytest.mark.unit
def test_storage_survives_sqlite_restart(monkeypatch):
    monkeypatch.setenv("FED_STORAGE", "sqlite")
    resource_service.ingest_sample(ResourceSample(
        silo_id="silo-1", timestamp=TS, storage={"datanodes": 1, "disks": 2, "blocks": None}))

    resource_service.clear_samples()

    assert resource_service.latest_sample("silo-1").storage.model_dump() == {
        "datanodes": 1, "disks": 2, "blocks": None}


@pytest.mark.unit
def test_storage_rejects_negative_counts():
    with pytest.raises(ValueError):
        ResourceSample(silo_id="silo-1", timestamp=TS, storage={"datanodes": -1})


@pytest.fixture
def hdfs_on(monkeypatch):
    monkeypatch.setenv("FED_HDFS_AUTOSTART", "1")


def _fake_jmx(beans: dict[str, dict]):
    def urlopen(url, timeout):
        name = url.split("qry=", 1)[1]
        if name not in beans:
            raise OSError("connection refused")
        return io.BytesIO(json.dumps({"beans": [beans[name]]}).encode())
    return urlopen


@pytest.mark.unit
def test_sample_storage_reads_namenode_and_datanode(hdfs_on, monkeypatch):
    monkeypatch.setattr(silo_worker.urllib.request, "urlopen", _fake_jmx({
        "Hadoop:service=NameNode,name=FSNamesystemState": {"NumLiveDataNodes": 1},
        "Hadoop:service=NameNode,name=FSNamesystem": {"BlocksTotal": 7},
        "Hadoop:service=DataNode,name=DataNodeInfo": {
            "VolumeInfo": json.dumps({"/hadoop/dn1/data": {}, "/hadoop/dn2/data": {}})},
    }))

    assert silo_worker.sample_storage() == {"datanodes": 1, "disks": 2, "blocks": 7}


@pytest.mark.unit
def test_sample_storage_keeps_what_it_measured(hdfs_on, monkeypatch):
    monkeypatch.setattr(silo_worker.urllib.request, "urlopen", _fake_jmx({
        "Hadoop:service=NameNode,name=FSNamesystemState": {"NumLiveDataNodes": 0},
        "Hadoop:service=DataNode,name=DataNodeInfo": {"VolumeInfo": "not json"},
    }))

    assert silo_worker.sample_storage() == {"datanodes": 0, "disks": None, "blocks": None}


@pytest.mark.unit
def test_sdk_storage_argument_is_optional_and_old_payloads_still_parse(monkeypatch):
    sent: list[dict] = []
    client = SiloClient("http://c", "silo-1")
    monkeypatch.setattr(client, "_request", lambda _m, _p, body: sent.append(body) or {})

    client.push_resource_sample(1.0, 2.0)  # 기존 호출 그대로
    client.push_resource_sample(1.0, 2.0, storage={"datanodes": 1, "disks": 2, "blocks": 3})

    assert "storage" not in sent[0]  # storage 없는 옛 SDK 판과 같은 payload
    assert ResourceSample(**sent[0]).storage is None
    assert ResourceSample(**sent[1]).storage.model_dump() == {"datanodes": 1, "disks": 2, "blocks": 3}


@pytest.mark.unit
def test_monitor_pushes_the_measured_storage(monkeypatch):
    pushed: list[dict] = []

    class _Client:
        def get_silo(self):
            return {"collect_interval_seconds": 0}

        def push_resource_sample(self, *_a, **kwargs):
            pushed.append(kwargs)

    monkeypatch.setattr(silo_worker, "SiloClient", lambda *_a, **_k: _Client())
    monkeypatch.setattr(silo_worker, "sample_resources", lambda: {
        "cpu_pct": 1.0, "mem_pct": 2.0, "disk_pct": None, "measurement_scope": {}, "unavailable": {}})
    monkeypatch.setattr(silo_worker, "sample_storage", lambda: {"datanodes": 1, "disks": 2, "blocks": 4})
    args = argparse.Namespace(central="http://c", silo_id="silo-1", interval=0, count=1, max_failures=1)

    silo_worker.run_monitor(args)

    assert pushed[0]["storage"] == {"datanodes": 1, "disks": 2, "blocks": 4}


@pytest.mark.unit
def test_sample_storage_is_none_when_hdfs_does_not_answer(hdfs_on, monkeypatch):
    monkeypatch.setattr(silo_worker.urllib.request, "urlopen", _fake_jmx({}))

    assert silo_worker.sample_storage() is None


@pytest.mark.unit
def test_sample_storage_does_not_probe_when_hdfs_switch_is_off(monkeypatch):
    monkeypatch.delenv("FED_HDFS_AUTOSTART", raising=False)
    monkeypatch.setattr(silo_worker.urllib.request, "urlopen", lambda *_a, **_k: pytest.fail("probed"))

    assert silo_worker.sample_storage() is None
