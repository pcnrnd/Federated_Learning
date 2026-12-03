"""데이터 정제 (분산/샤딩) 스키마

개인정보 보호:
  * 레시피·잡·결과 어디에도 원시 데이터 필드 없음.
  * 사일로는 행수/카운터만 보고한다.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Literal

from pydantic import (
    BaseModel,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

JobStatus = Literal["pending", "running", "completed", "partial", "failed"]
ShardStatus = Literal["pending", "running", "retry_wait", "completed", "failed"]
StepType = Literal[
    "drop_nulls",
    "clip_outliers",
    "dedupe",
    "cast",
    "normalize",
    "trim_whitespace",
    "lowercase",
    "regex_filter",
    "map_schema",
    "validate_schema",
    "union_sources",
    "join_sources",
    "parse_records",
    "reconcile",
]
# 공통 스키마 지문 = sha256 hex — 원본 값이 실려 오지 않도록 형식을 강제한다
Fingerprint = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]
ColumnType = Literal["str", "int", "float", "bool"]


StepGroup = Literal["integration", "basic"]
# 매개변수 형식 — 열·표 이름(하나·목록), 매핑표 원천 이름(하나·목록), 숫자, 글자, 허용값 중 하나
StepParamType = Literal[
    "column", "columns", "table", "tables", "source", "sources", "number", "text", "choice"
]


class StepParamChoice(BaseModel):
    """허용값 하나 — 저장 값과 화면 표기"""

    value: str
    label: str


class StepParamSpec(BaseModel):
    """단계 매개변수 하나의 설명 — 화면 폼과 서버 검사가 같은 표를 쓴다"""

    name: str
    label: str
    type: StepParamType
    required: bool
    default: Any = None
    allowed: list[StepParamChoice] | None = None
    description: str = ""


class StepCounterSpec(BaseModel):
    """보고 건수 하나 — key의 {source}·{reason} 자리는 실제 원천·사유 이름으로 바뀐다"""

    key: str
    label: str


class StepCatalogEntry(BaseModel):
    """GET /api/cleaning-recipes/steps 항목 — 덱 7쪽 정제 단계 14종 중 하나"""

    type: StepType
    label: str
    group: StepGroup
    group_label: str
    summary: str
    needs_mapping: bool
    params: list[StepParamSpec]
    report_label: str
    counters: list[StepCounterSpec]


class CleaningStep(BaseModel):
    """레시피의 단일 정제 단계 — 메타데이터만 (실제 적용은 사일로 SDK)"""

    type: StepType
    params: dict[str, Any] = Field(default_factory=dict)


class ColumnSpec(BaseModel):
    """공통 스키마 컬럼 — 형식과 선택적 허용 범위 (validate_schema 기준)"""

    type: ColumnType
    min: float | None = None
    max: float | None = None


class UnitSpec(BaseModel):
    """단위 변환 — 기준 단위 값 = 원천 값 × scale + offset"""

    scale: float = 1.0
    offset: float = 0.0


class SourceMapping(BaseModel):
    """원천 하나의 매핑 — 원천 컬럼 → 공통 컬럼, 단위·코드표 지정"""

    format: Literal["table", "records"] = "table"
    columns: dict[str, str] = Field(..., min_length=1, description="원천 컬럼 → 공통 컬럼")
    units: dict[str, str] = Field(default_factory=dict, description="공통 컬럼 → 단위 이름")
    codes: dict[str, str] = Field(default_factory=dict, description="공통 컬럼 → 코드표 이름")
    # records 형식(JSON 기록) 전용 — 한 기록 = 엔터티·속성 코드·값·단위·관측 시각
    attribute_field: str | None = None
    attribute_codes: str | None = Field(default=None, description="속성 코드 → 공통 컬럼 코드표")
    value_field: str | None = None
    unit_field: str | None = None
    time_field: str | None = None


class CleaningMapping(BaseModel):
    """레시피 매핑표 — 컬럼 대응·형 변환·단위 배율/오프셋·코드표 (메타데이터만, 원시 값 없음)"""

    key: str = "id"
    common_schema: dict[str, ColumnSpec] = Field(..., min_length=1)
    sources: dict[str, SourceMapping] = Field(default_factory=dict)
    units: dict[str, dict[str, UnitSpec]] = Field(default_factory=dict)
    codes: dict[str, dict[str, Any]] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_references(self) -> CleaningMapping:
        schema = self.common_schema
        if self.key not in schema:
            raise ValueError(f"key '{self.key}'가 공통 스키마에 없습니다")
        for col in self.units:
            if col not in schema:
                raise ValueError(f"단위표 컬럼 '{col}'가 공통 스키마에 없습니다")
            if schema[col].type not in ("int", "float"):
                raise ValueError(f"단위표 컬럼 '{col}'는 숫자(int·float) 형식이어야 합니다")
        for name, src in self.sources.items():
            for col in src.columns.values():
                if col not in schema:
                    raise ValueError(f"원천 '{name}': 대응 컬럼 '{col}'가 공통 스키마에 없습니다")
            for col, unit in src.units.items():
                if unit not in self.units.get(col, {}):
                    raise ValueError(f"원천 '{name}': 단위표에 '{col}' 단위 '{unit}'가 없습니다")
            tables = [*src.codes.values(), *([src.attribute_codes] if src.attribute_codes else [])]
            for table in tables:
                if table not in self.codes:
                    raise ValueError(f"원천 '{name}': 코드표 '{table}'가 없습니다")
            if src.format == "records" and not (src.attribute_field and src.value_field):
                raise ValueError(f"원천 '{name}': 기록 형식은 attribute_field·value_field가 필요합니다")
        return self


class CleaningRecipeRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=64)
    version: str = Field(..., description="SemVer (예: 1.0.0)")
    description: str = ""
    steps: list[CleaningStep] = Field(..., min_length=1)
    mapping: CleaningMapping | None = Field(
        default=None, description="다원천 단계(map_schema 등)용 매핑표"
    )

    @field_validator("version")
    @classmethod
    def _check_semver(cls, v: str) -> str:
        parts = v.split(".")
        if len(parts) != 3 or not all(p.isdigit() for p in parts):
            raise ValueError("version은 SemVer 형식이어야 합니다 (예: 1.0.0)")
        return v


class DryRunRequest(BaseModel):
    """시험 실행 요청 — 규칙을 그룹 사일로에서 저장 없이 돌려 단계별 건수만 받는다"""

    group_id: str = Field(..., min_length=1)
    dataset_label: str = Field(..., min_length=1)


class DryRunSilo(BaseModel):
    """사일로 하나의 시험 실행 건수 — 1~9건은 -1로 가린다. 행 단위 값은 없다"""

    silo_id: str
    status: Literal["completed", "failed", "no_reply"]
    rows_in: int | None = None
    rows_out: int | None = None
    step_counters: dict[str, int] = Field(default_factory=dict)
    error: str | None = None


class DryRunResult(BaseModel):
    dry_run_id: str
    status: Literal["running", "completed", "failed"]
    silos: list[DryRunSilo] = Field(default_factory=list)


class CleaningRecipe(BaseModel):
    name: str
    version: str
    description: str
    steps: list[CleaningStep]
    created_at: str
    mapping: CleaningMapping | None = None


class RegisteredRecipe(CleaningRecipe):
    """목록·등록 응답 — 등록 때 중앙이 만든 규칙 지문을 함께 싣는다.

    단일 조회 본문은 지문 대상 그대로라 recipe_hash를 싣지 않는다(사일로가 그 본문으로 다시 계산).
    """

    recipe_hash: Fingerprint


class CleaningExecutionOptions(BaseModel):
    scheduled_at: str | None = None
    interval_seconds: int | None = Field(default=None, ge=1)
    max_occurrences: int | None = Field(default=None, ge=1)
    depends_on: list[str] = Field(default_factory=list)
    max_attempts: int = Field(default=3, ge=1, le=10)
    retry_backoff_seconds: int = Field(default=5, ge=0, le=3600)
    timeout_seconds: int = Field(default=300, ge=1, le=86400)
    partitions: int = Field(default=4, ge=1, le=32)
    parallelism: int = Field(default=2, ge=1, le=8)

    @field_validator("scheduled_at")
    @classmethod
    def _time(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("실행 시각에는 시간대가 필요합니다")
        return parsed.astimezone(timezone.utc).isoformat()


class CleaningJobCreate(CleaningExecutionOptions):
    """잡 생성 요청 — 그룹 멤버 사일로마다 1 샤드를 자동 배정"""

    job_id: str = Field(..., min_length=1, max_length=64)
    recipe_name: str
    recipe_version: str
    group_id: str
    dataset_label: str = Field(
        ...,
        description="사일로가 작업 대상으로 인식하는 데이터셋 식별자 (예: 'patients_2026Q2')",
    )
    notes: str = ""


class ShardAssignment(BaseModel):
    """샤드 → 사일로 배정"""

    shard_index: int = Field(..., ge=0)
    silo_id: str
    status: ShardStatus = "pending"
    rows_in: int = 0
    rows_out: int = 0
    step_counters: dict[str, int] = Field(
        default_factory=dict,
        description="step별 적용 카운트 (예: {'drop_nulls':123,'dedupe':45})",
    )
    started_at: str | None = None
    completed_at: str | None = None
    error: str | None = None
    schema_fingerprint: Fingerprint | None = None
    attempt: int = 0
    attempt_id: str | None = None
    claim_id: str | None = None
    deadline_at: str | None = None
    next_attempt_at: str | None = None
    attempts: list[dict[str, Any]] = Field(default_factory=list)
    processed_units: int = 0
    total_units: int = 0
    stage: str = "waiting"
    output_id: Fingerprint | None = None
    output_hash: Fingerprint | None = None
    source_hash: Fingerprint | None = None
    recipe_hash: Fingerprint | None = None
    report_digest: Fingerprint | None = None


class CleaningJob(CleaningExecutionOptions):
    job_id: str
    recipe_name: str
    recipe_version: str
    recipe_hash: Fingerprint | None = None  # 생성 때 고정한 규칙 지문 (이전 작업은 없음)
    group_id: str
    dataset_label: str
    status: JobStatus
    shards: list[ShardAssignment]
    total_rows_in: int = 0
    total_rows_out: int = 0
    aggregated_counters: dict[str, int] = Field(default_factory=dict)
    created_at: str
    updated_at: str
    notes: str = ""
    schedule_id: str | None = None
    occurrence: int = 1
    generation: int = 0
    blocked_reason: str | None = None
    events: list[dict[str, str]] = Field(default_factory=list)
    flower_run_id: int | None = None  # Flower 정제 전달 실행(진행 중일 때만)
    flower_submitted_at: str | None = None


class ShardReport(BaseModel):
    """사일로 → 중앙: 샤드 처리 결과 보고 (통계만)"""

    job_id: str
    shard_index: int
    silo_id: str
    rows_in: int = Field(..., ge=0)
    rows_out: int = Field(..., ge=0)
    step_counters: dict[str, int] = Field(default_factory=dict)
    started_at: str
    completed_at: str
    error: str | None = None
    schema_fingerprint: Fingerprint | None = Field(
        default=None, description="정제 결과 공통 스키마 지문 (정렬된 컬럼:형식의 sha256)"
    )
    attempt_id: str | None = None
    retryable: bool = False
    output_id: Fingerprint | None = None
    output_hash: Fingerprint | None = None
    source_hash: Fingerprint | None = None
    recipe_hash: Fingerprint | None = None


class ShardProgress(BaseModel):
    silo_id: str
    attempt_id: str
    processed_units: int = Field(..., ge=0)
    total_units: int = Field(..., ge=1)
    stage: str = Field(default="processing", max_length=64)


class CleaningReschedule(CleaningExecutionOptions):
    scheduled_at: str


class SchemaConsistency(BaseModel):
    """사일로 간 공통 스키마 지문 비교 결과

    consistent: 모든 샤드 지문이 같으면 True, 서로 다른 지문이 있으면 False,
    아직 지문을 보고하지 않은 샤드가 있고 불일치도 없으면 None(판정 대기).
    """

    job_id: str
    consistent: bool | None
    fingerprints: dict[str, str | None]
    groups: dict[str, list[str]]
    missing: list[str]


class AssignedShard(BaseModel):
    """사일로에 배정된 정제 샤드 — 사일로가 작업 번호 없이 자기 일을 찾는다"""

    job_id: str
    shard_index: int
    silo_id: str
    status: ShardStatus
    recipe_name: str
    recipe_version: str
    dataset_label: str
    job_status: JobStatus
    created_at: str
    generation: int = 0
    partitions: int = 4
    parallelism: int = 2
    timeout_seconds: int = 300
