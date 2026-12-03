"""자원 샘플 storage 선택 필드(H3) — 사일로 안 HDFS 구성 값 수집·저장·요약"""
from __future__ import annotations

import io
import json

import pytest

from models.resource_schemas import ResourceSample
from scripts import silo_worker
from services import resource_service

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


def _fake_jmx(beans: dict[str, dict]):
    def urlopen(url, timeout):
        name = url.split("qry=", 1)[1]
        if name not in beans:
            raise OSError("connection refused")
        return io.BytesIO(json.dumps({"beans": [beans[name]]}).encode())
    return urlopen


@pytest.mark.unit
def test_sample_storage_reads_namenode_and_datanode(monkeypatch):
    monkeypatch.setattr(silo_worker.urllib.request, "urlopen", _fake_jmx({
        "Hadoop:service=NameNode,name=FSNamesystemState": {"NumLiveDataNodes": 1},
        "Hadoop:service=NameNode,name=FSNamesystem": {"BlocksTotal": 7},
        "Hadoop:service=DataNode,name=DataNodeInfo": {
            "VolumeInfo": json.dumps({"/hadoop/dn1/data": {}, "/hadoop/dn2/data": {}})},
    }))

    assert silo_worker.sample_storage() == {"datanodes": 1, "disks": 2, "blocks": 7}


@pytest.mark.unit
def test_sample_storage_keeps_what_it_measured(monkeypatch):
    monkeypatch.setattr(silo_worker.urllib.request, "urlopen", _fake_jmx({
        "Hadoop:service=NameNode,name=FSNamesystemState": {"NumLiveDataNodes": 0},
        "Hadoop:service=DataNode,name=DataNodeInfo": {"VolumeInfo": "not json"},
    }))

    assert silo_worker.sample_storage() == {"datanodes": 0, "disks": None, "blocks": None}


@pytest.mark.unit
def test_sample_storage_is_none_when_hdfs_is_off(monkeypatch):
    monkeypatch.setattr(silo_worker.urllib.request, "urlopen", _fake_jmx({}))

    assert silo_worker.sample_storage() is None
