"""Flower 정제 처리기 — 전달 폴더의 query.clean 요청을 이 사일로에서 정제하고 결과 파일을 쓴다.

SuperNode(`flower_app.cleaning_client`)가 `requests/<id>.json`을 두면 2초마다 보고 한 번에 한 요청씩:
1. 규칙 지문 대조와 허용값 검사(`cleaning.verify_recipe`, R1). 다르면 실행하지 않는다.
2. 실행 코어 `silo_sdk.cleaning_executor`를 HTTP 경로와 같은 하위 프로세스로 그대로 부른다
   (해시 사슬·`.cleaned/` 저장·FED_HDFS_URL이면 HDFS 대조까지 코어가 한다).
3. dry_run이면 같은 입력을 읽어 단계별 건수만 센다. 저장·HDFS 쓰기는 없고 1~9건은 가린다.
4. 결과(건수·해시·지문)를 `results/<id>.json`에 원자 저장한다. 같은 요청에는 같은 결과 파일이 남는다.
deadline이 지난 요청은 실행하지 않는다(SuperNode가 이미 timeout으로 회신했다).
"""
from __future__ import annotations

import json
import signal
import subprocess
import sys
import time
from collections.abc import Callable
from pathlib import Path

from . import cleaning_handoff as handoff
from . import synthetic
from .cleaning import apply_recipe, recipe_hash, verify_recipe
from .integration import CleaningError, load_sources

POLL_SECONDS = 2.0
MAX_SECONDS = 86400  # 정제 작업 timeout_seconds 상한과 같다
EXECUTOR = [sys.executable, "-u", "-m", "silo_sdk.cleaning_executor"]
DRY_RUN = [sys.executable, "-u", "-m", "silo_sdk.cleaning_flower_runner", "--dry-run"]


def _job_shard(request: dict) -> tuple[dict, dict]:
    """전달 요청 → 실행 코어 execute()의 job·shard(HTTP 경로와 같은 출력 ID가 나오는 칸)."""
    job = {"job_id": request["job_id"], "generation": request["generation"],
           "dataset_label": request["dataset_label"], "partitions": request["partitions"],
           "parallelism": request["parallelism"], "recipe_name": request["recipe_name"],
           "recipe_version": request["recipe_version"]}
    return job, {"shard_index": request["shard"], "attempt_id": request["attempt"]}


def _failed(request: dict, code: str, message: str = "") -> dict:
    return {"status": "failed", "dry_run": request["dry_run"], "rows_in": 0, "rows_out": 0,
            "step_counters": {}, "recipe_hash": request["recipe_hash"], "error": code,
            "retryable": code in handoff.RETRYABLE, "message": message[:200]}


def _child(command: list[str], payload: dict, timeout: float) -> dict:
    """하위 프로세스에 요청 JSON을 주고 마지막 result/error 줄을 받는다. 시간 초과면 끝내고 TimeoutExpired."""
    done = subprocess.run(command, input=json.dumps(payload).encode("utf-8"), capture_output=True,
                          timeout=timeout, check=False)
    last = None
    for line in done.stdout.decode("utf-8", "replace").splitlines():
        try:
            message = json.loads(line)
        except ValueError:
            continue
        if isinstance(message, dict) and message.get("type") in ("result", "error"):
            last = message
    if last is None:
        return {"type": "error", "message": "정제 프로세스가 결과 없이 끝났습니다", "retryable": True}
    return last


def _error_code(message: dict) -> str:
    if not message.get("retryable"):
        return "cleaning_failed"
    if str(message.get("message", "")).endswith("FileNotFoundError"):
        return "input_missing"  # 실행 코어는 입력 없음도 재시도 가능으로 보내지만 다시 해도 같다
    return "execution_interrupted"


def process(request: dict, data_dir: str, silo_id: str, *, now: Callable[[], float] = time.time) -> dict | None:
    """요청 1건 → 결과 dict. deadline이 지났으면 None(결과를 쓰지 않음)."""
    if request["silo_id"] != silo_id:
        return _failed(request, "invalid_request", "다른 사일로 몫입니다")
    try:
        verify_recipe(request["recipe"], request["recipe_hash"])
    except CleaningError as exc:
        mismatch = recipe_hash(request["recipe"]) != request["recipe_hash"]
        return _failed(request, "recipe_hash_mismatch" if mismatch else "invalid_recipe", str(exc))
    remaining = request["deadline"] - now()
    if remaining <= 0:
        return None
    job, shard = _job_shard(request)
    payload = {"data_dir": data_dir, "silo_id": silo_id, "job": job, "shard": shard,
               "recipe": request["recipe"]}
    try:
        message = _child(DRY_RUN if request["dry_run"] else EXECUTOR, payload, min(remaining, MAX_SECONDS))
    except subprocess.TimeoutExpired:
        return None
    if message["type"] == "error":
        return _failed(request, _error_code(message), str(message.get("message", "")))
    if request["dry_run"]:
        counts = message["counts"]
        return {"status": "completed", "dry_run": True, "recipe_hash": request["recipe_hash"],
                **handoff.hide_small({"rows_in": counts["rows_in"], "rows_out": counts["rows_out"]}),
                "step_counters": handoff.hide_small(counts["step_counters"])}
    manifest = message["manifest"]
    return {"status": "completed", "dry_run": False,
            **{k: manifest[k] for k in ("rows_in", "rows_out", "step_counters", "recipe_hash",
                                        *handoff.OUTPUT_FIELDS)}}


