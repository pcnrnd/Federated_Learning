"""`query.clean` 메시지 약속 — 중앙 ServerApp(정제 규칙 전달)과 사일로 SuperNode(정제 핸들러) 공용.

flwr 없이 쓰는 평범한 dict 변환만 둔다. 실제 Message는 양쪽이 이렇게 만든다.

- 요청: `Message(RecordDict({"config": ConfigRecord(request_config(...))}), dst_node_id=node,
  message_type=MESSAGE_TYPE, group_id=job_id, ttl=message_ttl(deadline))`. 같은 본문을 모든 노드에
  보내고, 노드는 `shards`에서 자기 silo_id 몫을 고른다(없으면 not_participant).
- 회신: `RecordDict({"metrics": MetricRecord(metrics), "result": ConfigRecord(result)})`.
  metrics는 건수(`rows-in`·`rows-out`·`step:<단계.항목>`), result는 상태·해시·지문·오류 코드다.

원시 행·경로·예외 본문을 담는 칸은 없다. 칸 이름은 아래 상수로 고정한다(중앙 처리 금지 시험의 허용 목록).
"""
from __future__ import annotations

import json
import time

from silo_sdk import cleaning_handoff as handoff

MESSAGE_TYPE = "query.clean"
ACTION = "clean"
TTL_MARGIN_SECONDS = 60.0
NOT_PARTICIPANT = "not_participant"

REQUEST_KEYS = frozenset({"job-id", "generation", "shards", "recipe", "recipe-hash", "recipe-name",
                          "recipe-version", "dataset-label", "partitions", "parallelism",
                          "deadline", "dry-run"})
RESULT_KEYS = frozenset({"silo-id", "job-id", "generation", "shard", "attempt", "status", "dry-run",
                         "recipe-hash", "output-id", "output-hash", "source-hash",
                         "schema-fingerprint", "error", "retryable"})
IDENTITY_KEYS = frozenset({"silo-id", "job-id", "generation", "shard", "attempt", "status",
                           "dry-run", "recipe-hash"})
METRIC_KEYS = ("rows-in", "rows-out")
STEP_PREFIX = "step:"


def message_ttl(deadline: float, now: float | None = None) -> float:
    """ttl = deadline까지 남은 초 + 60초. deadline을 넘겼어도 회신 받을 60초는 둔다."""
    return max(0.0, deadline - (time.time() if now is None else now)) + TTL_MARGIN_SECONDS


def request_config(*, job_id: str, generation: int, shards: list[dict], recipe: dict, recipe_hash: str,
                   recipe_name: str, recipe_version: str, dataset_label: str, partitions: int,
                   parallelism: int, deadline: float, dry_run: bool) -> dict:
    """중앙 → 모든 노드 요청 본문(ConfigRecord 값). shards = [{"shard", "silo_id", "attempt"}]."""
    config = {"job-id": job_id, "generation": generation,
              "shards": json.dumps([{"shard": s["shard"], "silo_id": s["silo_id"],
                                     "attempt": s["attempt"]} for s in shards], sort_keys=True),
              "recipe": handoff.encoded(recipe).decode("utf-8"), "recipe-hash": recipe_hash,
              "recipe-name": recipe_name, "recipe-version": recipe_version,
              "dataset-label": dataset_label, "partitions": partitions, "parallelism": parallelism,
              "deadline": float(deadline), "dry-run": dry_run}
    for silo_id in {s["silo_id"] for s in shards}:
        own_request(config, silo_id)  # 보내기 전에 형식을 검사한다
    return config


def own_request(config: dict, silo_id: str) -> dict | None:
    """요청 본문 → 이 사일로 몫의 전달 요청(handoff 형식). 몫이 없으면 None, 형식이 틀리면 ValueError."""
    if set(config) != REQUEST_KEYS:
        raise ValueError("query.clean 요청 칸이 약속과 다릅니다")
    try:
        shards = json.loads(config["shards"])
        recipe = json.loads(config["recipe"])
    except (TypeError, ValueError) as exc:
        raise ValueError("query.clean 요청 shards·recipe JSON 오류") from exc
    if not isinstance(shards, list) or not all(isinstance(s, dict) for s in shards):
        raise ValueError("query.clean 요청 shards 형식 오류")
    mine = [s for s in shards if s.get("silo_id") == silo_id]
    if not mine:
        return None
    if len(mine) != 1:
        raise ValueError("query.clean 요청에 한 사일로 몫이 여러 개입니다")
    return handoff.validate_request({
        "job_id": config["job-id"], "generation": config["generation"], "shard": mine[0].get("shard"),
        "attempt": mine[0].get("attempt"), "silo_id": silo_id, "recipe": recipe,
        "recipe_hash": config["recipe-hash"], "recipe_name": config["recipe-name"],
        "recipe_version": config["recipe-version"], "dataset_label": config["dataset-label"],
        "partitions": config["partitions"], "parallelism": config["parallelism"],
        "deadline": config["deadline"], "dry_run": config["dry-run"]})


