"""Flower ServerApp 정제 분기 — 규칙을 노드마다 query.clean으로 보내고 회신(건수·해시)만 결과 파일에 쓴다.

백엔드(services/flower_cleaning)가 쓴 request.json(kind=clean)을 받는다. 모든 노드에 같은 요청 본문을
보내고(노드가 자기 몫을 고름) 회신을 `cleaning_messages.parse_reply`로 몫 보고용 dict로 바꾼다.
샤드별 성공·실패 판정과 재시도는 백엔드가 기존 몫 보고 검증으로 한다. 여기서는 원시 행을 다루지 않는다.
flwr 없이 import되도록 Message 생성은 server_app이 넘긴 함수로 한다.
"""
from __future__ import annotations

import json
import time
from collections.abc import Callable, Iterable

from flower_app import cleaning_messages as messages

KIND = "clean"
REPLY_MARGIN_SECONDS = 30.0  # deadline 뒤 회신을 기다리는 여유 (ttl은 deadline + 60초)


def shards(request: dict) -> list[dict]:
    return json.loads(request["config"]["shards"])


def silos(request: dict) -> set[str]:
    return {s["silo_id"] for s in shards(request)}


def parse_message(msg) -> tuple[str, dict | None, str | None]:
    """회신 Message → (노드 이름, 몫 보고용 dict, 오류 코드)."""
    node = f"node-{msg.metadata.src_node_id}"
    if msg.has_error():
        return node, None, f"client_error:{msg.error.code}"
    try:
        metrics, result = dict(msg.content["metrics"]), dict(msg.content["result"])
        return node, messages.parse_reply(metrics, result), None
    except (KeyError, TypeError, ValueError):
        return node, None, "invalid_reply"


def summarize(request: dict, replies: Iterable[tuple[str, dict | None, str | None]]) -> dict:
    """회신 묶음 → 결과 파일 본문. 몫마다 회신 1건만 받고, 회신이 없는 사일로는 missing에 적는다."""
    expected = {(s["silo_id"], s["shard"], s["attempt"]) for s in shards(request)}
    accepted: dict[tuple, dict] = {}
    errors: dict[str, str] = {}
    for node, parsed, error in replies:
        if error:
            errors[node] = error
            continue
        if parsed["status"] == messages.NOT_PARTICIPANT:
            continue
        key = (parsed["silo_id"], parsed.get("shard_index"), parsed.get("attempt_id"))
        if parsed["job_id"] != request["job_id"] or key not in expected:
            errors[parsed["silo_id"] or node] = "unexpected_reply"
        elif key in accepted:
            errors[parsed["silo_id"]] = "duplicate_reply"
        else:
            accepted[key] = parsed
    missing = sorted({silo for silo, _, _ in expected - accepted.keys()})
    return {"kind": KIND, "job_id": request["job_id"], "generation": request["generation"],
            "replies": [accepted[k] for k in sorted(accepted)], "errors": errors, "missing": missing}


def run(grid, request: dict, nodes: list[int],
        make_message: Callable[[dict, int, float, str], object],
        now: Callable[[], float] = time.time) -> dict:
    """노드마다 query.clean 1건을 보내고 deadline(+여유)까지 회신을 받아 요약한다."""
    config = request["config"]
    deadline = float(config["deadline"])
    ttl = messages.message_ttl(deadline, now())
    outgoing = [make_message(config, node, ttl, request["job_id"]) for node in nodes]
    timeout = max(1.0, deadline - now() + REPLY_MARGIN_SECONDS)
    replies = list(grid.send_and_receive(outgoing, timeout=timeout)) if outgoing else []
    return summarize(request, (parse_message(msg) for msg in replies))
