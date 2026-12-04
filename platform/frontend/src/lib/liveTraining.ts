export const SOLVER_OPTIONS = [['ridge', '릿지 회귀'], ['xgboost', 'XGBoost']] as const

// 릿지에만 쓰는 칸 — XGBoost를 고르면 숨긴다
export const RIDGE_ONLY_FIELDS: ReadonlySet<string> = new Set(['initial', 'l2', 'step_size', 'steps'])

export const XGB_FORM_FIELDS = [
  ['num_class', '분류 클래스 수'], ['max_depth', '나무 최대 깊이'], ['eta', '학습률'],
  ['local_rounds', '라운드마다 사일로 학습 횟수'],
] as const

export const XGB_DEFAULTS: Record<string, string> = { num_class: '4', max_depth: '4', eta: '0.3', local_rounds: '2' }

function jobFields(draft: Record<string, string>) {
  return { job_id: draft.job_id, model_name: draft.model_name, version: draft.version,
    group_id: draft.group_id, cleaning_job_id: draft.cleaning_job_id, schedule_kind: 'chain',
    max_rounds: Number(draft.max_rounds), min_contributions: Number(draft.min_contributions) }
}

function xgbTrainingRequest(draft: Record<string, string>) {
  const features = draft.features.split(',').map((value) => value.trim()).filter(Boolean)
  const value = (key: string) => Number(draft[key] ?? XGB_DEFAULTS[key])
  const settings = { num_class: value('num_class'), max_depth: value('max_depth'), eta: value('eta'),
    local_rounds: value('local_rounds') }
  const whole = (n: number, low: number, high: number) => Number.isInteger(n) && n >= low && n <= high
  if (!features.length || new Set(features).size !== features.length || features.includes(draft.target)) {
    throw new Error('특징/타깃과 학습 설정의 범위를 확인하세요')
  }
  if (!whole(settings.num_class, 2, 100) || !whole(settings.max_depth, 1, 16)
      || !whole(settings.local_rounds, 1, 50) || !(settings.eta > 0 && settings.eta <= 1)) {
    throw new Error('클래스 수·나무 깊이·학습률·학습 횟수의 범위를 확인하세요')
  }
  return { ...jobFields(draft), engine: 'flower',
    learning: { solver: 'xgboost_v1', features, target: draft.target, ...settings } }
}

export function liveTrainingRequest(draft: Record<string, string>) {
  if (!draft.version?.trim()) throw new Error('등록 모델 버전을 입력하세요')
  if (!draft.target?.trim()) throw new Error('타깃 열을 입력하세요')
  if (draft.solver === 'xgboost') return xgbTrainingRequest(draft)
  const features = draft.features.split(',').map((value) => value.trim()).filter(Boolean)
  if (draft.initial.split(',').some((value) => !value.trim())) throw new Error('빈 초기 파라미터는 사용할 수 없습니다')
  const initial = draft.initial.split(',').map((value) => Number(value.trim()))
  const settings = { l2: Number(draft.l2), step_size: Number(draft.step_size), steps: Number(draft.steps) }
  if (features.length + 1 !== initial.length || [...initial, ...Object.values(settings)].some((n) => !Number.isFinite(n))) {
    throw new Error('특징 수+편향과 같은 개수의 유한한 초기값 및 학습 설정이 필요합니다')
  }
  if (!features.length || new Set(features).size !== features.length || features.includes(draft.target)
      || settings.l2 < 0 || settings.step_size <= 0 || !Number.isInteger(settings.steps) || settings.steps < 1) {
    throw new Error('특징/타깃과 학습 설정의 범위를 확인하세요')
  }
  return { ...jobFields(draft),
    learning: { solver: 'ridge_gradient_v1', features, target: draft.target,
      initial_parameters: initial, ...settings } }
}
