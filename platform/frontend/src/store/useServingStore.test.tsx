import '@/test/currentSnapshotSsr'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import type { ServingComparison, ServingEvent, ServingRoute, ServingShadow } from '@/types/simulation'
import { useSimulationStore } from './useSimulationStore'
import { useServingStore as store } from './useServingStore'
import { shortLocalTime } from '@/api/mappers'
import { ServingRoutesPanel } from '@/components/models/ServingRoutesPanel'

const { get, mutation } = vi.hoisted(() => ({ get: vi.fn(), mutation: vi.fn() }))
vi.mock('@/api/client', () => ({ apiGet: get, apiMutation: mutation, apiPost: vi.fn(), isLiveConfigured: () => true }))

const route: ServingRoute = { route_id: 'actual-route', primary_deployment_id: 'real-primary', shadow_deployment_id: 'real-shadow',
  previous_deployment_id: null, shadow_id: 'shadow-id', status: 'active', generation: 2, mirror_pct: 100,
  comparison_gate: null, comparison_started_at: null, created_at: 'today', changed_at: 'today',
  cleanup_deployment_ids: [], cleanup_pending: false, error: null }
const comparison: ServingComparison = { route_id: route.route_id, generation: 2, window_start: '2026-12-01T01:30:00Z',
  window_end: '2026-12-01T01:31:00Z', window_seconds: 60, request_count: 2, pending: 0, interrupted: 0, pairs: 1,
  difference_count: 1, mean_abs_difference: 2, latest_pair_at: 'observed-pair', roles: {
    primary: { requests: 2, successes: 2, errors: 0, interrupted: 0, measured_requests: 2, mean_latency_ms: 12, throughput_rps: .1 },
    shadow: { requests: 2, successes: 1, errors: 1, interrupted: 0, measured_requests: 1, mean_latency_ms: 15, throughput_rps: .1 },
  }, paired_roles: {}, gate_ready: false, gate_reasons: ['명시적인 비교 gate가 없습니다', '같은 요청의 유효 비교 N이 부족합니다', 'shadow 실제 오류율 기준을 충족하지 않습니다'], gate: null }
function snapshot() {
  get.mockImplementation(async (path: string) => path === '/api/serving-routes' ? [route]
    : path.endsWith('/comparison') ? comparison : [])
}
function deferred<T>() { let resolve!: (value: T) => void; const promise = new Promise<T>((done) => { resolve = done }); return { promise, resolve } }

beforeEach(() => { vi.clearAllMocks(); useSimulationStore.setState({ mockEnabled: false }); store.getState().clear(); snapshot() })
afterEach(() => { vi.restoreAllMocks() })

test('늦은 poll은 경로 선택/새 snapshot을 덮어쓰지 않고 실패는 관측과 오류를 보존한다', async () => {
  const late = deferred<ServingRoute[]>()
  get.mockImplementation((path: string) => path === '/api/serving-routes' ? late.promise : Promise.resolve([]))
  const old = store.getState().poll()
  store.getState().clear()
  snapshot()
  expect(await store.getState().poll()).toBe(true)
  late.resolve([{ ...route, route_id: 'obsolete' }]); await old
  expect(store.getState().selected).toBe('actual-route')
  get.mockRejectedValue(new Error('HTTP 503'))
  expect(await store.getState().poll()).toBe(false)
  expect(store.getState()).toMatchObject({ routes: [route], comparison, error: '요청 경로를 다시 조회하세요' })
})

test('요청은 실제 route에 전송하고 state/log에는 입력과 예측을 보관하지 않는다', async () => {
  await store.getState().poll()
  mutation.mockResolvedValue({ request_id: 'a'.repeat(32), deployment_id: 'real-primary', version: '1.0.0',
    input_count: 1, predictions: ['private-prediction'] })
  expect(await store.getState().predict([['private-feature']])).toBe(true)
  expect(mutation).toHaveBeenCalledWith('POST', '/api/serving-routes/actual-route/predict', {
    inputs: [['private-feature']], request_id: expect.stringMatching(/^[a-f0-9]{32}$/),
  })
  const serialized = JSON.stringify(store.getState())
  expect(serialized).not.toContain('private-feature')
  expect(serialized).not.toContain('private-prediction')
  expect(store.getState().lastResponse?.deployment_id).toBe('real-primary')
  const html = renderToStaticMarkup(<ServingRoutesPanel />)
  expect(html).toContain('응답 버전 1.0.0 · 입력 1건')
  expect(html).not.toContain('a'.repeat(32))
  expect(html).not.toContain('/api/serving-routes/actual-route/predict')
})

