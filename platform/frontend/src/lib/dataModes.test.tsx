import '@/test/currentSnapshotSsr'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'

beforeEach(() => { vi.resetModules(); vi.stubEnv('VITE_API_BASE', 'http://central') })
afterEach(() => { vi.useRealTimers(); vi.unstubAllGlobals(); vi.unstubAllEnvs() })

async function stores() {
  const { useSimulationStore: mode } = await import('@/store/useSimulationStore')
  const { useDataStore: data } = await import('@/store/useDataStore')
  const { useSiloStore: silos } = await import('@/store/useSiloStore')
  const { useModelStore: models } = await import('@/store/useModelStore')
  return { mode, data, silos, models }
}

function timerWindow() {
  vi.stubGlobal('window', { setTimeout: (...args: Parameters<typeof setTimeout>) => setTimeout(...args),
    clearTimeout, localStorage: { getItem: () => null, setItem: vi.fn() } })
}

test('저장값 없는 LIVE 첫 렌더에는 네 도메인의 데모 seed가 없다', async () => {
  const { mode, data, silos, models } = await stores()
  expect(mode.getState().mockEnabled).toBe(false)
  expect(mode.getState().nodes).toEqual([])
  expect(mode.getState().chartPoints).toEqual([])
  expect(data.getState().jobs).toEqual([])
  expect(data.getState().dataBySilo).toEqual({})
  expect(silos.getState().silos).toEqual([])
  expect(models.getState().models).toEqual([])
  expect(models.getState().packages).toEqual({})
})

test('기존 설정 키의 저장값은 첫 렌더와 다음 새로고침에 일관되게 반영된다', async () => {
  const values = new Map([['fed-mock-enabled', 'true']])
  vi.stubGlobal('window', { localStorage: { getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value) } })
  const first = await stores()
  expect(first.mode.getState().mockEnabled).toBe(true)
  expect(first.silos.getState().silos).toHaveLength(6)
  first.mode.getState().setMockEnabled(false)
  expect(values.get('fed-mock-enabled')).toBe('false')
  vi.resetModules()
  const reloaded = await stores()
  expect(reloaded.mode.getState().mockEnabled).toBe(false)
  expect(reloaded.silos.getState().silos).toEqual([])
  expect(reloaded.models.getState().models).toEqual([])
})

test('ON→OFF→ON/reset/새로고침의 초기 노드 표시값은 모두 같은 고정 입력이다', async () => {
  const values = new Map([['fed-mock-enabled', 'true']])
  vi.stubGlobal('window', { localStorage: { getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value) } })
  const { mode } = await stores()
  const expected = structuredClone(mode.getState().nodes)
  const { createInitialNodes } = await import('@/lib/nodeFactory')
  const random = vi.spyOn(Math, 'random').mockImplementation(() => { throw new Error('initial fixture must not use random') })
  try {
    expect(createInitialNodes()).toEqual(expected)
    mode.getState().setMockEnabled(false)
    mode.getState().setMockEnabled(true)
    expect(mode.getState().nodes).toEqual(expected)
    mode.setState({ nodes: mode.getState().nodes.map((n) => ({ ...n, size: 0, delay: 0, mult: 0, normalPct: 0, abnormalPct: 0 })) })
    mode.getState().reset()
    expect(mode.getState().nodes).toEqual(expected)
    vi.resetModules()
    expect((await stores()).mode.getState().nodes).toEqual(expected)
  } finally { random.mockRestore() }
})

