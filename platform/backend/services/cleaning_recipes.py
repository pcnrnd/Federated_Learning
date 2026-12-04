"""정제 단계 설명표 — 사일로 SDK와 공유되는 단계 정의.

각 단계의 의미는 사일로 SDK가 해석해 로컬 데이터에 적용한다. 중앙은 단계 메타만 저장한다.
이름·묶음·하는 일·보고 건수는 덱 7쪽 표기를 따르고, 덱에 없는 설정은 선택(required False)이다.
화면 폼(GET /api/cleaning-recipes/steps)과 등록 검사가 이 표 하나를 쓴다.
"""
from __future__ import annotations

from typing import Any

from models.cleaning_schemas import StepCatalogEntry

_GROUP_LABELS = {"integration": "통합", "basic": "기본 정제"}


def _p(name: str, label: str, type_: str, required: bool = True, *, default: Any = None,
       allowed: list[tuple[str, str]] | None = None, description: str = "") -> dict[str, Any]:
    return {
        "name": name, "label": label, "type": type_, "required": required, "default": default,
        "allowed": [{"value": v, "label": lb} for v, lb in allowed] if allowed else None,
        "description": description,
    }


def _c(key: str, label: str) -> dict[str, str]:
    return {"key": key, "label": label}


CAST_TYPES = [("int", "정수"), ("float", "실수"), ("str", "문자"), ("bool", "참거짓")]
NORMALIZE_METHODS = [("zscore", "z-score"), ("minmax", "min-max")]
_KEYS_NOTE = "비우면 매핑표의 키"

