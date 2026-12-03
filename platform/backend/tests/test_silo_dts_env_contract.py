"""dts 준비 계약 (계획 v4.6 D1·D2) — 사일로 6곳 환경과 entrypoint의 정제 전달 분기.

D1: FED_HDFS_AUTOSTART(기본 0)·FED_HDFS_URL(기본 빈 값)이 사일로 6곳에 넘어가고, 기본값이면 지금처럼
    HDFS를 띄우지도 쓰지도 않는다.
D2: FED_CLEANING_TRANSPORT(기본 flower)가 사일로 6곳에 넘어가고, entrypoint는 rest면 clean-loop만,
    flower면 clean-flower만 띄운다(같은 몫을 두 경로가 점유하지 않게, Q51).
"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from silo_sdk import hdfs

PLATFORM = Path(__file__).resolve().parents[2]
SILOS = [f"silo-{i}" for i in range(1, 7)]
WORKER = "/opt/silo_scripts/silo_worker.py"
START = "# 정제 전달은 하나만 띄운다"
END = "# live 학습"


@pytest.fixture(scope="module")
def services() -> dict:
    return yaml.safe_load((PLATFORM / "compose.yaml").read_text(encoding="utf-8"))["services"]


def _entrypoint(n: int) -> str:
    return (PLATFORM / "silo" / f"entrypoint.silo{n}.sh").read_text(encoding="utf-8")


# ---------- D1 ----------


@pytest.mark.unit
def test_hdfs_switch_and_url_reach_all_six_silos(services):
    for silo in SILOS:
        env = services[silo]["environment"]
        assert env["FED_HDFS_AUTOSTART"] == "${FED_HDFS_AUTOSTART:-0}", silo
        assert env["FED_HDFS_URL"] == "${FED_HDFS_URL:-}", silo


@pytest.mark.unit
def test_hdfs_defaults_keep_current_behaviour(tmp_path, monkeypatch):
    monkeypatch.setenv(hdfs.URL_ENV, "")  # compose 기본값 그대로
    out = tmp_path / "out"
    out.mkdir()
    assert hdfs.store(out, b"[]", "0" * 64) is None
    assert list(out.iterdir()) == []  # HDFS 대조 기록도 남기지 않는다
    for n in range(1, 7):
        assert '[ "${FED_HDFS_AUTOSTART:-0}" = "1" ]' in _entrypoint(n)  # 0이면 HDFS를 띄우지 않는다
