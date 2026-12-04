"""Flower 정제 전달 폴더 형식 — SuperNode 정제 핸들러와 사일로 처리기가 주고받는 파일 약속.

SuperNode(`flower_app.cleaning_client`)는 받은 `query.clean` 요청 중 자기 몫을 `requests/<id>.json`에
쓰고, 사일로 처리기(`silo_sdk.cleaning_flower_runner`)는 정제 결과를 `results/<id>.json`에 쓴다.
두 파일 모두 같은 폴더의 `.pending`에 쓴 뒤 이름을 바꿔(원자 저장) 반쯤 쓴 파일을 읽지 않게 한다.
요청 ID는 요청 내용에서 정하므로 같은 요청은 같은 ID·같은 결과 파일을 쓴다.
결과 파일에는 건수·해시·지문만 있고 원시 행은 담지 않는다(행은 사일로의 `.cleaned/`에만 있다).
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path

INBOX_ENV = "FED_CLEANING_INBOX"
DEFAULT_INBOX = "/srv/flower-inbox"  # 사일로·SuperNode가 함께 붙이는 inbox 볼륨 경로
REQUESTS, RESULTS = "requests", "results"
SHA256 = re.compile(r"[0-9a-f]{64}")
ATTEMPT = re.compile(r"[0-9a-f]{32}")
DRY_RUN_HIDDEN = -1  # 시험 실행(dry_run)에서 1~9건은 이 값으로 가린다
DRY_RUN_MIN_COUNT = 10

# 회신 오류 코드. 재시도해도 같은 결과인 것과 다시 하면 될 수 있는 것을 나눈다.
NON_RETRYABLE = frozenset({"invalid_request", "recipe_hash_mismatch", "invalid_recipe",
                           "input_missing", "cleaning_failed"})
RETRYABLE = frozenset({"timeout", "inbox_unavailable", "execution_interrupted"})
STATUSES = frozenset({"completed", "failed"})

_REQUEST_TYPES = {"job_id": str, "generation": int, "shard": int, "attempt": str, "silo_id": str,
                  "recipe": dict, "recipe_hash": str, "recipe_name": str, "recipe_version": str,
                  "dataset_label": str, "partitions": int, "parallelism": int,
                  "deadline": (int, float), "dry_run": bool}
OUTPUT_FIELDS = ("output_id", "output_hash", "source_hash", "schema_fingerprint")


def encoded(value) -> bytes:
    """정규 JSON(cleaning_output.encoded와 같음)."""
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":")).encode("utf-8")


def inbox_dir() -> Path:
    return Path(os.environ.get(INBOX_ENV) or DEFAULT_INBOX)


def _typed(value, kind) -> bool:
    if kind is int or kind == (int, float):
        return not isinstance(value, bool) and isinstance(value, kind)
    return isinstance(value, kind)


def validate_request(request: dict) -> dict:
    """전달 요청 형식 검사. 틀리면 ValueError. 정한 칸 말고는 받지 않는다."""
    if not isinstance(request, dict) or set(request) != set(_REQUEST_TYPES):
        raise ValueError("정제 전달 요청 칸이 약속과 다릅니다")
    for name, kind in _REQUEST_TYPES.items():
        if not _typed(request[name], kind):
            raise ValueError(f"정제 전달 요청 {name} 형식 오류")
    if not request["job_id"] or not request["silo_id"]:
        raise ValueError("정제 전달 요청 job_id·silo_id가 비었습니다")
    if not SHA256.fullmatch(request["recipe_hash"]) or not ATTEMPT.fullmatch(request["attempt"]):
        raise ValueError("정제 전달 요청 recipe_hash·attempt 형식 오류")
    if request["shard"] < 0 or request["generation"] < 0 or not math.isfinite(request["deadline"]):
        raise ValueError("정제 전달 요청 shard·generation·deadline 값 오류")
    if not isinstance(request["recipe"].get("steps"), list):
        raise ValueError("정제 전달 요청 규칙에 steps가 없습니다")
    return request


def request_id(request: dict) -> str:
    """같은 몫·attempt·규칙·dry_run이면 같은 ID. deadline은 넣지 않는다(재전송도 같은 요청)."""
    key = [request["job_id"], request["generation"], request["shard"], request["silo_id"],
           request["attempt"], request["recipe_hash"], request["dry_run"]]
    return hashlib.sha256(encoded(key)).hexdigest()


def atomic_write(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".pending")
    temporary.write_bytes(encoded(payload))
    os.replace(temporary, path)


def request_path(inbox: Path, identity: str) -> Path:
    return Path(inbox) / REQUESTS / f"{identity}.json"


def result_path(inbox: Path, identity: str) -> Path:
    return Path(inbox) / RESULTS / f"{identity}.json"


def write_request(inbox: Path, request: dict) -> str:
    """요청을 원자 저장하고 요청 ID를 돌려준다. 같은 요청이 이미 있으면 다시 쓰지 않는다."""
    identity = request_id(validate_request(request))
    path = request_path(inbox, identity)
    if not path.is_file():
        atomic_write(path, request)
    return identity


def pending_requests(inbox: Path) -> list[tuple[str, Path]]:
    """결과가 아직 없는 요청(이름 순). `.pending`은 보지 않는다."""
    folder = Path(inbox) / REQUESTS
    if not folder.is_dir():
        return []
    return [(path.stem, path) for path in sorted(folder.glob("*.json"))
            if SHA256.fullmatch(path.stem) and not result_path(inbox, path.stem).is_file()]


def validate_result(result: dict) -> dict:
    """결과 파일 형식 검사. 원시 행 칸이 섞이지 않게 칸 이름을 고정한다."""
    if not isinstance(result, dict) or result.get("status") not in STATUSES:
        raise ValueError("정제 결과 status 오류")
    if not isinstance(result.get("dry_run"), bool):
        raise ValueError("정제 결과 dry_run 형식 오류")
    base = {"status", "dry_run", "rows_in", "rows_out", "step_counters", "recipe_hash"}
    optional = {"request_id"}
    if result["status"] == "failed":
        required, optional = base | {"error", "retryable"}, optional | {"message"}
        if result.get("error") not in NON_RETRYABLE | RETRYABLE:
            raise ValueError("정제 결과 오류 코드가 약속 밖입니다")
        if result.get("retryable") is not (result["error"] in RETRYABLE):
            raise ValueError("정제 결과 retryable이 오류 코드와 다릅니다")
        if not isinstance(result.get("message", ""), str):
            raise ValueError("정제 결과 message 형식 오류")
    else:
        required = base | (set() if result["dry_run"] else set(OUTPUT_FIELDS))
    if not required <= set(result) <= required | optional:
        raise ValueError("정제 결과 칸이 약속과 다릅니다")
    counters = result["step_counters"]
    if not isinstance(counters, dict) or not all(
            isinstance(k, str) and _typed(v, int) for k, v in counters.items()):
        raise ValueError("정제 결과 step_counters 형식 오류")
    if not (_typed(result["rows_in"], int) and _typed(result["rows_out"], int)):
        raise ValueError("정제 결과 건수 형식 오류")
    for name in ("recipe_hash", *(n for n in OUTPUT_FIELDS if n in result)):
        if not (isinstance(result[name], str) and SHA256.fullmatch(result[name])):
            raise ValueError(f"정제 결과 {name} 형식 오류")
    return result


def write_result(inbox: Path, identity: str, result: dict) -> None:
    atomic_write(result_path(inbox, identity), validate_result({**result, "request_id": identity}))


def read_result(inbox: Path, identity: str) -> dict | None:
    """결과가 아직 없으면 None. 있는데 형식이 틀리면 ValueError."""
    try:
        payload = json.loads(result_path(inbox, identity).read_bytes())
    except FileNotFoundError:
        return None
    if not isinstance(payload, dict) or payload.get("request_id") != identity:
        raise ValueError("정제 결과 request_id가 요청과 다릅니다")
    return validate_result(payload)


def hide_small(counters: dict[str, int]) -> dict[str, int]:
    """시험 실행 회신용: 1~9건은 DRY_RUN_HIDDEN으로 가린다(0은 그대로)."""
    return {k: (DRY_RUN_HIDDEN if 0 < v < DRY_RUN_MIN_COUNT else v) for k, v in counters.items()}