def _log(**fields) -> None:
    print(json.dumps({"event": "flower_clean", **fields}, ensure_ascii=False), flush=True)


def cycle(inbox: Path, data_dir: str, silo_id: str, skipped: set[str], *,
          now: Callable[[], float] = time.time) -> int:
    """결과 없는 요청을 한 바퀴 처리하고 결과를 쓴 수를 돌려준다."""
    written = 0
    try:
        pending = handoff.pending_requests(inbox)
    except OSError as exc:
        _log(error=f"inbox: {type(exc).__name__}")
        return 0
    for identity, path in pending:
        if identity in skipped:
            continue
        try:
            request = handoff.validate_request(json.loads(path.read_bytes()))
            if handoff.request_id(request) != identity:
                raise ValueError("요청 ID가 내용과 다릅니다")
        except (OSError, ValueError) as exc:
            skipped.add(identity)  # 읽을 수 없는 요청은 SuperNode 쪽에서 timeout으로 끝난다
            _log(request_id=identity, error=f"request: {type(exc).__name__}")
            continue
        result = process(request, data_dir, silo_id, now=now)
        if result is None:
            skipped.add(identity)
            _log(request_id=identity, job_id=request["job_id"], status="expired")
            continue
        try:
            handoff.write_result(inbox, identity, result)
        except OSError as exc:
            _log(request_id=identity, error=f"result: {type(exc).__name__}")  # 다음 바퀴에 다시
            continue
        written += 1
        _log(request_id=identity, job_id=request["job_id"], shard=request["shard"],
             status=result["status"], error=result.get("error"))
    return written


def run(inbox: Path, data_dir: str, silo_id: str, poll_interval: float = POLL_SECONDS,
        max_cycles: int = 0, *, sleep: Callable[[float], None] = time.sleep) -> None:
    skipped: set[str] = set()
    count = 0
    while max_cycles == 0 or count < max_cycles:
        cycle(Path(inbox), data_dir, silo_id, skipped)
        count += 1
        if max_cycles == 0 or count < max_cycles:
            sleep(poll_interval)


def run_with_signals(inbox: Path, data_dir: str, silo_id: str, poll_interval: float = POLL_SECONDS,
                     max_cycles: int = 0) -> None:
    """TERM을 SystemExit로 바꿔 subprocess.run이 실행 중인 하위 프로세스를 끝내고 나가게 한다."""
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    run(inbox, data_dir, silo_id, poll_interval, max_cycles)


def dry_run_counts(data_dir: str, job: dict, recipe: dict) -> dict:
    """execute()와 같은 입력을 읽어 단계별 건수만 센다. 아무것도 쓰지 않는다."""
    if recipe.get("mapping"):
        paths = {name: Path(data_dir) / filename for name, filename in synthetic.SOURCE_FILES.items()}
    else:
        label = job["dataset_label"]
        if Path(label).name != label or label in (".", ".."):
            raise ValueError("로컬 데이터셋 이름이 유효하지 않습니다")
        path = next((Path(data_dir) / f"{label}{suffix}" for suffix in (".csv", ".json")
                     if (Path(data_dir) / f"{label}{suffix}").is_file()), None)
        if path is None:
            raise FileNotFoundError("지정한 사일로 로컬 데이터셋이 없습니다")
        paths = {"rows": path}
    tables = load_sources(paths)
    data = tables if recipe.get("mapping") else tables["rows"]
    cleaned, counters = apply_recipe(data, recipe["steps"], mapping=recipe.get("mapping"),
                                     partitions=job.get("partitions", 4),
                                     parallelism=job.get("parallelism", 2))
    return {"rows_in": sum(len(rows) for rows in tables.values()), "rows_out": len(cleaned),
            "step_counters": counters}


def _dry_run_main() -> int:
    """하위 프로세스 진입점: stdin 요청 → stdout 한 줄(result counts 또는 error)."""
    request = json.load(sys.stdin)
    try:
        counts = dry_run_counts(request["data_dir"], request["job"], request["recipe"])
    except CleaningError as exc:
        print(json.dumps({"type": "error", "message": str(exc)[:500], "retryable": False}), flush=True)
        return 1
    except Exception as exc:  # noqa: BLE001
        print(json.dumps({"type": "error", "message": f"시험 실행 실패: {type(exc).__name__}",
                          "retryable": isinstance(exc, OSError)}), flush=True)
        return 1
    print(json.dumps({"type": "result", "counts": counts}), flush=True)
    return 0


if __name__ == "__main__" and sys.argv[1:] == ["--dry-run"]:
    raise SystemExit(_dry_run_main())
