"""사일로 HDFS 계약 (H1) — 사일로 안 HDFS는 켤 때만 뜨고, 옛 객체 저장소 블록·파일·호스트 포트는 없다"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

SILO_DIR = Path(__file__).resolve().parents[2] / "silo"
HDFS_COMPOSE = "/usr/local/bin/compose.hdfs.yaml"
OLD_STORE = "min" + "io"  # 검사 대상 이름. 이 파일 자체가 저장소 검색에 걸리지 않게 나눠 쓴다
ENTRYPOINTS = ["entrypoint.sh", *(f"entrypoint.silo{n}.sh" for n in range(1, 7))]
DOCKERFILES = ["Dockerfile.silo", *(f"Dockerfile.silo{n}" for n in range(1, 7))]


def _read(name: str) -> str:
    return (SILO_DIR / name).read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def hdfs() -> dict:
    return yaml.safe_load(_read("compose.hdfs.yaml"))


@pytest.mark.unit
def test_hdfs_is_one_bounded_container_on_loopback(hdfs):
    (name, spec), = hdfs["services"].items()
    env = spec["environment"]
    assert name == "hdfs" and spec["container_name"] == "hdfs-silo${SILO_NUM:-}"
    assert spec["image"] == "apache/hadoop:3" and spec["pull_policy"] == "never"
    assert spec["mem_limit"] == "512m"
    assert spec["network_mode"] == "host" and "ports" not in spec
    assert env["HDFS-SITE.XML_dfs.replication"] == "1"
    assert len(env["HDFS-SITE.XML_dfs.datanode.data.dir"].split(",")) == 2
    assert "-Xmx160m" in env["HDFS_NAMENODE_OPTS"] and "-Xmx112m" in env["HDFS_DATANODE_OPTS"]
    for opts in (env["HDFS_NAMENODE_OPTS"], env["HDFS_DATANODE_OPTS"]):  # 힙 밖 상한(512m 안 OOM 방지)
        assert all(f in opts for f in ("-XX:MaxMetaspaceSize=", "-XX:ReservedCodeCacheSize=", "-Xss"))
    assert env["MALLOC_ARENA_MAX"] == "2"
    assert env["HDFS-SITE.XML_dfs.datanode.hostname"] == "127.0.0.1"  # WebHDFS 넘김 주소
    addresses = [v for k, v in env.items() if k.endswith(("address", "defaultFS"))]
    assert addresses and all("127.0.0.1:" in v for v in addresses), addresses
    assert all(not v.startswith("/") and ":" in v for v in spec["volumes"])  # named volume만
    script = spec["command"][-1]
    assert "wait -n" not in script  # 이미지 bash 4.2에는 없다
    assert "$$nn" in script and "$$dn" in script  # compose 치환을 피한 셸 변수


@pytest.mark.unit
@pytest.mark.parametrize("name", ENTRYPOINTS)
def test_entrypoint_starts_hdfs_only_when_asked(name):
    text = _read(name)
    head = text[text.index("# 4. HDFS"):text.index("HDFS_COMPOSE=")]
    block = text[text.index("HDFS_COMPOSE="):]
    block = block[:block.index("\nfi\n") + 4]

    assert OLD_STORE not in text.lower()
    assert '"${FED_HDFS_AUTOSTART:-0}" = "1"' in block  # 기본은 끔
    assert HDFS_COMPOSE in block and "up -d" in block
    assert "exit" not in block  # HDFS가 안 떠도 수집기·학습 기동은 이어진다
    n = re.search(r"silo(\d)", name)
    assert f"export SILO_NUM={n.group(1)}" in head if n else "export SILO_NUM\n" in head


@pytest.mark.unit
@pytest.mark.parametrize("name", DOCKERFILES)
def test_dockerfile_ships_hdfs_compose_and_no_storage_ports(name):
    text = _read(name)

    assert f"COPY compose.hdfs.yaml {HDFS_COMPOSE}" in text
    assert OLD_STORE not in text.lower()
    expose = re.search(r"^EXPOSE (.+)$", text, re.MULTILINE).group(1).split()
    assert expose == ["2375"]  # SSH(22)는 공개 저장소 노출 정리로 없다


@pytest.mark.unit
def test_old_object_store_files_and_host_ports_are_gone():
    assert not list(SILO_DIR.glob(f"compose.{OLD_STORE}*"))
    services = yaml.safe_load(_read("compose.silo.yaml"))["services"]
    for silo, spec in services.items():
        hosts = {int(p.split(":")[0]) for p in spec.get("ports", [])}
        assert not hosts & set(range(7001, 7013)), silo
