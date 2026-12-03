"""정제 레시피 단위 테스트"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from models.cleaning_schemas import CleaningRecipeRequest, CleaningStep
from services import cleaning_recipe_service


def _recipe(name: str = "hospital", version: str = "1.0.0") -> CleaningRecipeRequest:
    return CleaningRecipeRequest(
        name=name,
        version=version,
        description="basic recipe",
        steps=[
            CleaningStep(type="drop_nulls", params={"columns": ["age"]}),
            CleaningStep(type="dedupe", params={"keys": ["patient_id"]}),
        ],
    )


@pytest.mark.unit
def test_register_and_get_recipe():
    cleaning_recipe_service.register_recipe(_recipe())

    got = cleaning_recipe_service.get_recipe("hospital", "1.0.0")

    assert len(got.steps) == 2
    assert got.steps[0].type == "drop_nulls"


@pytest.mark.unit
def test_register_rejects_invalid_step_params():
    with pytest.raises(HTTPException) as exc:
        cleaning_recipe_service.register_recipe(
            CleaningRecipeRequest(
                name="bad",
                version="1.0.0",
                steps=[CleaningStep(type="drop_nulls", params={})],  # columns 누락
            )
        )
    assert exc.value.status_code == 400


@pytest.mark.unit
def test_register_duplicate_version_returns_409():
    cleaning_recipe_service.register_recipe(_recipe())
    with pytest.raises(HTTPException) as exc:
        cleaning_recipe_service.register_recipe(_recipe())
    assert exc.value.status_code == 409


@pytest.mark.unit
def test_register_rejects_unknown_step_type():
    with pytest.raises(Exception):
        cleaning_recipe_service.register_recipe(
            CleaningRecipeRequest(
                name="x",
                version="1.0.0",
                steps=[CleaningStep(type="ghost_step", params={})],  # type: ignore[arg-type]
            )
        )


@pytest.mark.unit
def test_list_versions_sorted_desc():
    for v in ("1.0.0", "1.2.0", "1.1.0"):
        cleaning_recipe_service.register_recipe(_recipe(version=v))

    versions = [r.version for r in cleaning_recipe_service.list_versions("hospital")]

    assert versions == ["1.2.0", "1.1.0", "1.0.0"]


@pytest.mark.unit
def test_delete_recipe_removes_entry():
    cleaning_recipe_service.register_recipe(_recipe())

    cleaning_recipe_service.delete_recipe("hospital", "1.0.0")

    with pytest.raises(HTTPException):
        cleaning_recipe_service.get_recipe("hospital", "1.0.0")


# ---------- 매핑표·정합성 단계 (F2) ----------

MAPPING = {
    "key": "id",
    "common_schema": {"id": {"type": "str"}, "x1": {"type": "float", "min": -30, "max": 30}},
    "sources": {"a": {"columns": {"rid": "id", "feat": "x1"}, "units": {"x1": "dx"}}},
    "units": {"x1": {"dx": {"scale": 0.1, "offset": -10}}},
    "codes": {},
}


def _mapped_recipe(mapping: dict | None = MAPPING) -> CleaningRecipeRequest:
    return CleaningRecipeRequest(
        name="hvc",
        version="1.0.0",
        steps=[
            CleaningStep(type="map_schema", params={"sources": ["a"]}),
            CleaningStep(type="validate_schema", params={"source": "a"}),
        ],
        mapping=mapping,
    )


@pytest.mark.unit
def test_register_recipe_stores_mapping_table():
    cleaning_recipe_service.register_recipe(_mapped_recipe())

    got = cleaning_recipe_service.get_recipe("hvc", "1.0.0").model_dump()

    assert got["mapping"]["sources"]["a"]["columns"] == {"rid": "id", "feat": "x1"}
    assert got["mapping"]["units"]["x1"]["dx"] == {"scale": 0.1, "offset": -10.0}
    assert got["mapping"]["common_schema"]["x1"]["min"] == -30


@pytest.mark.unit
def test_mapping_steps_require_mapping_table():
    with pytest.raises(HTTPException) as exc:
        cleaning_recipe_service.register_recipe(_mapped_recipe(mapping=None))
    assert exc.value.status_code == 400
    assert "매핑표" in exc.value.detail


@pytest.mark.unit
def test_map_schema_rejects_source_missing_from_mapping():
    request = _mapped_recipe()
    request.steps[0] = CleaningStep(type="map_schema", params={"sources": ["ghost"]})
    with pytest.raises(HTTPException) as exc:
        cleaning_recipe_service.register_recipe(request)
    assert exc.value.status_code == 400
    assert "ghost" in exc.value.detail


@pytest.mark.unit
@pytest.mark.parametrize(
    "patch",
    [
        {"key": "nope"},  # 키가 공통 스키마에 없음
        {"sources": {"a": {"columns": {"rid": "zzz"}}}},  # 대응 컬럼이 공통 스키마에 없음
        {"sources": {"a": {"columns": {"rid": "id"}, "units": {"id": "dx"}}}},  # 단위표에 없음
        {"sources": {"a": {"columns": {"rid": "id"}, "codes": {"id": "nope"}}}},  # 코드표 없음
    ],
)
def test_mapping_rejects_dangling_references(patch):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _mapped_recipe({**MAPPING, **patch})


@pytest.mark.unit
def test_server_step_catalog_matches_sdk_steps():
    from typing import get_args

    from models.cleaning_schemas import StepType
    from services.cleaning_recipes import STEP_CATALOG
    from silo_sdk.cleaning import SUPPORTED_STEPS

    assert set(STEP_CATALOG) == set(SUPPORTED_STEPS) == set(get_args(StepType))


# ---------- 교차 단계·전체 레시피 등록 (F5) ----------


@pytest.mark.unit
def test_full_hvc_recipe_registers_on_server():
    from silo_sdk import synthetic

    recipe = cleaning_recipe_service.register_recipe(
        CleaningRecipeRequest(name="silo-hvc", version="1.0.0", steps=synthetic.HVC_STEPS,
                              mapping=synthetic.HVC_MAPPING)
    )

    assert [s.type for s in recipe.steps] == [s["type"] for s in synthetic.HVC_STEPS]
    assert recipe.mapping.sources["records"].format == "records"


@pytest.mark.unit
@pytest.mark.parametrize(
    "step",
    [
        CleaningStep(type="parse_records", params={"source": "period_a", "into": "f"}),
        CleaningStep(type="map_schema", params={"sources": ["records"]}),
    ],
    ids=["records-step-on-table", "table-step-on-records"],
)
def test_source_format_must_match_step(step):
    from silo_sdk import synthetic

    with pytest.raises(HTTPException) as exc:
        cleaning_recipe_service.register_recipe(
            CleaningRecipeRequest(name="bad", version="1.0.0", steps=[step],
                                  mapping=synthetic.HVC_MAPPING)
        )
    assert exc.value.status_code == 400
    assert "형식" in exc.value.detail


# ---------- 단계 설명표 (R2): 덱 7쪽 14종 고정 표 대조 · 사일로 SDK 일치 ----------

# 덱 '연합컴퓨팅 플랫폼 정리 v5.pptx' 7쪽 표 (sha256 557edfc5…, 2026-12-03 사용자 저장본) 그대로.
# (단계 코드, 단계 한글 이름, 하는 일, 설정 원문, 설정 이름 목록, 보고 건수). 앞 6줄이 통합, 뒤 8줄이 기본 정제.
DECK_P7 = [
    ("map_schema", "형식 맞춤", "원천 열을 공통 형식으로, 매핑 밖 열은 버림",
     "원천 목록, 매핑표", ["원천 목록", "매핑표"], "변환 실패 사유별 건수"),
    ("union_sources", "수평 결합", "행 이어 붙이기, 같은 키는 처음 행만",
     "원천 목록, 결과 표", ["원천 목록", "결과 표"], "원천 안·원천 간 중복 수"),
    ("join_sources", "수직 결합", "키로 inner join, 왼쪽 값 우선",
     "왼쪽·오른쪽 표, 결과 표", ["왼쪽 표", "오른쪽 표", "결과 표"], "키 불일치·키 결측 제외 수"),
    ("parse_records", "기록 변환", "기록 1건을 공통 열 행으로",
     "기록 원천, 결과 표", ["기록 원천", "결과 표"], "변환 실패 수"),
    ("reconcile", "충돌 해소", "우선 원천 → 최신 시각 → 오차 안 평균, 밖은 결측",
     "대상 표, 원천, 열", ["대상 표", "원천", "열"], "충돌 수, 규칙별 해소 수"),
    ("validate_schema", "최종 검사", "존재·형식·유한·범위 위반 행 제외, 0건이면 실패",
     "매핑표의 공통 스키마", ["매핑표"], "위반 사유별 제외 수"),
    ("drop_nulls", "결측 행 제거", "지정 열이 빈 행 제거", "열 목록", ["열 목록"], "제거 행 수"),
    ("clip_outliers", "이상값 보정", "범위 밖 값을 경계값으로",
     "열, 하한, 상한", ["열", "하한", "상한"], "보정 값 수"),
    ("dedupe", "중복 제거", "같은 키 조합 행 제거", "키 목록", ["키 목록"], "제거 행 수"),
    ("cast", "자료형 변환", "정수·실수·문자·참거짓으로 변환",
     "열, 바꿀 형식", ["열", "바꿀 형식"], "변환 건수"),
    ("normalize", "정규화", "z-score(기본) 또는 min-max", "열, 방식", ["열", "방식"], "처리 건수"),
    ("trim_whitespace", "공백 제거", "문자열 앞뒤 공백 제거", "열 목록", ["열 목록"], "처리 건수"),
    ("lowercase", "소문자화", "문자열을 소문자로", "열 목록", ["열 목록"], "처리 건수"),
    ("regex_filter", "정규식 필터", "패턴에 맞지 않는 행 제거", "열, 패턴", ["열", "패턴"], "제거 행 수"),
]


@pytest.mark.unit
def test_step_catalog_matches_deck_page7_table():
    from services.cleaning_recipes import step_catalog

    catalog = step_catalog()

    assert [e.type for e in catalog] == [row[0] for row in DECK_P7]
    assert [e.group for e in catalog] == ["integration"] * 6 + ["basic"] * 8
    assert {e.group_label for e in catalog} == {"통합", "기본 정제"}
    for entry, (_, label, summary, _raw, settings, report) in zip(catalog, DECK_P7):
        assert (entry.label, entry.summary, entry.report_label) == (label, summary, report)
        param_labels = {p.label for p in entry.params}
        deck_params = [s for s in settings if s != "매핑표"]
        assert set(deck_params) <= param_labels, entry.type  # 덱 설정은 모두 담는다
        if "매핑표" in settings:
            assert entry.needs_mapping, entry.type
        for param in entry.params:
            if param.label not in deck_params:  # 덱에 없는 설정은 선택
                assert not param.required, (entry.type, param.name)


@pytest.mark.unit
def test_deck_choice_labels_for_normalize_and_cast():
    from services.cleaning_recipes import STEP_CATALOG

    method = next(p for p in STEP_CATALOG["normalize"]["params"] if p["name"] == "method")
    to = next(p for p in STEP_CATALOG["cast"]["params"] if p["name"] == "to")

    assert [c["label"] for c in method["allowed"]] == ["z-score", "min-max"]  # 덱 표기
    assert method["default"] == "zscore"  # 덱 'z-score(기본)'
    assert [c["label"] for c in to["allowed"]] == ["정수", "실수", "문자", "참거짓"]


@pytest.mark.unit
def test_step_catalog_allowed_values_match_sdk():
    from services.cleaning_recipes import STEP_CATALOG
    from silo_sdk.cleaning import ALLOWED_VALUES

    catalog = {
        (step, p["name"]): tuple(c["value"] for c in p["allowed"])
        for step, entry in STEP_CATALOG.items() for p in entry["params"] if p["allowed"]
    }
    assert catalog == ALLOWED_VALUES


def _required_only(steps):
    from services.cleaning_recipes import required_params

    return [{"type": s["type"], "params": {k: v for k, v in s["params"].items()
                                           if k in required_params(s["type"])}} for s in steps]


BASIC_STEPS = [
    {"type": "trim_whitespace", "params": {"columns": ["name"]}},
    {"type": "lowercase", "params": {"columns": ["name"]}},
    {"type": "regex_filter", "params": {"column": "name", "pattern": "^[a-z]"}},
    {"type": "drop_nulls", "params": {"columns": ["age"]}},
    {"type": "cast", "params": {"column": "age", "to": "float"}},
    {"type": "clip_outliers", "params": {"column": "age", "lower": 0, "upper": 120}},
    {"type": "dedupe", "params": {"keys": ["name"]}},
    {"type": "normalize", "params": {"column": "age", "method": "minmax"}},
]
BASIC_ROWS = [{"name": " Kim ", "age": "30"}, {"name": "LEE", "age": "200"},
              {"name": "lee", "age": "40"}, {"name": "park", "age": None}, {"name": "1x", "age": "5"}]


def _run(steps, *, mapped):
    from silo_sdk import synthetic
    from silo_sdk.cleaning import apply_recipe

    if mapped:
        return apply_recipe(synthetic.generate_sources("silo-1"), steps, mapping=synthetic.HVC_MAPPING)
    return apply_recipe([dict(r) for r in BASIC_ROWS], steps)


@pytest.mark.unit
@pytest.mark.parametrize("mapped", [False, True], ids=["basic-8", "integration-6"])
def test_sdk_runs_every_step_with_catalog_required_params_only(mapped):
    from silo_sdk import synthetic

    steps = _required_only(synthetic.HVC_STEPS if mapped else BASIC_STEPS)

    rows, counters = _run(steps, mapped=mapped)

    assert rows
    assert {s["type"] for s in steps} <= set(counters)


@pytest.mark.unit
@pytest.mark.parametrize("mapped", [False, True], ids=["basic-8", "integration-6"])
def test_sdk_needs_every_catalog_required_param(mapped):
    from services.cleaning_recipes import required_params
    from silo_sdk import synthetic

    steps = _required_only(synthetic.HVC_STEPS if mapped else BASIC_STEPS)
    for index, step in enumerate(steps):
        for name in required_params(step["type"]):
            broken = [dict(s) for s in steps]
            broken[index] = {"type": step["type"],
                             "params": {k: v for k, v in step["params"].items() if k != name}}
            with pytest.raises((KeyError, ValueError, TypeError)):
                _run(broken, mapped=mapped)


@pytest.mark.unit
@pytest.mark.parametrize("mapped", [False, True], ids=["basic-8", "integration-6"])
def test_sdk_counters_are_named_in_catalog(mapped):
    from fnmatch import fnmatchcase

    from services.cleaning_recipes import STEP_CATALOG
    from silo_sdk import synthetic

    _, counters = _run(synthetic.HVC_STEPS if mapped else BASIC_STEPS, mapped=mapped)

    patterns = [c["key"].replace("{source}", "*").replace("{reason}", "*")
                for entry in STEP_CATALOG.values() for c in entry["counters"]]
    unnamed = [k for k in counters if not any(fnmatchcase(k, p) for p in patterns)]
    assert unnamed == []


@pytest.mark.unit
def test_reconcile_without_into_writes_back_to_target():
    from silo_sdk import synthetic

    steps = [dict(s) for s in synthetic.HVC_STEPS]
    reconcile = next(i for i, s in enumerate(steps) if s["type"] == "reconcile")
    steps[reconcile] = {"type": "reconcile", "params": {
        k: v for k, v in steps[reconcile]["params"].items() if k != "into"}}

    without_into, _ = _run(steps, mapped=True)
    with_into, _ = _run(synthetic.HVC_STEPS, mapped=True)

    assert without_into == with_into