# 덱 7쪽 순서: 통합 6종 → 기본 정제 8종
STEP_CATALOG: dict[str, dict[str, Any]] = {
    "map_schema": {
        "label": "형식 맞춤", "group": "integration", "needs_mapping": True,
        "summary": "원천 열을 공통 형식으로, 매핑 밖 열은 버림",
        "params": [_p("sources", "원천 목록", "sources")],
        "report_label": "변환 실패 사유별 건수",
        "counters": [
            _c("map_schema", "변환 행 수"),
            _c("map_schema.rows.{source}", "원천별 변환 행 수"),
            _c("map_schema.code_unmapped", "코드표에 없는 값 수"),
            _c("map_schema.cast_failed", "형식 변환 실패 수"),
            _c("map_schema.unknown_unit", "모르는 단위 수"),
        ],
    },
    "union_sources": {
        "label": "수평 결합", "group": "integration", "needs_mapping": True,
        "summary": "행 이어 붙이기, 같은 키는 처음 행만",
        "params": [
            _p("sources", "원천 목록", "tables"),
            _p("into", "결과 표", "table"),
            _p("keys", "키 목록", "columns", False, description=_KEYS_NOTE),
        ],
        "report_label": "원천 안·원천 간 중복 수",
        "counters": [
            _c("union_sources", "제거한 중복 수"),
            _c("union_sources.duplicates.within", "원천 안 중복 수"),
            _c("union_sources.duplicates.cross", "원천 간 중복 수"),
            _c("union_sources.in.{source}", "원천별 입력 행 수"),
            _c("union_sources.combined", "입력 행 합"),
            _c("union_sources.out", "결과 행 수"),
        ],
    },
    "join_sources": {
        "label": "수직 결합", "group": "integration", "needs_mapping": True,
        "summary": "키로 inner join, 왼쪽 값 우선",
        "params": [
            _p("left", "왼쪽 표", "table"),
            _p("right", "오른쪽 표", "table"),
            _p("into", "결과 표", "table"),
            _p("keys", "키 목록", "columns", False, description=_KEYS_NOTE),
        ],
        "report_label": "키 불일치·키 결측 제외 수",
        "counters": [
            _c("join_sources", "제외 수 합"),
            _c("join_sources.excluded.left_only", "왼쪽에만 있는 키 제외 수"),
            _c("join_sources.excluded.right_only", "오른쪽에만 있는 키 제외 수"),
            _c("join_sources.excluded.missing_key", "키 결측 제외 수"),
            _c("join_sources.excluded.right_duplicate", "오른쪽 중복 키 제외 수"),
            _c("join_sources.in.left", "왼쪽 입력 행 수"),
            _c("join_sources.in.right", "오른쪽 입력 행 수"),
            _c("join_sources.matched", "결합 행 수"),
        ],
    },
    "parse_records": {
        "label": "기록 변환", "group": "integration", "needs_mapping": True,
        "summary": "기록 1건을 공통 열 행으로",
        "params": [
            _p("source", "기록 원천", "source"),
            _p("into", "결과 표", "table"),
        ],
        "report_label": "변환 실패 수",
        "counters": [
            _c("parse_records", "변환 행 수"),
            _c("parse_records.in", "입력 기록 수"),
            _c("parse_records.out", "결과 행 수"),
            _c("parse_records.conversion_failed", "변환 실패 수"),
            _c("parse_records.conversion_failed.{reason}", "사유별 변환 실패 수"),
        ],
    },
    "reconcile": {
        "label": "충돌 해소", "group": "integration", "needs_mapping": True,
        "summary": "우선 원천 → 최신 시각 → 오차 안 평균, 밖은 결측",
        "params": [
            _p("target", "대상 표", "table"),
            _p("sources", "원천", "tables"),
            _p("columns", "열", "columns"),
            _p("into", "결과 표", "table", False, description="비우면 대상 표"),
            _p("priority", "우선 원천", "tables", False, description="비우면 대상 표가 우선"),
            _p("tolerance", "허용 오차", "number", False, default=0),
        ],
        "report_label": "충돌 수, 규칙별 해소 수",
        "counters": [
            _c("reconcile", "충돌 수"),
            _c("reconcile.conflicts", "충돌 수"),
            _c("reconcile.resolved.priority", "우선 원천으로 해소 수"),
            _c("reconcile.resolved.latest", "최신 시각으로 해소 수"),
            _c("reconcile.resolved.tolerance", "오차 안 평균으로 해소 수"),
            _c("reconcile.unresolved", "미해소 수"),
            _c("reconcile.orphans", "대상 표에 없는 행 수"),
            _c("reconcile.out", "결과 행 수"),
        ],
    },
    "validate_schema": {
        "label": "최종 검사", "group": "integration", "needs_mapping": True,
        "summary": "존재·형식·유한·범위 위반 행 제외, 0건이면 실패",
        "params": [_p("source", "검사할 표", "table", False, description="비우면 직전 결과 표")],
        "report_label": "위반 사유별 제외 수",
        "counters": [
            _c("validate_schema", "제외 행 수"),
            _c("validate_schema.excluded.missing", "값 없음 제외 수"),
            _c("validate_schema.excluded.type_mismatch", "형식 위반 제외 수"),
            _c("validate_schema.excluded.non_finite", "유한하지 않은 값 제외 수"),
            _c("validate_schema.excluded.out_of_range", "범위 밖 제외 수"),
            _c("validate_schema.out", "통과 행 수"),
        ],
    },
    "drop_nulls": {
        "label": "결측 행 제거", "group": "basic", "needs_mapping": False,
        "summary": "지정 열이 빈 행 제거",
        "params": [_p("columns", "열 목록", "columns")],
        "report_label": "제거 행 수",
        "counters": [_c("drop_nulls", "제거 행 수")],
    },
    "clip_outliers": {
        "label": "이상값 보정", "group": "basic", "needs_mapping": False,
        "summary": "범위 밖 값을 경계값으로",
        "params": [
            _p("column", "열", "column"),
            _p("lower", "하한", "number"),
            _p("upper", "상한", "number"),
        ],
        "report_label": "보정 값 수",
        "counters": [_c("clip_outliers", "보정 값 수")],
    },
    "dedupe": {
        "label": "중복 제거", "group": "basic", "needs_mapping": False,
        "summary": "같은 키 조합 행 제거",
        "params": [_p("keys", "키 목록", "columns")],
        "report_label": "제거 행 수",
        "counters": [_c("dedupe", "제거 행 수")],
    },
    "cast": {
        "label": "자료형 변환", "group": "basic", "needs_mapping": False,
        "summary": "정수·실수·문자·참거짓으로 변환",
        "params": [
            _p("column", "열", "column"),
            _p("to", "바꿀 형식", "choice", allowed=CAST_TYPES),
        ],
        "report_label": "변환 건수",
        "counters": [_c("cast", "변환 건수")],
    },
    "normalize": {
        "label": "정규화", "group": "basic", "needs_mapping": False,
        "summary": "z-score(기본) 또는 min-max",
        "params": [
            _p("column", "열", "column"),
            _p("method", "방식", "choice", False, default="zscore", allowed=NORMALIZE_METHODS),
        ],
        "report_label": "처리 건수",
        "counters": [_c("normalize", "처리 건수")],
    },
    "trim_whitespace": {
        "label": "공백 제거", "group": "basic", "needs_mapping": False,
        "summary": "문자열 앞뒤 공백 제거",
        "params": [_p("columns", "열 목록", "columns")],
        "report_label": "처리 건수",
        "counters": [_c("trim_whitespace", "처리 건수")],
    },
    "lowercase": {
        "label": "소문자화", "group": "basic", "needs_mapping": False,
        "summary": "문자열을 소문자로",
        "params": [_p("columns", "열 목록", "columns")],
        "report_label": "처리 건수",
        "counters": [_c("lowercase", "처리 건수")],
    },
    "regex_filter": {
        "label": "정규식 필터", "group": "basic", "needs_mapping": False,
        "summary": "패턴에 맞지 않는 행 제거",
        "params": [
            _p("column", "열", "column"),
            _p("pattern", "패턴", "text"),
        ],
        "report_label": "제거 행 수",
        "counters": [_c("regex_filter", "제거 행 수")],
    },
}


