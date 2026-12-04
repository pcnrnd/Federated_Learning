"""배깅 연합 XGBoost: 같은 전역 모델에서 출발한 사일로 모델의 새 나무를 이어 붙인다.

라운드 한 번:
  1. 서버가 전역 모델 G(JSON)를 사일로에 보낸다. 첫 라운드는 나무 0개 모델(`start_model`).
  2. 사일로는 `xgb.train(..., xgb_model=G)`로 나무를 더해 모델 전체를 돌려준다.
  3. 서버는 각 사일로 모델에서 G 뒤에 붙은 나무만 떼어 silo_id 순서로 G에 붙인다
     (`append_silo_trees`). 나무 id·tree_info·iteration_indptr·num_trees를 다시 맞춘다.

margin은 base_score + 나무 잎 값의 합이므로, 붙인 모델의 margin은
G margin + Σ(사일로 margin - G margin)과 같아야 한다(`margin_gap`으로 검산).
그러려면 모든 사일로가 같은 base_score를 써야 한다. xgboost 3.2.0은 나무 0개 모델에서
학습을 이어 가면 base_score를 사일로 데이터로 다시 추정하므로, 시작 모델에는
base_score를 명시해 고정한다.

JSON 병합은 표준 라이브러리만 쓴다. xgboost는 시작 모델 생성과 검산 때만 불러온다.
"""
from __future__ import annotations

import copy
import json
from collections.abc import Iterable, Mapping, Sequence
from typing import Any

# multi:softprob의 base_score는 margin 공간(0 = 클래스 균등), binary:logistic은 확률 공간(0.5 = margin 0).
NEUTRAL_BASE_SCORE = {"multi:softprob": 0.0, "multi:softmax": 0.0, "binary:logistic": 0.5}
_SAME_PARAMS = ("base_score", "num_class", "num_feature", "num_target")


