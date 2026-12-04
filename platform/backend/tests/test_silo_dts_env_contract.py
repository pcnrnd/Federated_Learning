"""dts 준비 계약 (계획 v4.6 D1·D2) — 사일로 6곳 환경과 entrypoint의 정제 전달 분기.

D1: FED_HDFS_AUTOSTART(기본 0)·FED_HDFS_URL(기본 빈 값)이 사일로 6곳에 넘어가고, 기본값이면 지금처럼
    HDFS를 띄우지도 쓰지도 않는다.
D2: FED_CLEANING_TRANSPORT(기본 flower)가 사일로 6곳에 넘어가고, entrypoint는 rest면 clean-loop만,
    flower면 clean-flower만 띄운다(같은 몫을 두 경로가 점유하지 않게, Q51).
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


# ---------- D2 ----------


@pytest.mark.unit
def test_cleaning_transport_reaches_all_six_silos_with_the_central_default(services):
    central = services["backend"]["environment"]["FED_CLEANING_TRANSPORT"]
    for silo in SILOS:
        assert services[silo]["environment"]["FED_CLEANING_TRANSPORT"] == central == (
            "${FED_CLEANING_TRANSPORT:-flower}"), silo


@pytest.mark.unit
@pytest.mark.parametrize("n", range(1, 7))
def test_entrypoint_starts_rest_loop_only_for_rest_and_flower_only_for_flower(n):
    block = _entrypoint(n)[_entrypoint(n).index(START):_entrypoint(n).index(END)]
    rest = block[:block.index(f"{WORKER} clean-loop")]
    flower = block[block.index(f"{WORKER} clean-loop"):block.index(f"{WORKER} clean-flower")]
    assert 'FED_CLEANING_TRANSPORT="${FED_CLEANING_TRANSPORT:-flower}"' in block
    assert rest.count('[ "$FED_CLEANING_TRANSPORT" = "rest" ]') == 1
    assert flower.count('[ "$FED_CLEANING_TRANSPORT" = "flower" ]') == 1
    assert block.count("CLEANING_PID=$!") == 2  # 어느 쪽이 떠도 종료 처리에 걸린다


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
@pytest.mark.parametrize("value, started", [
    ("rest", ["clean-loop"]), ("flower", ["clean-flower"]), (None, ["clean-flower"]), ("both", []),
])
def test_entrypoint_cleaning_branch_runs_one_worker(tmp_path, value, started):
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
                        f"python3() {{ echo \"$2\" >> '{log.as_posix()}'; }}\n"
                        + block + "wait\n").encode("utf-8"))
    env = {**os.environ, "FED_CLEANING_AUTOSTART": "1", "FED_CENTRAL": "http://fed-backend:8000",
           "FED_SILO_ID": "silo-1"}
    env.pop("FED_CLEANING_TRANSPORT", None)
    if value is not None:
        env["FED_CLEANING_TRANSPORT"] = value

    result = subprocess.run([bash, script.as_posix()], env=env, capture_output=True, timeout=60)

    assert result.returncode == 0, result.stderr.decode("utf-8", "replace")
    assert (log.read_text(encoding="utf-8").split() if log.exists() else []) == started
    assert (b"not rest|flower" in result.stderr) is (value == "both")
