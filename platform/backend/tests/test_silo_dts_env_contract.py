"""dts 준비 계약 (계획 v4.6 D1·D2) — 사일로 6곳 환경과 entrypoint의 정제 전달 분기.

D1: FED_HDFS_AUTOSTART(기본 0)·FED_HDFS_URL(기본 빈 값)이 사일로 6곳에 넘어가고, 기본값이면 지금처럼
    HDFS를 띄우지도 쓰지도 않는다.
D2: 3단계에서 REST 정제를 지워 전달 방식 선택(FED_CLEANING_TRANSPORT)이 없다. entrypoint는 clean-flower만 띄우고
    FED_CENTRAL이 있으면 같은 처리기에 넘겨 분포 수집기도 켠다.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from silo_sdk import hdfs

PLATFORM = Path(__file__).resolve().parents[2]
SILOS = [f"silo-{i}" for i in range(1, 7)]
WORKER = "/opt/silo_scripts/silo_worker.py"
START = "# Flower 정제(query.clean)"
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


# ---------- D2 (3단계: 전달 방식 선택을 지우고 Flower만) ----------


@pytest.mark.unit
def test_cleaning_transport_switch_is_gone(services):
    assert "FED_CLEANING_TRANSPORT" not in services["backend"]["environment"]
    for silo in SILOS:
        assert "FED_CLEANING_TRANSPORT" not in services[silo]["environment"], silo
    for n in range(1, 7):
        assert "FED_CLEANING_TRANSPORT" not in _entrypoint(n) and "clean-loop" not in _entrypoint(n)


@pytest.mark.unit
@pytest.mark.parametrize("n", range(1, 7))
def test_entrypoint_starts_only_the_flower_cleaning_worker(n):
    block = _entrypoint(n)[_entrypoint(n).index(START):_entrypoint(n).index(END)]
    assert block.count(f"{WORKER} clean-flower") == 1
    assert '${FED_CENTRAL:+--central "$FED_CENTRAL"}' in block  # 중앙 주소가 있으면 분포 수집기도
    assert block.count("CLEANING_PID=$!") == 1  # 종료 처리에 걸린다


def _bash() -> str | None:
    candidates = [r"C:\Program Files\Git\bin\bash.exe"] if os.name == "nt" else []
    for path in [*candidates, shutil.which("bash")]:
        if path and Path(path).is_file():
            try:
                if subprocess.run([path, "-c", "echo ok"], capture_output=True, timeout=20).stdout.strip() == b"ok":
                    return path
            except (OSError, subprocess.TimeoutExpired):
                continue
    return None


@pytest.mark.unit
@pytest.mark.parametrize("central, started", [
    ("http://fed-backend:8000", "clean-flower --silo-id silo-1 --central http://fed-backend:8000"),
    (None, "clean-flower --silo-id silo-1"),
])
def test_entrypoint_cleaning_block_runs_flower_worker(tmp_path, central, started):
    """실제 bash로 entrypoint의 정제 구간만 돌린다. python3·sleep은 가짜, 반복은 한 번."""
    bash = _bash()
    if bash is None:
        pytest.skip("bash 없음")
    worker = tmp_path / "silo_worker.py"
    worker.write_text("", encoding="utf-8")
    log = tmp_path / "started.log"
    text = _entrypoint(1)
    block = text[text.index(START):text.index(END)]
    # /tmp/를 먼저 바꾼다: 리눅스 tmp_path는 /tmp/ 아래라 순서가 거꾸로면 worker 경로가 깨진다
    block = block.replace("/tmp/", f"{tmp_path.as_posix()}/").replace(WORKER, worker.as_posix())
    script = tmp_path / "cleaning.sh"
    script.write_bytes(("true() { n=$((${n:-0}+1)); [ \"$n\" -le 1 ]; }\n"  # while true를 한 번만
                        "sleep() { :; }\n"
                        f"python3() {{ shift; echo \"$*\" >> '{log.as_posix()}'; }}\n"
                        + block + "wait\n").encode("utf-8"))
    env = {**os.environ, "FED_CLEANING_AUTOSTART": "1", "FED_SILO_ID": "silo-1"}
    env.pop("FED_CENTRAL", None)
    if central is not None:
        env["FED_CENTRAL"] = central

    result = subprocess.run([bash, script.as_posix()], env=env, capture_output=True, timeout=60)

    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert log.read_text(encoding="utf-8").splitlines() == [started]
