"""사일로 배포 계약 (F9) — 워커는 마운트로 들어가고(docker cp 없음) 수집기는 기동 때 자동 시작"""
from __future__ import annotations

from pathlib import Path

import pytest
import yaml

PLATFORM = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
SILOS = [f"silo-{i}" for i in range(1, 7)]
WORKER = "/opt/silo_scripts/silo_worker.py"
INBOX = "/srv/flower-inbox"  # silo_sdk.cleaning_handoff.DEFAULT_INBOX


@pytest.fixture(scope="module")
def services() -> dict:
    return yaml.safe_load((PLATFORM / "compose.yaml").read_text(encoding="utf-8"))["services"]


@pytest.mark.unit
def test_silos_mount_worker_scripts_and_sdk_read_only(services):
    for silo in SILOS:
        volumes = services[silo]["volumes"]
        assert "./backend/scripts:/opt/silo_scripts:ro" in volumes, silo
        assert "./backend/silo_sdk:/opt/silo_sdk:ro" in volumes, silo


@pytest.mark.unit
def test_silo_environment_names_the_silo_and_central(services):
    for silo in SILOS:
        env = services[silo]["environment"]
        assert env["FED_SILO_ID"] == silo
        assert env["FED_CENTRAL"] == "http://fed-backend:8000"
        assert env["FED_SILO_DATA_DIR"] == "/srv/silo-data"
        assert env["FED_ALIGN_KEY"] == "${FED_ALIGN_KEY:-}"
        assert env["FED_MONITOR_AUTOSTART"] == "${FED_MONITOR_AUTOSTART:-1}"


@pytest.mark.unit
def test_silos_publish_no_host_ports_7001_to_7012(services):
    for silo in SILOS:
        hosts = {int(str(p).split(":")[-2]) for p in services[silo].get("ports", [])}
        assert not hosts & set(range(7001, 7013)), silo


@pytest.mark.unit
def test_align_key_is_never_given_to_the_backend(services):
    assert "FED_ALIGN_KEY" not in services["backend"].get("environment", {})


@pytest.mark.unit
@pytest.mark.parametrize("n", range(1, 7))
def test_entrypoint_autostarts_monitor_under_a_restart_loop(n):
    text = (PLATFORM / "silo" / f"entrypoint.silo{n}.sh").read_text(encoding="utf-8")

    block = text[text.index("FED_MONITOR_AUTOSTART"):text.index("tail -f /dev/null")]
    assert f"{WORKER} monitor" in block
    assert "while true" in block and "sleep" in block  # 죽으면 다시 띄운다
    assert '"$FED_CENTRAL"' in block and '"$FED_SILO_ID"' in block


@pytest.mark.unit
@pytest.mark.parametrize("name", ["e2e_phase1.py", "e2e_phase2.py"])
def test_e2e_drivers_use_the_mounted_worker(name):
    text = (SCRIPTS / name).read_text(encoding="utf-8")

    assert "docker cp" not in text
    assert "/tmp/silo_worker.py" not in text
    assert WORKER in text


@pytest.mark.unit
@pytest.mark.parametrize("name", ["e2e_phase1.py", "e2e_phase2.py"])
def test_process_match_patterns_do_not_match_the_calling_shell(name):
    """`sh -c "pgrep -f 'silo_worker.py monitor'"` 은 sh 자신의 명령줄과 맞아 늘 0이다(R-F1 D5).

    패턴 첫 글자를 [s] 처럼 감싸면 정규식은 같은 프로세스를 찾되 sh 명령줄과는 맞지 않는다.
    """
    import re

    text = (SCRIPTS / name).read_text(encoding="utf-8")
    patterns = re.findall(r"p(?:grep|kill) -f '([^']*)'", text)
    assert all(p.startswith("[") for p in patterns), patterns


