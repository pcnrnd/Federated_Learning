import { isLiveConfigured } from '@/api/client'

export type UiDataMode = 'demo' | 'live' | 'unconfigured'

export function resolveUiDataMode(mockEnabled: boolean): UiDataMode {
  if (mockEnabled) return 'demo'
  return isLiveConfigured() ? 'live' : 'unconfigured'
}

export const LIVE_SIMULATION_RESET_REASON =
  '학습 작업을 선택한 뒤 ‘선택 작업 취소’를 누르세요.'

export const LIVE_CRON_FIELD_REASON =
  '‘고급 · 정제 예약’에서 최초 실행 시각과 반복 주기를 정하세요.'

export const SERVER_DATA_OFF_HINT = '설정에서 서버 데이터 사용을 켜세요.'

export const LIVE_JOB_SELECT_REASON = '일시정지·재개·취소할 학습 작업을 먼저 선택하세요.'

export const LIVE_TERMINAL_JOB_REASON =
  '종료된 작업에는 일시정지·재개·취소·새 시작을 적용할 수 없습니다. 선택을 해제한 뒤 새 작업을 등록하세요.'