def step_catalog() -> list[StepCatalogEntry]:
    """설명표를 응답 모델로 — 덱 7쪽 순서"""
    return [
        StepCatalogEntry(type=step, group_label=_GROUP_LABELS[entry["group"]], **entry)
        for step, entry in STEP_CATALOG.items()
    ]


def required_params(step_type: str) -> list[str]:
    return [p["name"] for p in STEP_CATALOG[step_type]["params"] if p["required"]]


# 매핑표의 원천을 직접 읽는 단계 → (원천 파라미터, 요구 형식)
_SOURCE_PARAMS: dict[str, tuple[str, str]] = {
    "map_schema": ("sources", "table"),
    "parse_records": ("source", "records"),
}


def validate_step_params(step_type: str, params: dict[str, Any]) -> None:
    """레시피 등록 시 호출 — 누락된 필수 파라미터와 허용값 밖 설정을 사전에 거부"""
    if step_type not in STEP_CATALOG:
        raise ValueError(f"지원하지 않는 step: {step_type}")
    missing = [k for k in required_params(step_type) if k not in params]
    if missing:
        raise ValueError(f"'{step_type}' 누락 필수 파라미터: {missing}")
    for spec in STEP_CATALOG[step_type]["params"]:
        allowed = [c["value"] for c in spec["allowed"] or []]
        if allowed and spec["name"] in params and params[spec["name"]] not in allowed:
            raise ValueError(
                f"'{step_type}' {spec['label']}({spec['name']}) 값 {params[spec['name']]!r}은 "
                f"허용값 {allowed} 밖입니다"
            )


def validate_mapping_usage(
    step_type: str, params: dict[str, Any], source_formats: dict[str, str] | None
) -> None:
    """다원천 단계가 매핑표를 갖췄는지, 가리키는 원천이 매핑표에 있고 형식이 맞는지 검사.

    source_formats: 매핑표의 원천 이름 → 형식(table|records) (매핑표가 없으면 None)
    """
    if not STEP_CATALOG[step_type]["needs_mapping"]:
        return
    if source_formats is None:
        raise ValueError(f"'{step_type}' 단계에는 레시피 매핑표(mapping)가 필요합니다")
    if step_type not in _SOURCE_PARAMS:
        return
    param, fmt = _SOURCE_PARAMS[step_type]
    value = params[param]
    names = value if isinstance(value, list) else [value]
    unknown = [n for n in names if n not in source_formats]
    if unknown:
        raise ValueError(f"'{step_type}': 매핑표에 없는 원천 {unknown}")
    wrong = [n for n in names if source_formats[n] != fmt]
    if wrong:
        raise ValueError(f"'{step_type}': {fmt} 형식이 아닌 원천 {wrong}")