test('DEMO의 8개 메뉴는 같은 모드의 입력을 표시하고 서버를 호출하지 않는다', async () => {
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const { mode } = await stores()
  mode.getState().setMockEnabled(true)
  const views = [
    [(await import('@/views/DashboardView')).DashboardView, '학습 구성 및 제어'],
    [(await import('@/views/NodesView')).NodesView, '로컬 데이터'],
    [(await import('@/views/SilosView')).SilosView, '등록 사일로'],
    [(await import('@/views/DataView')).DataView, '원본 레코드'],
    [(await import('@/views/ModelsView')).ModelsView, '프로젝트3'],
    [(await import('@/views/AnalyticsView')).AnalyticsView, '데이터 드리프트'],
    [(await import('@/views/VisualizationView')).VisualizationView, '사일로 × 라운드 참여 매트릭스'],
    [(await import('@/views/LogsView')).LogsView, '서버 데이터 사용을 껐습니다.'],
  ] as const
  for (const [View, label] of views) {
    const html = renderToStaticMarkup(<View />)
    expect(html).toContain(label)
    expect(html).not.toMatch(/목 데이터|시뮬레이션|예시|실서버|실데이터|VITE_/)
  }
  expect(fetch).not.toHaveBeenCalled()
})

test('OFF+API 미설정은 데모 폼·타이머 실행으로 fallback하지 않는다', async () => {
  vi.stubEnv('VITE_API_BASE', '')
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const { data, models } = await stores()
  const { JobScheduler } = await import('@/components/data/JobScheduler')
  const { NewModelForm } = await import('@/components/models/NewModelForm')
  const { DataSourceStatus } = await import('@/components/layout/DataSourceStatus')
  expect(renderToStaticMarkup(<DataSourceStatus />)).toContain('서버 연결 설정이 필요합니다.')
  expect(renderToStaticMarkup(<JobScheduler />)).not.toContain('서버 연결 설정이 필요합니다.')
  expect(renderToStaticMarkup(<NewModelForm defaultProject="fixture" onClose={() => {}} />)).not.toContain('서버 연결 설정이 필요합니다.')
  data.getState().addJob({ name: '가짜 실행 금지', schedule: '*', dependsOn: [] })
  models.getState().addModel({ project: 'fake', version: '1.0.0', algorithm: 'fedavg', accuracy: 99, rounds: 1 })
  expect(data.getState().jobs).toEqual([])
  expect(models.getState().models).toEqual([])
  expect(fetch).not.toHaveBeenCalled()
})

test('DEMO 쓰기 격리는 폼 조건뿐 아니라 store와 최종 API 호출까지 적용된다', async () => {
  const fetch = vi.fn()
  vi.stubGlobal('fetch', fetch)
  const { mode, data, silos, models } = await stores()
  mode.getState().setMockEnabled(true)
  const { apiMutation } = await import('@/api/client')
  for (const method of ['POST', 'PUT', 'DELETE'] as const) await expect(apiMutation(method, '/api/models')).rejects.toThrow('서버 데이터 사용을 켠 뒤 다시 시도하세요.')
  expect(await data.getState().createLiveJob()).toBe(false)
  expect(await data.getState().rescheduleLiveJob('actual', '2026-10-20T00:00:00Z')).toBe(false)
  expect(await silos.getState().saveGroup({ group_id: 'actual', description: '', member_node_ids: [], aggregator_node_id: null }, false)).toBe(false)
  expect(await silos.getState().deleteGroup('actual')).toBe(false)
  expect(await models.getState().createLiveModel()).toBe(false)
  expect(fetch).not.toHaveBeenCalled()
})

test('이전 DEMO 타이머는 OFF 또는 다시 ON한 같은 작업 ID에도 쓸 수 없다', async () => {
  vi.useFakeTimers()
  timerWindow()
  const { mode, data, models } = await stores()
  const { JOB_STEP_MS, DEPLOY_TIMINGS } = await import('@/constants/simulation')
  mode.getState().setMockEnabled(true)
  const old = models.getState().models[0]
  data.getState().runJob('job-cleanse')
  models.getState().buildPackage(old.id, 'demo-runtime')
  models.getState().createDeployment({ modelId: old.id, strategy: 'realtime', targetSiloIds: [] })
  vi.advanceTimersByTime(1)
  mode.getState().setMockEnabled(false)
  mode.getState().setMockEnabled(true)
  data.getState().runJob('job-cleanse')
  vi.advanceTimersByTime(JOB_STEP_MS - 1)
  expect(data.getState().jobs.find((j) => j.id === 'job-cleanse')?.state).toBe('running')
  expect(models.getState().deployments).toEqual([])
  vi.advanceTimersByTime(1 + DEPLOY_TIMINGS.packageBuildMs + DEPLOY_TIMINGS.deployStepMs * 2)
  expect(models.getState().packages[old.id]).toBeUndefined()
  expect(models.getState().deployments).toEqual([])
  mode.getState().setMockEnabled(false)
  vi.runAllTimers()
  expect(data.getState().dataBySilo).toEqual({})
  expect(models.getState().packages).toEqual({})
})

