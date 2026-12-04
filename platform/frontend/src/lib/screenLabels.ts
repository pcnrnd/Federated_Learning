/**
 * 화면에 보이는 상태·라운드 이름. 해시·내부 ID 대신 사람이 읽는 말을 쓴다(D57, 영상 촬영 전 규칙).
 * 라운드 ID(uuid)는 화면에 두지 않고, 이전 라운드 사슬을 따라 "N라운드"로 센다.
 */
import type { TrainingJobApi, TrainingRoundSummary } from '@/api/client'
import type { CleaningJobStatus } from '@/types/simulation'

export const CLEANING_STATUS_LABEL: Record<CleaningJobStatus, string> = {
  pending: '대기',
  running: '진행중',
  completed: '완료',
  partial: '부분 실패',
  failed: '실패',
}

export const TRAINING_JOB_STATUS_LABEL: Record<TrainingJobApi['status'], string> = {
  active: '진행중',
  paused: '일시정지',
  completed: '완료',
  cancelled: '취소',
  failed: '실패',
}

export const ROUND_STATUS_LABEL: Record<TrainingRoundSummary['status'], string> = {
  open: '학습 중',
  aggregating: '집계 중',
  completed: '완료',
  failed: '실패',
}

export const SHARD_STATUS_LABEL: Record<string, string> = {
  pending: '대기',
  running: '정제중',
  retry_wait: '재시도 대기',
  completed: '정제 완료',
  failed: '실패',
}

type RoundLink = Pick<TrainingRoundSummary, 'round_id' | 'parent_round_id'>

/** 라운드마다 사슬 안 순번(1부터). 이전 라운드가 목록에 없으면 그 라운드부터 1이다. */
export function roundNumbers(rounds: readonly RoundLink[]): Map<string, number> {
  const byId = new Map(rounds.map((round) => [round.round_id, round]))
  const numbers = new Map<string, number>()
  const numberOf = (round: RoundLink, seen: Set<string>): number => {
    const known = numbers.get(round.round_id)
    if (known !== undefined) return known
    const parent = round.parent_round_id ? byId.get(round.parent_round_id) : undefined
    const n = parent && !seen.has(parent.round_id) ? numberOf(parent, new Set(seen).add(round.round_id)) + 1 : 1
    numbers.set(round.round_id, n)
    return n
  }
  for (const round of rounds) numberOf(round, new Set())
  return numbers
}

/** "모델 버전 · N라운드" */
export function roundName(round: TrainingRoundSummary, numbers: ReadonlyMap<string, number>): string {
  const model = [round.model_name, round.version].filter(Boolean).join(' ')
  const ordinal = `${numbers.get(round.round_id) ?? 1}라운드`
  return model ? `${model} · ${ordinal}` : ordinal
}

/** 결과 종류 꼬리말. XGBoost는 나무 수(parameter_dim)까지 보인다. */
export function resultKind(round: TrainingRoundSummary): string {
  return round.result?.format === 'xgb-bagging-v1' ? ` · XGBoost · 나무 ${round.result.parameter_dim}개` : ''
}

/** 이 라운드가 무엇에서 시작했는지. 첫 라운드는 입력한 초기값, 그다음은 직전 라운드 결과. */
export function roundStart(round: TrainingRoundSummary, numbers: ReadonlyMap<string, number>): string {
  if (!round.base_checksum) return '기존 학습 경로'
  if (!round.parent_round_id) return '입력한 초기값'
  const n = numbers.get(round.round_id) ?? 1
  return n > 1 ? `${n - 1}라운드 결과` : '이전 라운드 결과'
}
