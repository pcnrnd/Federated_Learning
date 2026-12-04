"""F4 사일로 Flower 정제 처리기 — 지문 대조, 실행 코어 그대로 호출, dry_run 쓰기 0, 같은 요청 같은 출력."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from silo_sdk import cleaning_flower_runner as runner
from silo_sdk import cleaning_handoff as handoff
from silo_sdk import cleaning_output, hdfs
from silo_sdk.cleaning import recipe_hash

BACKEND = Path(__file__).resolve().parent.parent
PLATFORM = BACKEND.parent
RECIPE = {"name": "r", "version": "1.0.0",
          "steps": [{"type": "dedupe", "params": {"keys": ["id"]}}]}
ROWS = "id,x\n" + "".join(f"{i},v{i}\n" for i in range(12)) + "0,v0\n"


@pytest.fixture(autouse=True)
def importable(monkeypatch):
    monkeypatch.setenv("PYTHONPATH", str(BACKEND))  # 하위 프로세스가 silo_sdk를 찾게
    monkeypatch.delenv(hdfs.URL_ENV, raising=False)


def request(**overrides):
    values = {"job_id": "job-1", "generation": 0, "shard": 0, "attempt": "b" * 32, "silo_id": "silo-1",
              "recipe": RECIPE, "recipe_hash": recipe_hash(RECIPE), "recipe_name": "r",
              "recipe_version": "1.0.0", "dataset_label": "rows", "partitions": 4, "parallelism": 2,
              "deadline": 4e9, "dry_run": False}  # 시간 상한(MAX_SECONDS)으로 줄여 쓴다
    return handoff.validate_request({**values, **overrides})


def data(tmp_path):
    folder = tmp_path / "data"
    folder.mkdir(exist_ok=True)
    (folder / "rows.csv").write_text(ROWS, encoding="utf-8")
    return str(folder)


class Calls:
    def __init__(self, monkeypatch):
        self.commands = []
        real = subprocess.run

        def record(command, *args, **kwargs):
            self.commands.append(command)
            return real(command, *args, **kwargs)
        monkeypatch.setattr(runner.subprocess, "run", record)


def test_executor_command_is_the_execution_core():
    assert runner.EXECUTOR == [sys.executable, "-u", "-m", "silo_sdk.cleaning_executor"]


def test_runs_execution_core_and_matches_direct_execute(tmp_path, monkeypatch):
    calls = Calls(monkeypatch)
    result = runner.process(request(), data(tmp_path), "silo-1")
    assert calls.commands == [runner.EXECUTOR]
    job, shard = runner._job_shard(request())
    other = tmp_path / "direct"
    other.mkdir()
    (other / "rows.csv").write_text(ROWS, encoding="utf-8")
    direct = cleaning_output.execute(str(other), "silo-1", job, shard, RECIPE)  # 같은 입력을 직접 실행
    assert result == {"status": "completed", "dry_run": False, "rows_in": 13, "rows_out": 12,
                      "step_counters": direct["step_counters"], "recipe_hash": recipe_hash(RECIPE),
                      **{k: direct[k] for k in handoff.OUTPUT_FIELDS}}
    handoff.validate_result(result)
    assert (Path(data(tmp_path)) / ".cleaned" / result["output_id"] / "manifest.json").is_file()


@pytest.mark.parametrize("change, code", [
    ({"recipe_hash": "0" * 64}, "recipe_hash_mismatch"),
    ({"recipe": {**RECIPE, "steps": [{"type": "dedupe", "params": {"keys": ["x"]}}]}},
     "recipe_hash_mismatch"),
])
def test_hash_mismatch_runs_nothing(tmp_path, monkeypatch, change, code):
    calls = Calls(monkeypatch)
    result = runner.process(request(**change), data(tmp_path), "silo-1")
    assert result["error"] == code and result["retryable"] is False
    assert calls.commands == [] and not (Path(data(tmp_path)) / ".cleaned").exists()


def test_disallowed_value_runs_nothing(tmp_path, monkeypatch):
    calls = Calls(monkeypatch)
    bad = {**RECIPE, "steps": [{"type": "normalize", "params": {"column": "x", "method": "min-max"}}]}
    result = runner.process(request(recipe=bad, recipe_hash=recipe_hash(bad)), data(tmp_path), "silo-1")
    assert result["error"] == "invalid_recipe" and calls.commands == []


def test_dry_run_counts_only_without_output_or_hdfs(tmp_path, monkeypatch):
    monkeypatch.setenv(hdfs.URL_ENV, "http://127.0.0.1:9/webhdfs/v1")  # 부르면 연결 실패로 드러난다
    calls = Calls(monkeypatch)
    folder = data(tmp_path)
    before = sorted(p.name for p in Path(folder).rglob("*"))
    result = runner.process(request(dry_run=True), folder, "silo-1")
    assert calls.commands == [runner.DRY_RUN]
    assert sorted(p.name for p in Path(folder).rglob("*")) == before  # 출력·HDFS 기록 0
    assert result == {"status": "completed", "dry_run": True, "recipe_hash": recipe_hash(RECIPE),
                      "rows_in": 13, "rows_out": 12,
                      "step_counters": handoff.hide_small(
                          runner.dry_run_counts(folder, runner._job_shard(request())[0], RECIPE)
                          ["step_counters"])}
    assert handoff.DRY_RUN_HIDDEN in result["step_counters"].values()  # 1건 제거는 가린다
    handoff.validate_result(result)


def test_same_request_gives_same_output_and_runs_once(tmp_path, monkeypatch):
    calls = Calls(monkeypatch)
    inbox, folder = tmp_path / "inbox", data(tmp_path)
    identity = handoff.write_request(inbox, request())
    assert runner.cycle(inbox, folder, "silo-1", set()) == 1
    first = handoff.result_path(inbox, identity).read_bytes()
    assert handoff.write_request(inbox, request(deadline=4.5e9)) == identity  # 재전송은 같은 요청
    assert runner.cycle(inbox, folder, "silo-1", set()) == 0
    assert handoff.result_path(inbox, identity).read_bytes() == first
    assert len(calls.commands) == 1
    # 결과 파일을 잃어도 실행 코어가 성공 스냅샷을 다시 써서 같은 결과가 나온다
    handoff.result_path(inbox, identity).unlink()
    assert runner.cycle(inbox, folder, "silo-1", set()) == 1
    assert handoff.result_path(inbox, identity).read_bytes() == first
    assert not list(inbox.rglob("*.pending"))


def test_expired_request_is_not_run_and_not_answered(tmp_path, monkeypatch):
    calls = Calls(monkeypatch)
    inbox = tmp_path / "inbox"
    identity = handoff.write_request(inbox, request(deadline=1.0))
    skipped = set()
    assert runner.cycle(inbox, data(tmp_path), "silo-1", skipped) == 0
    assert calls.commands == [] and identity in skipped
    assert handoff.read_result(inbox, identity) is None


def test_child_timeout_writes_no_result(tmp_path, monkeypatch):
    def slow(*_, **kwargs):
        raise subprocess.TimeoutExpired("x", kwargs["timeout"])
    monkeypatch.setattr(runner.subprocess, "run", slow)
    assert runner.process(request(), data(tmp_path), "silo-1") is None


def test_missing_dataset_is_input_missing(tmp_path):
    folder = tmp_path / "empty"
    folder.mkdir()
    assert runner.process(request(), str(folder), "silo-1")["error"] == "input_missing"
    assert runner.process(request(dry_run=True), str(folder), "silo-1")["error"] == "input_missing"


def test_cleaning_error_is_not_retried(tmp_path):
    bad = {**RECIPE, "steps": [{"type": "no_such_step", "params": {}}]}  # 실행 코어가 거부
    for dry in (False, True):
        result = runner.process(request(recipe=bad, recipe_hash=recipe_hash(bad), dry_run=dry),
                                data(tmp_path), "silo-1")
        assert result["status"] == "failed" and result["retryable"] is False, result


@pytest.mark.parametrize("message, code", [
    ({"type": "error", "message": "boom", "retryable": False}, "cleaning_failed"),
    ({"type": "error", "message": "로컬 정제 실행 실패: FileNotFoundError", "retryable": True},
     "input_missing"),
    ({"type": "error", "message": "로컬 정제 실행 실패: OSError", "retryable": True},
     "execution_interrupted"),
])
def test_error_codes(message, code):
    assert runner._error_code(message) == code


def test_child_without_result_line_is_retryable(monkeypatch):
    monkeypatch.setattr(runner.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a, 1, stdout=b"not json\n{\"type\": \"progress\"}\n", stderr=b""))
    assert runner._child(["x"], {}, 1.0)["retryable"] is True


def test_other_silo_request_is_invalid(tmp_path):
    assert runner.process(request(), data(tmp_path), "silo-2")["error"] == "invalid_request"


def test_cycle_skips_broken_requests_and_survives_write_errors(tmp_path, monkeypatch):
    inbox = tmp_path / "inbox"
    folder = inbox / handoff.REQUESTS
    folder.mkdir(parents=True)
    (folder / f"{'1' * 64}.json").write_text("{", encoding="utf-8")
    (folder / f"{'2' * 64}.json").write_bytes(handoff.encoded(request()))  # ID와 내용이 다름
    skipped = set()
    assert runner.cycle(inbox, data(tmp_path), "silo-1", skipped) == 0
    assert skipped == {"1" * 64, "2" * 64}
    identity = handoff.write_request(inbox, request())

    def denied(*_):
        raise PermissionError("denied")
    monkeypatch.setattr(handoff, "write_result", denied)
    assert runner.cycle(inbox, data(tmp_path), "silo-1", skipped) == 0
    assert identity not in skipped  # 다음 바퀴에 다시 쓴다


def test_cycle_survives_unreadable_inbox(tmp_path, monkeypatch):
    def broken(_):
        raise PermissionError("denied")
    monkeypatch.setattr(handoff, "pending_requests", broken)
    assert runner.cycle(tmp_path, "unused", "silo-1", set()) == 0


def test_run_polls_every_interval(tmp_path, monkeypatch):
    seen, sleeps = [], []
    monkeypatch.setattr(runner, "cycle", lambda *a, **k: seen.append(a[0]) or 0)
    runner.run(tmp_path, "d", "silo-1", poll_interval=2.0, max_cycles=3, sleep=sleeps.append)
    assert len(seen) == 3 and sleeps == [2.0, 2.0]


def test_run_with_signals_installs_term_handler(monkeypatch):
    installed, ran = {}, []
    monkeypatch.setattr(runner.signal, "signal", lambda sig, handler: installed.update({sig: handler}))
    monkeypatch.setattr(runner, "run", lambda *a: ran.append(a))
    runner.run_with_signals(Path("i"), "d", "silo-1", 2.0, 1)
    assert ran == [(Path("i"), "d", "silo-1", 2.0, 1)]
    with pytest.raises(SystemExit):
        installed[runner.signal.SIGTERM]()


def test_dry_run_rejects_path_label(tmp_path):
    with pytest.raises(ValueError):
        runner.dry_run_counts(str(tmp_path), {"dataset_label": "../x"}, RECIPE)


def test_dry_run_mapping_reads_synthetic_sources(tmp_path):
    from silo_sdk import synthetic
    synthetic.write_sources("silo-1", tmp_path)
    recipe = {"steps": synthetic.HVC_STEPS, "mapping": synthetic.HVC_MAPPING}
    counts = runner.dry_run_counts(str(tmp_path), {"dataset_label": "x"}, recipe)
    assert counts["rows_in"] > 0 and counts["rows_out"] > 0


def test_silo_worker_clean_flower_subcommand(monkeypatch, tmp_path):
    sys.path.insert(0, str(BACKEND / "scripts"))
    import silo_worker
    called = []
    monkeypatch.setattr(runner, "run_with_signals", lambda *a: called.append(a))
    monkeypatch.setenv(handoff.INBOX_ENV, str(tmp_path))
    silo_worker.main(["clean-flower", "--silo-id", "silo-3", "--data-dir", "d", "--max-cycles", "1"])
    assert called == [(tmp_path, "d", "silo-3", 2.0, 1)]


@pytest.mark.parametrize("n", range(1, 7))
def test_entrypoint_starts_clean_flower(n):
    text = (PLATFORM / "silo" / f"entrypoint.silo{n}.sh").read_text(encoding="utf-8")
    assert 'silo_worker.py clean-flower --silo-id "$FED_SILO_ID"' in text
    assert text.count("clean-flower") == 1


def test_dry_run_child_entry_point(tmp_path):
    payload = {"data_dir": data(tmp_path), "job": {"dataset_label": "rows"}, "recipe": RECIPE}
    done = subprocess.run(runner.DRY_RUN, input=json.dumps(payload).encode(), capture_output=True,
                          timeout=60, check=True)
    assert json.loads(done.stdout)["counts"]["rows_out"] == 12