def not_participant_reply(silo_id: str, job_id: str) -> tuple[dict, dict]:
    return {}, {"silo-id": silo_id, "job-id": job_id, "status": NOT_PARTICIPANT}


def error_reply(request: dict, code: str) -> tuple[dict, dict]:
    """전달 폴더까지 못 간 실패(형식 오류·시간 초과·폴더 쓰기 실패)."""
    if code not in handoff.NON_RETRYABLE | handoff.RETRYABLE:
        raise ValueError(f"약속 밖 오류 코드 {code}")
    return {}, {**_identity(request), "status": "failed", "error": code,
                "retryable": code in handoff.RETRYABLE}


def _identity(request: dict) -> dict:
    return {"silo-id": request["silo_id"], "job-id": request["job_id"],
            "generation": request["generation"], "shard": request["shard"],
            "attempt": request["attempt"], "dry-run": request["dry_run"],
            "recipe-hash": request["recipe_hash"]}


def result_reply(request: dict, result: dict) -> tuple[dict, dict]:
    """전달 폴더 결과 파일 → (metrics, result) 회신 값. 사람이 읽는 message는 싣지 않는다."""
    handoff.validate_result(result)
    metrics = {"rows-in": result["rows_in"], "rows-out": result["rows_out"],
               **{STEP_PREFIX + k: v for k, v in sorted(result["step_counters"].items())}}
    body = {**_identity(request), "status": result["status"], "recipe-hash": result["recipe_hash"]}
    if result["status"] == "failed":
        body.update({"error": result["error"], "retryable": result["retryable"]})
    else:
        body.update({name.replace("_", "-"): result[name]
                     for name in handoff.OUTPUT_FIELDS if name in result})
    return metrics, body


def parse_reply(metrics: dict, result: dict) -> dict:
    """회신 값 → 중앙이 몫 보고 검증에 넣는 dict(밑줄 이름). 형식이 틀리면 ValueError."""
    if set(result) - RESULT_KEYS or any(
            k not in METRIC_KEYS and not str(k).startswith(STEP_PREFIX) for k in metrics):
        raise ValueError("query.clean 회신 칸이 약속과 다릅니다")
    status = result.get("status")
    parsed = {"silo_id": result.get("silo-id"), "job_id": result.get("job-id"), "status": status}
    if status == NOT_PARTICIPANT:
        return parsed
    extra = {"error", "retryable"} if status == "failed" else {
        name.replace("_", "-") for name in handoff.OUTPUT_FIELDS}
    if set(result) - IDENTITY_KEYS - extra:
        raise ValueError("query.clean 회신 칸이 상태와 맞지 않습니다")
    parsed.update({"generation": result.get("generation"), "shard_index": result.get("shard"),
                   "attempt_id": result.get("attempt"), "dry_run": result.get("dry-run"),
                   "recipe_hash": result.get("recipe-hash"),
                   "rows_in": metrics.get("rows-in", 0), "rows_out": metrics.get("rows-out", 0),
                   "step_counters": {k[len(STEP_PREFIX):]: v for k, v in metrics.items()
                                     if k.startswith(STEP_PREFIX)}})
    if status == "failed":
        parsed.update({"error": result.get("error"), "retryable": result.get("retryable")})
    else:
        parsed.update({name: result.get(name.replace("_", "-"))
                       for name in handoff.OUTPUT_FIELDS if name.replace("_", "-") in result})
    check = {k: parsed[k] for k in ("status", "dry_run", "rows_in", "rows_out", "step_counters",
                                    "recipe_hash", *handoff.OUTPUT_FIELDS, "error", "retryable")
             if k in parsed}
    handoff.validate_result(check)
    for name, kind in (("silo_id", str), ("job_id", str), ("attempt_id", str)):
        if not isinstance(parsed[name], kind):
            raise ValueError(f"query.clean 회신 {name} 형식 오류")
    for name in ("generation", "shard_index"):
        if not isinstance(parsed[name], int) or isinstance(parsed[name], bool):
            raise ValueError(f"query.clean 회신 {name} 형식 오류")
    return parsed
