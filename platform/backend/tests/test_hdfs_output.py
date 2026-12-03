"""H2 정제 출력 HDFS 저장 — 표준 라이브러리 http.server로 만든 가짜 WebHDFS로 PUT·GET 대조."""
from __future__ import annotations

import hashlib
import json
import threading
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

import pytest

from silo_sdk import cleaning_output, hdfs

RECIPE = {"name": "r", "version": "1.0.0", "steps": [{"type": "dedupe", "params": {"keys": ["id"]}}]}
JOB = {"job_id": "job-1", "dataset_label": "rows", "generation": 0}


class FakeWebHdfs(BaseHTTPRequestHandler):
    """NameNode(/webhdfs/v1)는 307로 DataNode(/dn)를 가리키고, DataNode가 본문을 저장·반환한다."""

    files: dict[str, bytes] = {}
    calls: list[tuple[str, str, dict]] = []
    corrupt = False
    create_status = 307

    def log_message(self, *_):
        pass

    def _route(self):
        parts = urlsplit(self.path)
        query = {k: v[0] for k, v in parse_qs(parts.query).items()}
        self.calls.append((self.command, parts.path, query))
        return parts.path, query

    def _redirect(self, path):
        self.send_response(307)
        self.send_header("Location", f"http://127.0.0.1:{self.server.server_port}/dn{path}")
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_PUT(self):
        path, query = self._route()
        if path.startswith("/webhdfs/v1/"):
            if self.create_status != 307:
                self.send_response(self.create_status)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            return self._redirect(path[len("/webhdfs/v1"):])
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.files[path[len("/dn"):]] = body
        self.send_response(201)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        path, _ = self._route()
        if path.startswith("/webhdfs/v1/"):
            return self._redirect(path[len("/webhdfs/v1"):])
        body = self.files[path[len("/dn"):]]
        body = body + b" " if self.corrupt else body
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


@pytest.fixture
def webhdfs(monkeypatch):
    FakeWebHdfs.files, FakeWebHdfs.calls = {}, []
    FakeWebHdfs.corrupt, FakeWebHdfs.create_status = False, 307
    server = ThreadingHTTPServer(("127.0.0.1", 0), FakeWebHdfs)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    monkeypatch.setenv(hdfs.URL_ENV, f"http://127.0.0.1:{server.server_port}/webhdfs/v1")
    monkeypatch.delenv(hdfs.USER_ENV, raising=False)
    yield FakeWebHdfs
    server.shutdown()
    server.server_close()


def run(tmp_path, attempt="a" * 32):
    tmp_path.mkdir(exist_ok=True)
    (tmp_path / "rows.csv").write_text("id,x\n1,a\n1,a\n2,b\n", encoding="utf-8")
    return cleaning_output.execute(str(tmp_path), "silo-1", JOB,
                                   {"shard_index": 0, "attempt_id": attempt}, RECIPE)


def test_output_put_and_readback_sha_matches_output_hash(tmp_path, webhdfs):
    manifest = run(tmp_path)
    destination = cleaning_output.output_path(str(tmp_path), manifest["output_id"])
    hdfs_path = f"{hdfs.ROOT}/{manifest['output_id']}/rows.json"
    assert hashlib.sha256(webhdfs.files[hdfs_path]).hexdigest() == manifest["output_hash"]
    readback = json.loads((destination / hdfs.READBACK_FILE).read_text(encoding="utf-8"))
    assert readback == {"hdfs_path": hdfs_path, "sha256": manifest["output_hash"],
                        "bytes": len(webhdfs.files[hdfs_path]), "output_hash": manifest["output_hash"]}
    assert [(m, q["op"], q["user.name"]) for m, p, q in webhdfs.calls if p.startswith("/webhdfs")] == [
        ("PUT", "CREATE", "root"), ("GET", "OPEN", "root")]
    assert cleaning_output.load_output(str(tmp_path), manifest)[1] == manifest


def test_readback_mismatch_leaves_no_manifest(tmp_path, webhdfs):
    webhdfs.corrupt = True
    with pytest.raises(OSError, match="sha256"):
        run(tmp_path)
    [destination] = (tmp_path / ".cleaned").iterdir()
    assert not (destination / "manifest.json").exists()
    assert not (destination / hdfs.READBACK_FILE).exists()


def test_without_hdfs_url_behaves_as_before(tmp_path, webhdfs, monkeypatch):
    with_hdfs = run(tmp_path / "a")
    monkeypatch.delenv(hdfs.URL_ENV)
    calls = len(webhdfs.calls)
    without = run(tmp_path / "b")
    assert len(webhdfs.calls) == calls  # HDFS를 부르지 않는다
    destination = cleaning_output.output_path(str(tmp_path / "b"), without["output_id"])
    assert not (destination / hdfs.READBACK_FILE).exists()
    assert sorted(p.name for p in destination.iterdir()) == [
        "execution.lock", "inputs", "manifest.json", "recipe.json", "rows.json"]
    assert without["output_hash"] == with_hdfs["output_hash"]  # HDFS 유무로 출력이 바뀌지 않는다


def test_create_error_is_raised(tmp_path, webhdfs):
    webhdfs.create_status = 403
    with pytest.raises(urllib.error.HTTPError):
        run(tmp_path)


def test_create_without_datanode_location_fails(tmp_path, webhdfs):
    webhdfs.create_status = 200
    with pytest.raises(OSError, match="DataNode"):
        run(tmp_path)


def test_user_name_from_env(tmp_path, webhdfs, monkeypatch):
    monkeypatch.setenv(hdfs.USER_ENV, "hdfs")
    run(tmp_path)
    assert {q["user.name"] for _, p, q in webhdfs.calls if p.startswith("/webhdfs")} == {"hdfs"}
