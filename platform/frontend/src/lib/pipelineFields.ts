/** LiveCleaningScheduler / UnifiedPipelineForm 공통 정제 필드 정의.
 * recipe-name·recipe-version은 글자 칸이 아니라 등록된 규칙 목록에서 고른다.
 */
export const CLEANING_FORM_FIELDS = [
  ["job_id", "작업 이름", "text"],
  ["recipe_name", "규칙 이름", "recipe-name"],
  ["recipe_version", "규칙 버전", "recipe-version"],
  ["dataset_label", "로컬 데이터셋", "text"],
  ["scheduled_at", "최초 실행 시각", "datetime-local"],
  ["interval_seconds", "반복 주기", "number"],
  ["max_occurrences", "최대 회차", "number"],
  ["depends_on", "선행 정제 작업 이름", "text"],
  ["max_attempts", "최대 시도 수", "number"],
  ["retry_backoff_seconds", "재시도 대기", "number"],
  ["timeout_seconds", "시도 시간 한도", "number"],
  ["partitions", "내부 분할 수", "number"],
  ["parallelism", "내부 동시 실행 한도", "number"],
] as const

export const CLEANING_FIELD_HINTS: Record<string, string> = {
  scheduled_at: '비워 두면 즉시 실행합니다.',
  interval_seconds: '비워 두면 한 번 실행합니다.',
  max_occurrences: '비워 두면 계속 실행합니다.',
  depends_on: '쉼표로 구분하세요.',
}

export const TRAINING_FORM_FIELDS = [
  ["job_id", "학습 작업 이름"],
  ["model_name", "등록 모델 이름"],
  ["version", "등록 모델 버전"],
  ["features", "특징 순서"],
  ["target", "타깃 열"],
  ["initial", "최초 파라미터"],
  ["l2", "Ridge 정규화"],
  ["step_size", "학습률"],
  ["steps", "로컬 업데이트 횟수"],
  ["max_rounds", "연속 라운드 수"],
  ["min_contributions", "중앙 대표 정족수"],
] as const

export function trainingFieldHint(key: string): string | undefined {
  if (key === 'features') return '특징을 학습 순서대로 쉼표로 구분하세요.'
  if (key === 'initial') return '특징 순서대로 초기값을 입력하고 마지막에 편향을 넣으세요. 값은 쉼표로 구분하세요.'
}

export const initialTrainingDraftRecord = (): Record<string, string> => ({
  job_id: "",
  model_name: "",
  version: "",
  group_id: "",
  cleaning_job_id: "",
  features: "",
  target: "",
  initial: "",
  l2: "0.001",
  step_size: "0.0001",
  steps: "1",
  max_rounds: "2",
  min_contributions: "1",
})

export const MAIN_MODEL_FIELD_IDS = [
  "new-model-project",
  "new-model-version",
  "new-model-algorithm",
  "new-model-accuracy",
  "new-model-rounds",
  "new-model-note",
  "live-model-source",
  "live-model-round",
  "live-model-name",
  "live-model-weights",
] as const

export const MAIN_PIPELINE_FIELD_IDS = [
  "new-job-name",
  "new-job-schedule",
  "new-job-target",
  "pipe-cleaning-advanced",
  "pipe-training-advanced",
] as const

export const PIPE_CLEANING_FIELD_IDS = CLEANING_FORM_FIELDS.map(([key]) => `pipe-cleaning-${key}`)

export const PIPE_TRAINING_FIELD_IDS = TRAINING_FORM_FIELDS.map(([key]) => `pipe-training-${key}`)

export const CONTROL_TRAINING_FIELD_IDS = TRAINING_FORM_FIELDS.map(([key]) => `control-training-${key}`)

export const CONTROL_CLEANING_FIELD_IDS = CLEANING_FORM_FIELDS.map(([key]) => `control-cleaning-${key}`)

export const CONTROL_LIVE_JOB_FIELD_IDS = [
  'control-live-training-job',
  'control-live-training-summary',
  'control-live-training-cancel',
] as const

export const LIVE_DRIFT_POLICY_FIELD_IDS = [
  "live-drift-warning",
  "live-drift-critical",
  "live-drift-minimum",
  "live-drift-maxAge",
] as const
