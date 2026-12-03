"""사일로 측 정제 helper — 로컬 데이터에 레시피 단계를 적용하고 통계만 산출.

원시 데이터는 절대 외부 push 되지 않는다. 본 모듈은 사일로 프로세스 내에서만 동작.
표준 라이브러리만 사용 (사일로 환경 의존성 최소화).

단일 표(행 목록)와 다원천(`{원천 이름: 행 목록}`) 둘 다 받는다. 다원천 단계(매핑·결합·검사)는
`integration` 모듈에 있고, 단일 표 단계는 "현재 표"에 적용된다 — 현재 표는 결과 표를 만드는
단계(`into`)나 `validate_schema`의 `source` 가 정한다.
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import dataclass
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Iterable, Callable

from . import integration
from .integration import CleaningError

Row = dict[str, Any]


@dataclass(frozen=True)
class StepCounter:
    step_type: str
    affected: int


def _drop_nulls(rows: list[Row], columns: list[str]) -> tuple[list[Row], int]:
    kept = [r for r in rows if all(r.get(c) is not None and r.get(c) != "" for c in columns)]
    return kept, len(rows) - len(kept)


def _clip_outliers(
    rows: list[Row], column: str, lower: float, upper: float
) -> tuple[list[Row], int]:
    affected = 0
    out: list[Row] = []
    for r in rows:
        v = r.get(column)
        if v is None:
            out.append(r)
            continue
        try:
            f = float(v)
        except (TypeError, ValueError):
            out.append(r)
            continue
        if f < lower:
            r = {**r, column: lower}
            affected += 1
        elif f > upper:
            r = {**r, column: upper}
            affected += 1
        out.append(r)
    return out, affected


def _dedupe(rows: list[Row], keys: list[str]) -> tuple[list[Row], int]:
    seen: set[tuple] = set()
    kept: list[Row] = []
    for r in rows:
        key = tuple(r.get(k) for k in keys)
        if key in seen:
            continue
        seen.add(key)
        kept.append(r)
    return kept, len(rows) - len(kept)


_CAST_MAP = {
    "int": int,
    "float": float,
    "str": str,
    "bool": lambda v: bool(v) if not isinstance(v, str) else v.lower() in {"1", "true", "yes"},
}


def _cast(rows: list[Row], column: str, to: str) -> tuple[list[Row], int]:
    if to not in _CAST_MAP:
        raise ValueError(f"지원하지 않는 캐스트 타입: {to}")
    fn = _CAST_MAP[to]
    affected = 0
    out: list[Row] = []
    for r in rows:
        v = r.get(column)
        if v is None:
            out.append(r)
            continue
        try:
            new_v = fn(v)
        except (TypeError, ValueError):
            out.append(r)
            continue
        if new_v != v:
            affected += 1
        out.append({**r, column: new_v})
    return out, affected


def _numeric(value: Any) -> float | None:
    """정규화 대상 숫자 — None·bool·비숫자·NaN/Inf는 None (정규화하지 않고 그대로 둔다)."""
    if value is None or isinstance(value, bool):
        return None
    try:
        f = float(value)
    except (TypeError, ValueError):
        return None
    return f if math.isfinite(f) else None


def _normalize(rows: list[Row], column: str, method: str = "zscore") -> tuple[list[Row], int]:
    """숫자 값만으로 통계를 내 정규화한다. 결측·비숫자 행은 값을 그대로 둔다.

    (이전에는 비숫자를 0으로 넣어 통계를 왜곡하고, 변환 단계에서 None·비숫자에 예외가 났다.)
    """
    numbers = [_numeric(r.get(column)) for r in rows]
    values = [v for v in numbers if v is not None]
    if not values:
        return rows, 0
    if method == "minmax":
        lo, hi = min(values), max(values)
        offset, scale = lo, (hi - lo) or 1.0
    else:  # zscore
        mean = sum(values) / len(values)
        var = sum((x - mean) ** 2 for x in values) / len(values) or 1.0
        offset, scale = mean, var ** 0.5
    out = [
        r if v is None else {**r, column: (v - offset) / scale}
        for r, v in zip(rows, numbers)
    ]
    return out, len(values)


def _trim_whitespace(rows: list[Row], columns: list[str]) -> tuple[list[Row], int]:
    affected = 0
    out: list[Row] = []
    for r in rows:
        new_r = dict(r)
        changed = False
        for c in columns:
            v = new_r.get(c)
            if isinstance(v, str):
                t = v.strip()
                if t != v:
                    new_r[c] = t
                    changed = True
        if changed:
            affected += 1
        out.append(new_r)
    return out, affected


def _lowercase(rows: list[Row], columns: list[str]) -> tuple[list[Row], int]:
    affected = 0
    out: list[Row] = []
    for r in rows:
        new_r = dict(r)
        changed = False
        for c in columns:
            v = new_r.get(c)
            if isinstance(v, str):
                low = v.lower()
                if low != v:
                    new_r[c] = low
                    changed = True
        if changed:
            affected += 1
        out.append(new_r)
    return out, affected


def _regex_filter(rows: list[Row], column: str, pattern: str) -> tuple[list[Row], int]:
    regex = re.compile(pattern)
    kept = [r for r in rows if isinstance(r.get(column), str) and regex.search(r[column])]
    return kept, len(rows) - len(kept)


_SINGLE_TABLE_STEPS = {
    "drop_nulls": lambda rows, p: _drop_nulls(rows, p["columns"]),
    "clip_outliers": lambda rows, p: _clip_outliers(
        rows, p["column"], float(p["lower"]), float(p["upper"])
    ),
    "dedupe": lambda rows, p: _dedupe(rows, p["keys"]),
    "cast": lambda rows, p: _cast(rows, p["column"], p["to"]),
    "normalize": lambda rows, p: _normalize(rows, p["column"], p.get("method", "zscore")),
    "trim_whitespace": lambda rows, p: _trim_whitespace(rows, p["columns"]),
    "lowercase": lambda rows, p: _lowercase(rows, p["columns"]),
    "regex_filter": lambda rows, p: _regex_filter(rows, p["column"], p["pattern"]),
}
# 다원천 단계 — 표 묶음을 제자리 갱신하고 카운터를 돌려준다. `into` 가 있으면 그 표가 현재 표.
_MULTI_SOURCE_STEPS = {
    "map_schema": integration.map_schema,
    "union_sources": integration.union_sources,
    "join_sources": integration.join_sources,
    "parse_records": integration.parse_records,
    "reconcile": integration.reconcile,
}

# 서버 services.cleaning_recipes.STEP_CATALOG 와 같아야 한다 (테스트로 고정)
SUPPORTED_STEPS = (*_SINGLE_TABLE_STEPS, *_MULTI_SOURCE_STEPS, "validate_schema")
# (단계, 매개변수) → 허용값. 서버 설명표의 allowed와 같아야 한다 (테스트로 고정)
ALLOWED_VALUES: dict[tuple[str, str], tuple[str, ...]] = {
    ("normalize", "method"): ("zscore", "minmax"),
    ("cast", "to"): tuple(_CAST_MAP),
}


def check_allowed(steps: list[dict[str, Any]]) -> None:
    """허용값 밖 설정이면 실행 전에 CleaningError (예: normalize 'min-max'를 z-score로 돌리지 않음)"""
    for index, step in enumerate(steps):
        params = step.get("params", {})
        for (step_type, name), allowed in ALLOWED_VALUES.items():
            if step.get("type") == step_type and name in params and params[name] not in allowed:
                raise CleaningError(
                    f"{index + 1}번째 단계 '{step_type}'의 {name} 값 {params[name]!r}은 "
                    f"허용값 {list(allowed)} 밖입니다"
                )


def recipe_hash(recipe: dict[str, Any]) -> str:
    """규칙 지문 — 중앙 등록 지문·cleaning_output 매니페스트와 같은 정규 JSON sha256"""
    encoded = json.dumps(recipe, sort_keys=True, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def verify_recipe(recipe: dict[str, Any], expected_hash: str) -> None:
    """실행 전 대조 — 받은 규칙의 지문이 작업이 고정한 지문과 다르거나 허용값 밖이면 실행하지 않는다"""
    actual = recipe_hash(recipe)
    if actual != expected_hash:
        raise CleaningError(
            f"정제 규칙 지문 불일치 — 작업 고정 {expected_hash[:12]}…, 받은 규칙 {actual[:12]}…"
        )
    check_allowed(recipe.get("steps", []))


def _merge(counters: dict[str, int], extra: dict[str, int]) -> None:
    for key, value in extra.items():
        counters[key] = counters.get(key, 0) + value


def apply_recipe(
    data: Iterable[Row] | dict[str, list[Row]],
    steps: list[dict[str, Any]],
    *,
    mapping: dict[str, Any] | None = None,
    partitions: int = 1,
    parallelism: int = 1,
    on_progress: Callable[[int, int, str], None] | None = None,
) -> tuple[list[Row], dict[str, int]]:
    """레시피 step 리스트를 순차 적용. (cleaned_rows, 카운터) 반환.

    `data` 가 행 목록이면 기존 단일 표 동작 그대로다. `{원천: 행 목록}` 이면 다원천 단계로
    통합한 뒤의 현재 표를 돌려준다. 카운터는 `step_type → 건수` 와 단계별 세부
    (`<step>.<항목>` → 건수)이다. cleaned_rows는 호출자가 로컬에서만 쓴다.

    Raises:
        CleaningError: 허용값 밖 설정·매핑표 누락·원천 누락·단계 순서 오류·유효 행 0건 등
            정제 전체 실패.
    """
    check_allowed(steps)
    if isinstance(data, dict):
        tables = {name: list(rows) for name, rows in data.items()}
        current: str | None = None
    else:
        tables, current = {"rows": list(data)}, "rows"
    counters: dict[str, int] = {}
    for step_index, step in enumerate(steps):
        step_type = step["type"]
        params = step.get("params", {})
        if step_type == "reconcile" and "into" not in params:
            # 결과 표는 덱 7쪽 설정 밖이라 선택이다. 비우면 대상 표를 고친 결과로 바꾼다.
            params = {**params, "into": params.get("target")}
        if step_type in _MULTI_SOURCE_STEPS:
            mapping = integration.require_mapping(mapping, step_type)
            if step_type == "map_schema" and partitions > 1:
                _merge(counters, _parallel_map(tables, params, mapping, partitions, parallelism))
            else:
                # 키 결합/중복/충돌 해소는 전체 표 barrier에서 실행해 serial 의미를 유지한다.
                _merge(counters, _MULTI_SOURCE_STEPS[step_type](tables, params, mapping))
            current = params.get("into", current)
            if on_progress:
                on_progress(step_index + 1, len(steps), step_type)
            continue
        if step_type == "validate_schema":
            mapping = integration.require_mapping(mapping, step_type)
            current = params.get("source", current)
            rows = _current(tables, current, step_type)
            tables[current], extra = integration.validate_schema(rows, mapping)
            _merge(counters, extra)
            if on_progress:
                on_progress(step_index + 1, len(steps), step_type)
            continue
        if step_type not in _SINGLE_TABLE_STEPS:
            raise ValueError(f"지원하지 않는 step: {step_type}")
        rows = _current(tables, current, step_type)
        if partitions > 1 and step_type not in ("normalize", "dedupe"):
            with ThreadPoolExecutor(max_workers=max(1, min(parallelism, 8))) as pool:
                results = list(pool.map(lambda chunk: _SINGLE_TABLE_STEPS[step_type](chunk, params),
                                        _partitions(rows, partitions)))
            tables[current] = [row for chunk, _ in results for row in chunk]
            n = sum(count for _, count in results)
        else:
            tables[current], n = _SINGLE_TABLE_STEPS[step_type](rows, params)
        counters[step_type] = counters.get(step_type, 0) + n
        if on_progress:
            on_progress(step_index + 1, len(steps), step_type)
    return _current(tables, current, "결과"), counters


def _partitions(rows: list[Row], count: int) -> list[list[Row]]:
    """안정된 원래 행 순서/구간. 키를 사용하는 전역 단계는 이 분할에 적용하지 않는다."""
    width = max(1, math.ceil(len(rows) / max(1, min(count, 32))))
    return [rows[i:i + width] for i in range(0, len(rows), width)] or [[]]


def _parallel_map(tables, params, mapping, partitions, parallelism):
    def convert(item):
        source, rows = item
        local = {source: rows}
        counts = integration.map_schema(local, {"sources": [source]}, mapping)
        return source, local[source], counts
    work = [(source, chunk) for source in params["sources"]
            for chunk in _partitions(integration.require_table(tables, source), partitions)]
    combined = {source: [] for source in params["sources"]}
    counters: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=max(1, min(parallelism, 8))) as pool:
        for source, rows, extra in pool.map(convert, work):
            combined[source].extend(rows)
            _merge(counters, extra)
    tables.update(combined)
    return counters


def _current(tables: dict[str, list[Row]], current: str | None, step_type: str) -> list[Row]:
    if current is None:
        raise CleaningError(
            f"'{step_type}' 단계 앞에 결과 표가 정해지지 않았습니다 — 결과 표(into)를 만드는 "
            "단계나 validate_schema의 source가 먼저 와야 합니다"
        )
    return integration.require_table(tables, current)