test('요청 이력은 역할별 결과와 시간을 보이고 내부 ID·오류 코드·영문 상태는 숨긴다', async () => {
  await store.getState().poll()
  const base: ServingEvent = { request_id: 'private-request', route_id: route.route_id, generation: 2,
    started_at: comparison.window_start, completed_at: comparison.window_end, status: 'completed',
    input_count: 1, paired: false, mean_abs_difference: null, comparison_error: 'InternalComparisonError', roles: {} }
  const result = { deployment_id: 'private-deployment', model_name: 'test', version: '1', node_id: null,
    image_id: null, status: 'ok' as const, duration_ms: 4, error_code: null }
  const history: ServingShadow = { shadow_id: 'private-shadow', route_id: route.route_id,
    shadow_deployment_id: 'private-deployment', shadow_version: '1.2', status: 'failed', cleanup_pending: false, error: 'UnhealthyDeployment' }
  store.setState({ routes: [{ ...route, error: 'InternalRouteError' }],
    comparison: { ...comparison, gate_ready: true, gate_reasons: [] },
    events: [{ ...base, roles: { primary: result, shadow: { ...result, status: 'error', duration_ms: null, error_code: 'UnhealthyDeployment' } } },
      { ...base, request_id: 'private-pending', status: 'pending' },
      { ...base, request_id: 'private-interrupted', status: 'interrupted' }],
    shadows: [history, { ...history, shadow_id: 'private-cleanup', status: 'initializing', cleanup_pending: true }] })
  const html = renderToStaticMarkup(<ServingRoutesPanel />)
  const visible = html.replace(/<[^>]*>/g, '')
  for (const label of ['승격 기준 충족', '기동 실패', '기동 중', '동일 기동 재시도', '그림자 정리 재시도', '남은 실행을 정리하세요',
    '시각모델 역할결과처리시간', '주 모델성공4.000 ms', '그림자오류미측정', '미확인진행 중미측정', '미확인중단미측정']) {
    expect(visible).toContain(label)
  }
  expect(html).toContain('class="dep-state-badge dep-state-done">승격 기준 충족')
  expect(visible).not.toMatch(/private-|UnhealthyDeployment|InternalRouteError|InternalComparisonError|primary|shadow|initializing|failed|pending|interrupted|completed|error|\bok\b|gate/)
})

test('모드 off/on 이후 늦은 mutation은 이전 실제 결과/오류/pending을 되살리지 않는다', async () => {
  await store.getState().poll()
  const late = deferred<Record<string, unknown>>()
  mutation.mockReturnValue(late.promise)
  const request = store.getState().action('promote')
  useSimulationStore.setState({ mockEnabled: true })
  useSimulationStore.setState({ mockEnabled: false })
  late.resolve({ status: 'promoted' })
  expect(await request).toBe(false)
  expect(store.getState()).toMatchObject({ routes: [], pending: false, error: null, lastResponse: null })
})

test('승격 응답을 받지 못하면 연결 재시도를 안내한다', async () => {
  await store.getState().poll()
  mutation.mockRejectedValue(new TypeError('Failed to fetch'))
  expect(await store.getState().action('promote')).toBe(false)
  expect(store.getState().error).toBe('연결 상태를 확인한 뒤 다시 시도하세요')
  expect(renderToStaticMarkup(<ServingRoutesPanel />)).toContain('role="alert" class="text-red">연결 상태를 확인한 뒤 다시 시도하세요')
})

test('빈 이력의 전송 안내는 열린 경로에만 표시하고 종료된 경로의 기존 이력은 유지한다', async () => {
  await store.getState().poll()
  expect(renderToStaticMarkup(<ServingRoutesPanel />)).toContain('요청을 전송하세요.')
  store.setState({ routes: [{ ...route, status: 'closed' }] })
  expect(renderToStaticMarkup(<ServingRoutesPanel />)).not.toContain('요청을 전송하세요.')
  store.setState({ events: [{ request_id: 'internal', route_id: route.route_id, generation: 1,
    started_at: comparison.window_start, completed_at: null, status: 'interrupted', input_count: 1,
    paired: false, mean_abs_difference: null, comparison_error: null, roles: {} }] })
  const html = renderToStaticMarkup(<ServingRoutesPanel />)
  expect(html).toContain('<summary class="drift-settings-header"><span class="drift-settings-title">요청 이력</span>')
  expect(html).toContain('<div class="drift-settings-body"><div class="model-table-wrapper"><table class="model-table" aria-label="요청 이력">')
  expect(html).toContain('<td>중단</td>')
})

test('승격 거부와 비교 결과는 한글 사유를 표시하고 측정값과 단위를 보존한다', async () => {
  await store.getState().poll()
  mutation.mockRejectedValue(Object.assign(new Error('primary 실제 오류율 기준을 충족하지 않습니다; unknown gate PRIVATE_KEY'), { status: 409 }))
  expect(await store.getState().action('promote')).toBe(false)
  expect(store.getState().routes[0].primary_deployment_id).toBe('real-primary')
  const html = renderToStaticMarkup(<ServingRoutesPanel />)
  for (const value of [shortLocalTime(comparison.window_start), shortLocalTime(comparison.window_end), '주 모델 오류율 기준 미충족', '승격 기준과 요청 경로 상태를 확인하세요',
    '승격 기준을 설정하세요', '동일 요청의 비교 표본이 부족합니다', '그림자 모델 오류율 기준 미충족',
    '12.000 ms', '0.100 요청/초', '최소 동일 요청 수', '배포 정보 없음',
    '<dt>동일 요청 비교 수</dt><dd>1</dd>', '<dt>평균 절대 예측 차이</dt><dd>2.000</dd>',
    '<td>주 모델</td><td>2</td><td>2</td><td>0</td>', '<td>그림자</td><td>2</td><td>1</td><td>1</td>']) {
    expect(html).toContain(value)
  }
  expect(html).toContain('<li class="deploy-item">승격 기준을 설정하세요</li><li class="deploy-item">동일 요청의 비교 표본이 부족합니다</li>')
  expect(html).toContain('<li class="deploy-item">주 모델 오류율 기준 미충족</li><li class="deploy-item">승격 기준과 요청 경로 상태를 확인하세요</li>')
  expect(html).not.toContain('real-primary')
  expect(html).not.toContain('real-shadow')
  expect(html.replace(/<[^>]*>/g, '')).not.toMatch(/gate|primary|shadow|PRIVATE_KEY|미측정 ms|지연 \(ms\)/)
})
