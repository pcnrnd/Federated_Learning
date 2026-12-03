"""정제 출력의 HDFS 저장 — 사일로 안 WebHDFS에 rows.json을 PUT하고 다시 GET해 sha256을 대조한다.

표준 라이브러리 urllib만 쓴다. 사일로 환경에 `FED_HDFS_URL`(예: http://127.0.0.1:9870/webhdfs/v1)이
있을 때만 동작하고, 없으면 아무것도 하지 않는다(지금 동작 그대로). 다시 읽은 sha256이 output_hash와
같을 때만 `hdfs_readback.json`을 남기며, 다르면 OSError로 실패시켜 manifest(성공 표시)가 생기지 않게 한다.
"""
from __future__ import annotations

import hashlib
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

URL_ENV = "FED_HDFS_URL"
USER_ENV = "FED_HDFS_USER"
DEFAULT_USER = "root"  # compose.hdfs.yaml이 root(0:0)로 띄우므로 HDFS 관리자 이름이 root다
ROOT = "/fed/cleaned"
TIMEOUT_SECONDS = 60
READBACK_FILE = "hdfs_readback.json"


def _url(base: str, path: str, op: str, **params: str) -> str:
    query = urllib.parse.urlencode({"op": op, "user.name": os.environ.get(USER_ENV) or DEFAULT_USER,
                                    **params})
    return f"{base.rstrip('/')}{urllib.parse.quote(path)}?{query}"


def put(base: str, path: str, data: bytes) -> None:
    """WebHDFS CREATE: NameNode가 307로 DataNode 주소를 주면 그곳에 본문을 PUT한다."""
    request = urllib.request.Request(_url(base, path, "CREATE", overwrite="true"), method="PUT")
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            location = response.headers.get("Location")
    except urllib.error.HTTPError as exc:
        if exc.code != 307:
            raise
        location = exc.headers.get("Location")  # urllib은 PUT의 307을 따라가지 않는다
    if not location:
        raise OSError("WebHDFS CREATE 응답에 DataNode 주소가 없습니다")
    upload = urllib.request.Request(location, data=data, method="PUT",
                                    headers={"Content-Type": "application/octet-stream"})
    with urllib.request.urlopen(upload, timeout=TIMEOUT_SECONDS) as response:
        if response.status != 201:
            raise OSError(f"WebHDFS 쓰기 응답 {response.status}")


def get(base: str, path: str) -> bytes:
    """WebHDFS OPEN: GET의 307은 urllib이 DataNode로 따라간다."""
    with urllib.request.urlopen(_url(base, path, "OPEN"), timeout=TIMEOUT_SECONDS) as response:
        return response.read()


def store(destination: Path, output: bytes, output_hash: str) -> dict | None:
    """`FED_HDFS_URL`이 있으면 rows.json을 HDFS에 쓰고 다시 읽어 대조한 기록을 돌려준다."""
    base = os.environ.get(URL_ENV)
    if not base:
        return None
    path = f"{ROOT}/{Path(destination).name}/rows.json"
    put(base, path, output)
    readback = hashlib.sha256(get(base, path)).hexdigest()
    if readback != output_hash:
        raise OSError("HDFS에서 다시 읽은 정제 출력 sha256이 output_hash와 다릅니다")
    record = {"hdfs_path": path, "sha256": readback, "bytes": len(output), "output_hash": output_hash}
    temporary = Path(destination) / (READBACK_FILE + ".pending")
    temporary.write_text(json.dumps(record, sort_keys=True), encoding="utf-8")
    os.replace(temporary, Path(destination) / READBACK_FILE)
    return record
