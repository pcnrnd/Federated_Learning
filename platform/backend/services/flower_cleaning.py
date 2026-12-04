"""정제 규칙 Flower 전달(기본 경로) — 중앙은 규칙·지문을 보내고 회신의 건수·해시만 받는다 (계획 F2, D47·D49).

- FED_CLEANING_TRANSPORT: flower(기본) | rest(되돌림용, 사일로가 HTTP로 가져감). rest면 여기서는 아무것도 하지 않는다.
- 작업 1개의 실행 1회 = `flwr run` 1회(request.json kind=clean). 준비된 샤드를 시작해 attempt를 발급하고 제출한다.
  SuperLink 실행은 학습과 합쳐 동시에 1개다(flower_engine._busy).
- ServerApp(flower_app.cleaning_server)이 노드마다 query.clean을 보내고 회신을 result.json에 쓴다.
- 회신은 cleaning_execution.apply_flower_reply로 기존 몫 보고 검증·실패 모델(재시도 가능 오류만 max_attempts)에 넣는다.
  회신이 없는 몫은 timeout(재시도 가능)이다.
- 시험 실행(R4): 규칙 하나를 그룹 사일로에 dry_run으로 보내 단계별 건수만 받는다. 작업·몫 상태는 바꾸지 않고
  사일로는 저장·HDFS 쓰기를 하지 않는다(F4). 1~9건은 사일로와 중앙 둘 다 -1로 가린다.
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import time
import uuid
from datetime import datetime
from pathlib import Path

from fastapi import HTTPException

from flower_app import cleaning_messages as messages
from models.cleaning_schemas import CleaningJob
from services import cleaning_execution, cleaning_recipe_service, flower_engine, silo_group_service
from services import cleaning_job_service as jobs
from silo_sdk import cleaning_handoff as handoff

logger = logging.getLogger(__name__)

ENV_TRANSPORT = "FED_CLEANING_TRANSPORT"
TRANSPORTS = ("flower", "rest")
RUN_MARGIN_SECONDS = 120.0  # deadline 뒤 실행 종료를 기다리는 여유 (회신 ttl 60초 + ServerApp 기록)


def transport() -> str:
    value = (os.getenv(ENV_TRANSPORT) or "flower").strip().lower()
    if value not in TRANSPORTS:
        raise ValueError(f"{ENV_TRANSPORT}={value!r}는 {TRANSPORTS} 중 하나여야 합니다")
    return value


def run_dir(job: CleaningJob) -> Path:
    identity = hashlib.sha256(job.job_id.encode("utf-8")).hexdigest()[:16]
    return flower_engine._exchange_dir() / f"clean-{identity}-{job.generation}"


def _epoch(value: str) -> float:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()


def _running(job: CleaningJob) -> list:
    return [s for s in job.shards if s.status == "running" and s.attempt_id]


def build_request(job: CleaningJob, recipe: dict, recipe_hash: str, *, dry_run: bool = False) -> dict:
    """request.json 본문 — 시작한(running) 몫만 싣는다. 요청 본문 형식은 F1 request_config가 검사한다."""
    started = _running(job)
    deadline = max(_epoch(s.deadline_at) for s in started)
    config = messages.request_config(
        job_id=job.job_id, generation=job.generation,
        shards=[{"shard": s.shard_index, "silo_id": s.silo_id, "attempt": s.attempt_id} for s in started],
        recipe=recipe, recipe_hash=recipe_hash, recipe_name=job.recipe_name,
        recipe_version=job.recipe_version, dataset_label=job.dataset_label,
        partitions=job.partitions, parallelism=job.parallelism, deadline=deadline, dry_run=dry_run)
    return {"kind": "clean", "job_id": job.job_id, "generation": job.generation, "config": config}


def _recipe(job: CleaningJob) -> tuple[dict, str]:
    """작업이 고정한 지문과 지금 규칙 본문의 지문이 같을 때만 보낸다."""
    recipe = cleaning_recipe_service.get_recipe(job.recipe_name, job.recipe_version)
    actual = cleaning_recipe_service.recipe_hash(recipe)
    if job.recipe_hash and job.recipe_hash != actual:
        raise HTTPException(status_code=409, detail="작업이 고정한 규칙 지문과 지금 규칙이 다릅니다")
    return recipe.model_dump(mode="json"), job.recipe_hash or actual


def _fail_running(job: CleaningJob, error: str, retryable: bool) -> None:
    for shard in _running(job):
        _apply(job, {"job_id": job.job_id, "silo_id": shard.silo_id, "status": "failed",
                     "generation": job.generation, "shard_index": shard.shard_index,
                     "attempt_id": shard.attempt_id, "dry_run": False, "recipe_hash": job.recipe_hash,
                     "rows_in": 0, "rows_out": 0, "step_counters": {},
                     "error": error, "retryable": retryable})


def _apply(job: CleaningJob, reply: dict) -> None:
    try:
        cleaning_execution.apply_flower_reply(reply)
    except HTTPException as exc:  # 이미 시간 초과 처리됐거나 다른 attempt — 지난 회신은 버린다
        logger.warning("정제 %s 몫 %s 회신 반영 안 함: %s", job.job_id, reply.get("shard_index"), exc.detail)


def _set_run(job_id: str, run_id: int | None) -> None:
    with jobs._lock:
        job = jobs.get_job(job_id)
        stamp = cleaning_execution.now().isoformat() if run_id is not None else None
        jobs._save(job.model_copy(update={"flower_run_id": run_id, "flower_submitted_at": stamp}))


def _start(job: CleaningJob) -> CleaningJob | None:
    """준비된 몫을 시작한다(attempt 발급). 시작한 몫이 없으면 None."""
    if not cleaning_execution.ready(job):
        return None
    for shard in job.shards:
        if shard.status in ("pending", "retry_wait") and cleaning_execution.due(shard.next_attempt_at):
            try:
                job = cleaning_execution.start(job.job_id, shard.shard_index, shard.silo_id, None)
            except HTTPException as exc:
                logger.warning("정제 %s 몫 %s 시작 안 함: %s", job.job_id, shard.shard_index, exc.detail)
    return job if _running(job) else None


def submit(job: CleaningJob) -> int | None:
    started = _start(job)
    if started is None:
        return None
    try:
        recipe, recipe_hash = _recipe(started)
        payload = build_request(started, recipe, recipe_hash)
    except (HTTPException, ValueError) as exc:
        detail = getattr(exc, "detail", None) or str(exc)
        logger.warning("정제 %s 규칙 전달 거부: %s", started.job_id, detail)
        _fail_running(started, "invalid_recipe", False)
        return None
    try:
        run_id = flower_engine.submit_dir(run_dir(started), payload)
    except (flower_engine.FlowerCliError, OSError) as exc:
        logger.warning("정제 %s Flower 제출 실패: %s", started.job_id, exc)
        _fail_running(started, "inbox_unavailable", True)
        return None
    _set_run(started.job_id, run_id)
    logger.info("정제 %s Flower 제출: run %s, 몫 %d", started.job_id, run_id, len(_running(started)))
    return run_id


def _read_result(job: CleaningJob) -> dict | None:
    try:
        payload = json.loads((run_dir(job) / "result.json").read_bytes())
    except (OSError, ValueError):
        return None
    ok = isinstance(payload, dict) and (payload.get("job_id"), payload.get("generation")) == (
        job.job_id, job.generation)
    return payload if ok else None


def finish(job: CleaningJob, details: str = "") -> None:
    """실행이 끝났다 — 회신을 몫 보고로 넣고, 회신 없는 몫은 timeout(재시도 가능)."""
    result = _read_result(job) or {"replies": []}
    replied = set()
    for reply in result.get("replies", []):
        replied.add((reply["shard_index"], reply["attempt_id"]))
        _apply(job, reply)
    current = jobs.get_job(job.job_id)
    unanswered = current.model_copy(update={"shards": [
        s for s in current.shards if (s.shard_index, s.attempt_id) not in replied]})
    if _running(unanswered):
        logger.warning("정제 %s 회신 없는 몫 %d개 (%s)", job.job_id, len(_running(unanswered)), details)
        _fail_running(unanswered, "timeout", True)
    _set_run(job.job_id, None)


def _poll(job: CleaningJob) -> bool:
    status, details = flower_engine.run_status(job.flower_run_id)
    if status.startswith("finished"):
        finish(job, f"{status} {details}".strip())
        return True
    deadline = max((_epoch(s.deadline_at) for s in _running(job) if s.deadline_at), default=0.0)
    if cleaning_execution.now().timestamp() > deadline + RUN_MARGIN_SECONDS:
        try:
            flower_engine.stop_run(job.flower_run_id)
        except flower_engine.FlowerCliError as exc:
            logger.warning("정제 %s Flower 중지 요청 실패: %s", job.job_id, exc)
        finish(job, f"제한 시간 초과 (상태 {status})")
        return True
    return False


def tick() -> list[str]:
    """진행 중 정제 실행 점검 → SuperLink가 비어 있으면 다음 작업 1개 제출. 처리한 작업 ID 반환."""
    if transport() != "flower":
        return []
    active = [j for j in jobs.list_jobs() if j.status in ("pending", "running")]
    if not active:
        return []
    if not flower_engine.superlink_address():
        logger.warning("정제 작업 %d개가 Flower 전달을 기다리나 %s가 없습니다", len(active), flower_engine.ENV_SUPERLINK)
        return []
    touched = [j.job_id for j in active if j.flower_run_id is not None and _poll(j)]
    if any(j.flower_run_id is not None and j.job_id not in touched for j in active):
        return touched  # 실행 중인 정제가 있으면 새로 제출하지 않음
    for job in sorted((j for j in active if j.flower_run_id is None), key=lambda j: j.created_at):
        if not cleaning_execution.ready(job) or not any(
                s.status in ("pending", "retry_wait") and cleaning_execution.due(s.next_attempt_at)
                for s in job.shards):
            continue
        if flower_engine._busy():
            break
        if submit(job) is not None:
            touched.append(job.job_id)
        break  # 한 tick에 1개
    return touched


# ---------- 시험 실행 (계획 R4): 사일로가 저장·HDFS 없이 단계별 건수만, 10 미만은 가림 ----------

DRY_RUN_PREFIX = "dryrun-"
DRY_RUN_SECONDS = 300.0  # 사일로가 건수를 셀 시간 (회신 ttl은 여기에 60초를 더한다)


def _dry_dir(dry_run_id: str) -> Path:
    if not (dry_run_id.startswith(DRY_RUN_PREFIX) and dry_run_id[len(DRY_RUN_PREFIX):].isalnum()):
        raise HTTPException(status_code=404, detail="시험 실행이 없습니다")
    return flower_engine._exchange_dir() / f"clean-{dry_run_id}"


def submit_dry_run(name: str, version: str, group_id: str, dataset_label: str) -> str:
    """규칙 하나를 그룹 사일로에 시험 실행으로 보낸다. 작업·몫 상태는 바꾸지 않는다."""
    flower_engine.require_configured()
    recipe = cleaning_recipe_service.get_recipe(name, version)
    recipe_hash = cleaning_recipe_service.pinned_hash(name, version)
    members = silo_group_service.get_group(group_id).member_node_ids
    if not members:
        raise HTTPException(status_code=400, detail=f"그룹 '{group_id}'에 사일로가 없습니다")
    dry_run_id = DRY_RUN_PREFIX + uuid.uuid4().hex[:16]
    config = messages.request_config(
        job_id=dry_run_id, generation=0,
        shards=[{"shard": i, "silo_id": s, "attempt": uuid.uuid4().hex} for i, s in enumerate(members)],
        recipe=recipe.model_dump(mode="json"), recipe_hash=recipe_hash, recipe_name=name,
        recipe_version=version, dataset_label=dataset_label, partitions=1, parallelism=1,
        deadline=time.time() + DRY_RUN_SECONDS, dry_run=True)
    try:
        if flower_engine._busy():
            raise HTTPException(status_code=409, detail="다른 실행이 끝난 뒤 다시 시험해 주세요")
        folder = _dry_dir(dry_run_id)
        run_id = flower_engine.submit_dir(folder, {"kind": "clean", "job_id": dry_run_id,
                                                   "generation": 0, "config": config})
    except flower_engine.FlowerCliError as exc:
        raise HTTPException(status_code=503, detail="시험 실행을 보내지 못했습니다") from exc
    (folder / "run.json").write_text(json.dumps({"run_id": run_id, "silos": members,
                                              "recipe": [name, version]}), encoding="utf-8")
    return dry_run_id


def _counts(reply: dict) -> dict:
    """사일로가 가린 값을 믿지 않고 중앙에서 한 번 더 가린다 (1~9건 → -1)."""
    hidden = handoff.hide_small({"rows_in": reply.get("rows_in", 0), "rows_out": reply.get("rows_out", 0)})
    return {**hidden, "step_counters": handoff.hide_small(reply.get("step_counters", {}))}


def dry_run_result(name: str, version: str, dry_run_id: str) -> dict:
    """상태 running|completed|failed와 사일로별 건수. 행 단위 값은 없다."""
    folder = _dry_dir(dry_run_id)
    try:
        run = json.loads((folder / "run.json").read_bytes())
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=404, detail="시험 실행이 없습니다") from exc
    if run.get("recipe") != [name, version]:
        raise HTTPException(status_code=404, detail="시험 실행이 없습니다")
    try:
        status, _ = flower_engine.run_status(int(run["run_id"]))
    except flower_engine.FlowerCliError:
        status = "unknown"
    if not status.startswith("finished"):
        return {"dry_run_id": dry_run_id, "status": "running", "silos": []}
    try:
        result = json.loads((folder / "result.json").read_bytes())
    except (OSError, ValueError):
        result = {"replies": []}
    replies = {r["silo_id"]: r for r in result.get("replies", []) if r.get("dry_run") is True}
    silos = []
    for silo_id in run["silos"]:
        reply = replies.get(silo_id)
        if reply is None:
            silos.append({"silo_id": silo_id, "status": "no_reply", "rows_in": None, "rows_out": None,
                          "step_counters": {}, "error": None})
        elif reply["status"] == "failed":
            silos.append({"silo_id": silo_id, "status": "failed", "rows_in": None, "rows_out": None,
                          "step_counters": {}, "error": reply.get("error")})
        else:
            silos.append({"silo_id": silo_id, "status": "completed", "error": None, **_counts(reply)})
    ok = all(s["status"] == "completed" for s in silos)
    return {"dry_run_id": dry_run_id, "status": "completed" if ok else "failed", "silos": silos}