def _model(raw: bytes | str | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(raw, Mapping):
        return copy.deepcopy(dict(raw))
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8")
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise ValueError("XGBoost 모델 JSON을 읽을 수 없습니다") from exc
    if not isinstance(doc, dict) or "learner" not in doc:
        raise ValueError("XGBoost 모델 JSON이 아닙니다")
    return doc


def _booster(doc: Mapping[str, Any]) -> dict[str, Any]:
    try:
        model = doc["learner"]["gradient_booster"]["model"]
        trees, info, indptr = model["trees"], model["tree_info"], model["iteration_indptr"]
    except (KeyError, TypeError) as exc:
        raise ValueError("gbtree 모델이 아닙니다") from exc
    if len(trees) != len(info) or not indptr or indptr[0] != 0 or indptr[-1] != len(trees):
        raise ValueError("나무 수와 tree_info·iteration_indptr가 맞지 않습니다")
    if any(b < a for a, b in zip(indptr, indptr[1:])):
        raise ValueError("iteration_indptr가 줄어듭니다")
    return model


def _signature(doc: Mapping[str, Any]) -> tuple[Any, ...]:
    learner = doc["learner"]
    params = learner["learner_model_param"]
    return (learner["objective"]["name"], *(params.get(k) for k in _SAME_PARAMS))


def start_model(params: Mapping[str, Any], num_feature: int) -> bytes:
    """나무 0개 전역 모델. base_score를 고정해 사일로가 각자 다시 추정하지 않게 한다."""
    import numpy as np
    import xgboost as xgb

    if num_feature < 1:
        raise ValueError("num_feature는 1 이상이어야 합니다")
    fixed = dict(params)
    if "base_score" not in fixed:
        objective = fixed.get("objective")
        if objective not in NEUTRAL_BASE_SCORE:
            raise ValueError(f"base_score 기본값이 없는 objective입니다: {objective}")
        fixed["base_score"] = NEUTRAL_BASE_SCORE[objective]
    label = np.zeros(1)
    booster = xgb.train(fixed, xgb.DMatrix(np.zeros((1, num_feature)), label=label), num_boost_round=0)
    return bytes(booster.save_raw("json"))


def append_silo_trees(
    base: bytes | str | Mapping[str, Any],
    silo_models: Iterable[tuple[str, bytes | str | Mapping[str, Any]]],
) -> bytes:
    """사일로 모델마다 base 뒤에 붙은 나무만 떼어 silo_id 순서로 base에 붙인다.

    사일로 모델은 base에서 출발해야 한다: objective·base_score·클래스·특성 수가 같고,
    앞쪽 나무가 base 나무와 같아야 한다. 아니면 ValueError.
    """
    merged = _model(base)
    model = _booster(merged)
    signature = _signature(merged)
    n_base, n_iter = len(model["trees"]), len(model["iteration_indptr"]) - 1
    seen: set[str] = set()
    for silo_id, raw in sorted(silo_models, key=lambda item: item[0]):
        if silo_id in seen:
            raise ValueError(f"사일로 모델이 두 번 왔습니다: {silo_id}")
        seen.add(silo_id)
        doc = _model(raw)
        silo = _booster(doc)
        if _signature(doc) != signature:
            raise ValueError(f"{silo_id}: objective·base_score·클래스·특성 수가 전역 모델과 다릅니다")
        indptr = silo["iteration_indptr"]
        if indptr[: n_iter + 1] != model["iteration_indptr"][: n_iter + 1] or silo["trees"][:n_base] != model["trees"][:n_base]:
            raise ValueError(f"{silo_id}: 전역 모델에서 출발한 모델이 아닙니다")
        offset = len(model["trees"]) - n_base
        for tree in silo["trees"][n_base:]:
            tree = copy.deepcopy(tree)
            tree["id"] = len(model["trees"])
            model["trees"].append(tree)
        model["tree_info"].extend(silo["tree_info"][n_base:])
        model["iteration_indptr"].extend(p + offset for p in indptr[n_iter + 1 :])
    model["gbtree_model_param"]["num_trees"] = str(len(model["trees"]))
    return json.dumps(merged, separators=(",", ":")).encode("utf-8")


def tree_count(raw: bytes | str | Mapping[str, Any]) -> int:
    return len(_booster(_model(raw))["trees"])


def _iterations(raw: bytes | str | Mapping[str, Any]) -> int:
    return len(_booster(_model(raw))["iteration_indptr"]) - 1


def margin_gap(
    base: bytes | str | Mapping[str, Any],
    silo_models: Sequence[tuple[str, bytes | str | Mapping[str, Any]]],
    merged: bytes | str | Mapping[str, Any],
    features: Any,
) -> float:
    """4클래스 margin 검산: 붙인 모델을 반복 구간별로 잘라 원래 모델과 대조한 최대 차.

    붙인 모델의 [0, n) 구간 margin = base margin, 사일로 i의 구간 margin = 그 사일로 모델의
    새 반복 구간 margin(둘 다 같은 base_score 포함). 구간이 모두 같으면
    margin(merged) = margin(base) + Σ(margin(silo) - margin(base))다.
    전체 margin끼리 바로 빼면 float32 합산 순서 차이로 |margin|의 약 1e-7배 오차가 생겨
    (|margin| 95에서 1.2e-5) 1e-6 기준을 구조 오류와 구분할 수 없으므로 구간으로 잰다.
    """
    import numpy as np
    import xgboost as xgb

    dmatrix = xgb.DMatrix(features)

    def margins(raw: bytes | str | Mapping[str, Any], start: int, end: int) -> Any:
        booster = xgb.Booster()
        booster.load_model(bytearray(json.dumps(_model(raw)).encode("utf-8")))
        return booster.predict(dmatrix, output_margin=True, iteration_range=(start, end)).astype(np.float64)

    n_base = _iterations(base)
    pairs = [((0, n_base), base, (0, n_base))] if n_base else []
    position = n_base
    for _, raw in sorted(silo_models, key=lambda item: item[0]):
        added = _iterations(raw) - n_base
        if added > 0:  # iteration_range (a, a)는 전체 모델을 뜻하므로 빈 구간은 건너뛴다
            pairs.append(((position, position + added), raw, (n_base, n_base + added)))
            position += added
    if position != _iterations(merged):
        raise ValueError("붙인 모델의 반복 수가 base와 사일로 새 반복의 합과 다릅니다")
    gaps = [np.max(np.abs(margins(merged, *span) - margins(raw, *own))) for span, raw, own in pairs]
    return float(max(gaps, default=0.0))
