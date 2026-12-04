import type { ServingGate, ServingGateDraft } from '@/types/simulation'

export const SERVING_INPUT_HINT = '입력값을 대괄호로 묶어 입력하세요'

const promotionReasons = new Map<string, string>([
  ['명시적인 비교 gate가 없습니다', '승격 기준을 설정하세요'],
  ['활성 shadow 비교 경로가 없습니다', '그림자 모델을 연결하세요'],
  ['활성 shadow가 없습니다', '그림자 모델을 연결하세요'],
  ['같은 요청의 유효 비교 N이 부족합니다', '동일 요청의 비교 표본이 부족합니다'],
  ['최근 유효 비교가 없습니다', '최근 요청으로 두 모델을 비교하세요'],
  ['실제 예측 차이 기준을 충족하지 않습니다', '평균 절대 예측 차이 기준 미충족'],
  ['진행/중단 또는 비교 형식 오류가 있습니다', '진행 중이거나 중단된 요청과 비교 결과를 확인하세요'],
  ['primary 실제 오류율 기준을 충족하지 않습니다', '주 모델 오류율 기준 미충족'],
  ['shadow 실제 오류율 기준을 충족하지 않습니다', '그림자 모델 오류율 기준 미충족'],
  ['실측 지연 비율 기준을 충족하지 않습니다', '그림자 모델의 처리시간 비율을 확인하세요'],
  ['비교/경로 상태가 변경됐습니다', '요청 경로 상태를 다시 확인하세요'],
])

export function promotionReasonLabels(reasons: string[]): string[] {
  const fallback = '승격 기준과 요청 경로 상태를 확인하세요'
  const labels = reasons.flatMap((reason) => reason.split(';'))
    .map((reason) => promotionReasons.get(reason.trim()) ?? fallback)
  return labels.length ? [...new Set(labels)] : [fallback]
}

export function comparisonGate(draft: ServingGateDraft): ServingGate {
  const required = ['min_pairs', 'window_seconds', 'max_age_seconds', 'max_error_rate', 'max_mean_abs_difference'] as const
  if (required.some((key) => !draft[key].trim() || !Number.isFinite(Number(draft[key])))) {
    throw new Error('최소 동일 요청 수와 비교 구간, 관측 유효시간, 오류율, 예측 차이 기준을 입력하세요')
  }
  const gate: ServingGate = { min_pairs: Number(draft.min_pairs), window_seconds: Number(draft.window_seconds),
    max_age_seconds: Number(draft.max_age_seconds), max_error_rate: Number(draft.max_error_rate),
    max_mean_abs_difference: Number(draft.max_mean_abs_difference),
    max_latency_ratio: draft.max_latency_ratio.trim() ? Number(draft.max_latency_ratio) : null }
  if (!Number.isInteger(gate.min_pairs) || gate.min_pairs < 1
      || !Number.isInteger(gate.window_seconds) || gate.window_seconds < 1 || gate.window_seconds > 86400
      || !Number.isInteger(gate.max_age_seconds) || gate.max_age_seconds < 1 || gate.max_age_seconds > 86400
      || gate.max_error_rate < 0 || gate.max_error_rate > 1 || gate.max_mean_abs_difference < 0
      || (gate.max_latency_ratio !== null && (!Number.isFinite(gate.max_latency_ratio) || gate.max_latency_ratio <= 0))) {
    throw new Error('요청 수와 시간은 양의 정수로 입력하고 오류율과 예측 차이의 범위를 확인하세요')
  }
  return gate
}

export function servingInputs(text: string): unknown[] {
  let value: unknown
  try { value = JSON.parse(text) } catch { throw new Error(SERVING_INPUT_HINT) }
  if (!Array.isArray(value) || !value.length) throw new Error(SERVING_INPUT_HINT)
  return value
}