const serverModel = { name: 'demo-like-name-returned-by-server', version: '1.0.0', framework: 'pytorch',
  weights_path: '/server/legacy.pt', metadata: {}, created_at: '2026-10-20T00:00:00Z' }
const registration = { silo_id: 'silo-01', label: '실서버 기관', base_url: 'tcp://silo-01:2375', collect_interval_seconds: 15 }
function response(url: string) {
  const value = url.endsWith('/api/models') ? [serverModel] : url.endsWith('/api/silos') ? [registration]
    : url.includes('/metrics?') ? { items: [], total: 0 } : []
  return new Response(JSON.stringify(value))
}

test('OFF→ON→OFF 이전 응답은 폐기하고 새 서버 응답은 이름과 무관하게 보존한다', async () => {
  let release!: () => void
  const wait = new Promise<void>((done) => { release = done })
  vi.stubGlobal('fetch', vi.fn(async (url: string) => { await wait; return response(url) }))
  const { mode, models, silos } = await stores()
  const { pollLiveData } = await import('@/hooks/useLivePolling')
  const pending = pollLiveData()
  mode.getState().setMockEnabled(true)
  models.getState().setProjectFilter('프로젝트3')
  mode.getState().setMockEnabled(false)
  release()
  await pending
  expect(models.getState().models).toEqual([])
  expect(silos.getState().silos).toEqual([])
  await pollLiveData()
  expect(models.getState().models.map((m) => m.project)).toEqual([serverModel.name])
  expect(models.getState().projectFilter).toBe('all')
  expect(models.getState().models[0].accuracy).toBeNull()
  const { ModelRegistry } = await import('@/components/models/ModelRegistry')
  const actual = renderToStaticMarkup(<ModelRegistry />)
  expect(actual).toContain(serverModel.name)
  expect(actual).toContain('미수집')
  expect(silos.getState().silos[0].serverId).toBe('silo-01')
  expect(silos.getState().silos[0].cpu).toBeNull()
})

test('늦은 history/완료결과 조회는 모드 왕복 뒤 이전 선택 값을 복구하지 않는다', async () => {
  let release!: () => void
  const wait = new Promise<void>((done) => { release = done })
  vi.stubGlobal('fetch', vi.fn(async (url: string) => { await wait; return new Response(JSON.stringify(url.includes('/resources/samples/') ? { items: [{ cpu_pct: 99 }] } : [])) }))
  const { mode, silos, models } = await stores()
  const history = silos.getState().loadHistory('silo-1')
  const catalog = models.getState().loadLiveModelResults()
  mode.getState().setMockEnabled(true)
  mode.getState().setMockEnabled(false)
  release()
  await Promise.all([history, catalog])
  expect(silos.getState().histories).toEqual({})
  expect(models.getState().liveModelResults).toEqual([])
})