@pytest.mark.unit
def test_flower_services_read_silo_data_only_and_stay_bounded():
    """Flower 서비스(platform/flower): SuperNode는 사일로 학습 볼륨 읽기 전용, 호스트 포트 0, 서비스당 512m·CPU 1."""
    flower = yaml.safe_load((PLATFORM / "flower" / "compose.yaml").read_text(encoding="utf-8"))
    services = flower["services"]
    assert flower["networks"]["flower"]["internal"] is True
    nodes = {name: spec for name, spec in services.items() if name.startswith("supernode")}
    assert sorted(spec["environment"]["SILO_ID"] for spec in nodes.values()) == SILOS
    for name, spec in services.items():
        assert "ports" not in spec and "container_name" not in spec, name
        assert (spec["mem_limit"], spec["cpus"]) == ("512m", "1.0"), name
    for spec in nodes.values():
        assert spec["networks"] == ["flower"]
        writable = [v["target"] for v in spec["volumes"] if v["read_only"] is not True]
        assert writable == [INBOX]  # 쓰는 곳은 정제 전달 폴더뿐, 학습 볼륨은 읽기 전용
    assert services["superlink"]["volumes"] == ["exchange:/srv/flower-exchange"]
    test = yaml.safe_load((PLATFORM / "flower" / "compose.test.yaml").read_text(encoding="utf-8"))["services"]
    assert "ports" not in test["test-backend"]
    assert test["test-backend"]["environment"]["FED_FLOWER_EXCHANGE_DIR"] == "/srv/flower-exchange"


@pytest.mark.unit
def test_silos_publish_no_host_ports(services):
    """Phase 0: 사일로 SSH·Docker API·MinIO를 호스트에 공개하지 않는다 — 접근은 fed-net과 docker exec."""
    for silo in SILOS:
        assert "ports" not in services[silo], silo


@pytest.mark.unit
@pytest.mark.parametrize("name", ["Dockerfile.silo", *(f"Dockerfile.silo{i}" for i in range(1, 7))])
def test_silo_images_ship_no_ssh_server_or_default_accounts(name):
    text = (PLATFORM / "silo" / name).read_text(encoding="utf-8")
    for banned in ("openssh-server", "chpasswd", "PermitRootLogin", "useradd", "EXPOSE 22 "):
        assert banned not in text, (name, banned)


@pytest.mark.unit
@pytest.mark.parametrize("name", ["entrypoint.sh", *(f"entrypoint.silo{i}.sh" for i in range(1, 7))])
def test_silo_entrypoints_start_no_ssh(name):
    assert "service ssh" not in (PLATFORM / "silo" / name).read_text(encoding="utf-8")


@pytest.mark.unit
def test_silo_and_supernode_share_one_cleaning_inbox_per_silo(services):
    """F5: 사일로 N과 SuperNode N이 같은 이름의 전달 폴더 볼륨을 같은 경로에 붙인다(다른 사일로 것은 안 붙임)."""
    from silo_sdk.cleaning_handoff import DEFAULT_INBOX, INBOX_ENV

    platform = yaml.safe_load((PLATFORM / "compose.yaml").read_text(encoding="utf-8"))
    flower = yaml.safe_load((PLATFORM / "flower" / "compose.yaml").read_text(encoding="utf-8"))
    assert INBOX == DEFAULT_INBOX
    for n, silo in enumerate(SILOS, start=1):
        spec = services[silo]
        assert spec["environment"][INBOX_ENV] == INBOX
        mounts = [v for v in spec["volumes"] if v.endswith(f":{INBOX}")]
        assert mounts == [f"silo{n}-flower-inbox:{INBOX}"], silo
        assert platform["volumes"][f"silo{n}-flower-inbox"]["name"] == f"silo-{n}-flower-inbox"
        node = next(s for s in flower["services"].values()
                    if s.get("environment", {}).get("SILO_ID") == silo)
        assert node["environment"][INBOX_ENV] == INBOX
        inbox = [v for v in node["volumes"] if v["target"] == INBOX]
        assert len(inbox) == 1 and inbox[0]["read_only"] is False
        volume = flower["volumes"][inbox[0]["source"]]
        assert volume == {"external": True, "name": f"silo-{n}-flower-inbox"}, silo
    assert services["backend"]["environment"][
        "FED_CLEANING_TRANSPORT"] == "${FED_CLEANING_TRANSPORT:-flower}"
    assert INBOX_ENV not in services["backend"]["environment"]  # 중앙은 전달 폴더를 보지 않는다
