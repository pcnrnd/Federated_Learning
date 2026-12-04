"""Flower ClientApp `query.clean` 핸들러 — SuperNode(사일로) 쪽 정제 규칙 받기.

정제는 하지 않는다. 받은 요청에서 자기 몫을 골라 전달 폴더에 원자 저장하고, 사일로 처리기
(`silo_sdk.cleaning_flower_runner`)가 결과 파일을 쓸 때까지 deadline 안에서 기다려 건수·해시만 회신한다.
몫이 없으면 not_participant, deadline을 넘기면 timeout(재시도 가능)으로 회신한다.
"""
from __future__ import annotations

import json
import os
import time
from collections.abc import Callable
from pathlib import Path

from flower_app import cleaning_messages as msgs
from silo_sdk import cleaning_handoff as handoff

POLL_SECONDS = 0.5


def clean_reply(config: dict, silo_id: str, inbox: Path, *, now: Callable[[], float] = time.time,
                sleep: Callable[[float], None] = time.sleep) -> tuple[dict, dict]:
    """요청 본문 → (metrics, result) 회신 값."""
    job_id = str(config.get("job-id", ""))
    try:
        request = msgs.own_request(config, silo_id)
    except ValueError:
        return {}, {"silo-id": silo_id, "job-id": job_id, "status": "failed",
                    "error": "invalid_request", "retryable": False}
    if request is None:
        return msgs.not_participant_reply(silo_id, job_id)
    try:
        identity = handoff.write_request(inbox, request)
    except OSError:
        return msgs.error_reply(request, "inbox_unavailable")
    while True:
        try:
            result = handoff.read_result(inbox, identity)
        except OSError:
            return msgs.error_reply(request, "inbox_unavailable")
        except ValueError:
            return msgs.error_reply(request, "cleaning_failed")  # 다시 읽어도 같은 파일이다
        if result is not None:
            return msgs.result_reply(request, result)
        left = request["deadline"] - now()
        if left <= 0:
            return msgs.error_reply(request, "timeout")
        sleep(min(POLL_SECONDS, left))


def query_clean(msg, context):
    """`@app.query("clean")`로 등록되는 Flower 핸들러(client_app.py에서 등록)."""
    from flwr.app import ConfigRecord, Message, MetricRecord, RecordDict

    metrics, result = clean_reply(dict(msg.content["config"]), os.environ.get("SILO_ID", ""),
                                  handoff.inbox_dir())
    print(json.dumps({"event": "flower_client_clean", "node_id": context.node_id,
                      **{k: result[k] for k in ("job-id", "shard", "status", "error") if k in result}}),
          flush=True)
    return Message(RecordDict({"metrics": MetricRecord(metrics), "result": ConfigRecord(result)}),
                   reply_to=msg)