test('API503·빈 응답은 fixture를 만들지 않고 다른 API의 실서버 기록을 유지한다', async () => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => url.endsWith('/api/packaging')
    ? new Response('', { status: 503 }) : response(url)))
  const { mode, models, silos, data } = await stores()
  const { pollLiveData } = await import('@/hooks/useLivePolling')
  await pollLiveData()
  expect(mode.getState().liveStatus).toBe('error')
  const { DataSourceStatus } = await import('@/components/layout/DataSourceStatus')
  expect(renderToStaticMarkup(<DataSourceStatus />)).toContain('서버 데이터를 갱신하지 못했습니다. 연결 상태를 확인하세요.')
  expect(models.getState().models[0].project).toBe(serverModel.name)
  expect(silos.getState().silos[0].name).toBe('사일로1')
  expect(data.getState().jobs).toEqual([])
  vi.stubGlobal('fetch', vi.fn(async (url: string) => new Response(JSON.stringify(url.includes('/metrics?') ? { items: [], total: 0 } : []))))
  await pollLiveData()
  expect(mode.getState().liveStatus).toBe('empty')
  expect(renderToStaticMarkup(<DataSourceStatus />)).toContain('사일로를 등록하고 정제·학습 작업을 실행하세요.')
  expect(models.getState().models).toEqual([])
  expect(silos.getState().silos).toEqual([])
  expect(data.getState().dataBySilo).toEqual({})
})

test.each(['accuracy', 'throughput_rps', 'latency_ms'])('다른 목록이 비어도 실제 %s 지표가 있으면 ready다', async (metric) => {
  vi.stubGlobal('fetch', vi.fn(async (url: string) => new Response(JSON.stringify(url.includes('/metrics?')
    ? { items: url.includes(`metric=${metric}&`) ? [{ metric, value: metric === 'accuracy' ? .87 : 45,
      timestamp: '2026-10-20T00:00:00Z', silo_id: 'actual-silo' }] : [], total: 1 } : []))))
  const { mode, models, silos } = await stores()
  const { pollLiveData } = await import('@/hooks/useLivePolling')
  await pollLiveData()
  expect(mode.getState().liveStatus).toBe('ready')
  expect(models.getState().models).toEqual([])
  expect(silos.getState().silos).toEqual([])
  if (metric === 'accuracy') expect(mode.getState().chartPoints[0].accuracy).toBe(87)
  else expect(mode.getState().monitorPoints).toEqual([{ round: 0,
    throughput: metric === 'throughput_rps' ? 45 : null, latency: metric === 'latency_ms' ? 45 : null, drift: 0 }])
  const { DataSourceStatus } = await import('@/components/layout/DataSourceStatus')
  expect(renderToStaticMarkup(<DataSourceStatus />)).not.toContain('실제 데이터가 없습니다')
})

test('머리말과 사이드바는 최근 학습 측정 및 실제 조회 상태를 반영한다', async () => {
  const { mode } = await stores()
  const { GlobalHeader } = await import('@/components/layout/GlobalHeader')
  const { Sidebar } = await import('@/components/layout/Sidebar')
  expect(renderToStaticMarkup(<GlobalHeader />)).toContain('최근 학습 데이터 정확도</span><span class="val text-cyan">-')
  mode.getState().applyLiveSnapshot({ trainingAccuracy: 0 })
  expect(renderToStaticMarkup(<GlobalHeader />)).toContain('0.00%')
  for (const [state, text] of [['loading', '조회 중'], ['empty', '조회 완료'], ['ready', '조회 완료'], ['error', '조회 실패']] as const) {
    mode.getState().setLiveStatus(state)
    expect(renderToStaticMarkup(<Sidebar />)).toContain(text)
  }
})

test('사일로 그룹은 설명이나 공통 이름으로 보이고 로그 태그는 한국어로 보인다', async () => {
  const { mode, silos } = await stores()
  const { SiloGroups } = await import('@/components/silos/SiloGroups')
  const { LogConsole } = await import('@/components/logs/LogConsole')
  silos.setState({ groups: [
    { group_id: 'opaque-empty', description: '', member_node_ids: [], aggregator_node_id: null },
    { group_id: 'opaque-named', description: '학생건강', member_node_ids: [], aggregator_node_id: null },
  ] })
  const html = renderToStaticMarkup(<SiloGroups />)
  expect(html).toContain('class="silo-group-name">사일로 그룹')
  expect(html).toContain('class="silo-group-name">학생건강')
  expect(html).not.toContain('opaque-')
  mode.getState().log('error', '요청을 확인하세요')
  expect(renderToStaticMarkup(<LogConsole />)).toContain('[오류]')
})
