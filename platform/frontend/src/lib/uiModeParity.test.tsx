import '@/test/currentSnapshotSsr'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import {
  CONTROL_CLEANING_FIELD_IDS,
  CONTROL_LIVE_JOB_FIELD_IDS,
  CONTROL_TRAINING_FIELD_IDS,
  LIVE_DRIFT_POLICY_FIELD_IDS,
  MAIN_MODEL_FIELD_IDS,
  MAIN_PIPELINE_FIELD_IDS,
  PIPE_CLEANING_FIELD_IDS,
  PIPE_TRAINING_FIELD_IDS,
} from '@/lib/pipelineFields'
import { LIVE_JOB_SELECT_REASON } from '@/lib/uiMode'
import { trainingJobActionPath } from '@/lib/trainingJobPaths'
import type { TrainingJobApi } from '@/api/client'

function assertIds(html: string, ids: readonly string[]) {
  for (const id of ids) {
    expect(html, `missing id=${id}`).toContain(`id="${id}"`)
  }
}

async function prepareMode(mockEnabled: boolean, apiBase: string) {
  vi.resetModules()
  vi.stubEnv('VITE_API_BASE', apiBase)
  const { useSimulationStore } = await import('@/store/useSimulationStore')
  useSimulationStore.setState({ mockEnabled })
  return useSimulationStore
}

beforeEach(() => {
  vi.resetModules()
  vi.stubEnv('VITE_API_BASE', 'http://central')
})
afterEach(() => {
  vi.unstubAllEnvs()
})

test('라이브 JobScheduler는 데모와 같은 테이블 골격을 유지한다', async () => {
  await prepareMode(false, 'http://central')
  const { JobScheduler } = await import('@/components/data/JobScheduler')
  const html = renderToStaticMarkup(<JobScheduler />)
  expect(html).toContain('작업명')
  expect(html).toContain('파이프라인 등록')
})

test('JobScheduler는 11건 이상이면 10건씩 나누고 페이지 이동을 표시한다', async () => {
  await prepareMode(true, 'http://central')
  const { useDataStore } = await import('@/store/useDataStore')
  const jobs = Array.from({ length: 12 }, (_, i) => ({ id: `job-${i}`, name: `작업 ${i}`, schedule: '0 * * * *', dependsOn: [], state: 'queued' as const }))
  useDataStore.setState({ jobs })
  const { JobScheduler } = await import('@/components/data/JobScheduler')
  const html = renderToStaticMarkup(<JobScheduler />)
  expect(html.match(/<tr>/g)?.length).toBe(11) // 머리글 1 + 작업 10
  expect(html).toContain('1 / 2 · 전체 12건')
  useDataStore.setState({ jobs: jobs.slice(0, 10) })
  expect(renderToStaticMarkup(<JobScheduler />)).not.toContain('table-pager')
})

test('미설정 API에서도 ControlPanel·NewModelForm 공통 카드가 유지된다', async () => {
  await prepareMode(false, '')
  const { ControlPanel } = await import('@/components/controls/ControlPanel')
  const { NewModelForm } = await import('@/components/models/NewModelForm')
  expect(renderToStaticMarkup(<ControlPanel />)).toContain('학습 구성 및 제어') // 실서버 쪽 화면에는 시뮬레이션이라 쓰지 않는다
  expect(renderToStaticMarkup(<NewModelForm defaultProject="p" onClose={() => {}} />)).not.toContain('서버 연결 설정이 필요합니다.')
})

test('라이브 NodeCard 어댑터는 CPU 미수집을 대시로 렌더하고 IDLE 배지를 표시하지 않는다', async () => {
  const { silosToDisplayNodes } = await import('@/lib/displayNodes')
  const { NodeCard } = await import('@/components/nodes/NodeCard')
  const node = silosToDisplayNodes(
    [
      {
        id: 2,
        name: 'S2',
        endpoint: 'x',
        collectIntervalSec: 1,
        cpu: null,
        mem: null,
        disk: null,
        thresholds: { cpu: 1, mem: 1, disk: 1 },
      },
    ],
    {},
  )[0]
  expect(node.statusUnavailable).toBe(true)
  const html = renderToStaticMarkup(<NodeCard node={node} interactive={false} allNodes={[node]} />)
  expect(html).toContain('progress-text')
  expect(html).toContain('<p class="desc">-</p>')
  expect(html).toContain('status-unobserved')
  expect(html).not.toContain('>IDLE<')
})

test('NewModelForm·UnifiedPipelineForm·Drift는 세 모드에서 동일 field id를 유지한다', async () => {
  const modes: Array<{ mock: boolean; api: string }> = [
    { mock: true, api: 'http://central' },
    { mock: false, api: 'http://central' },
    { mock: false, api: '' },
  ]

  for (const { mock, api } of modes) {
    await prepareMode(mock, api)
    const { useMonitoringStore } = await import('@/store/useMonitoringStore')
    useMonitoringStore.setState({ settingsExpanded: true })
    const { NewModelForm } = await import('@/components/models/NewModelForm')
    const { UnifiedPipelineForm } = await import('@/components/data/UnifiedPipelineForm')
    const { DriftSettingsPanel } = await import('@/components/analytics/DriftSettingsPanel')
    const { ControlPanel } = await import('@/components/controls/ControlPanel')

    const modelHtml = renderToStaticMarkup(<NewModelForm defaultProject="p" onClose={() => {}} />)
    assertIds(modelHtml, MAIN_MODEL_FIELD_IDS)
    expect(modelHtml).toContain('<label for="new-model-note">비고</label>')
    expect(modelHtml).toContain('aria-describedby="new-model-note-hint"')
    expect(modelHtml).toContain('<small id="new-model-note-hint">선택</small>')

    const pipeHtml = renderToStaticMarkup(<UnifiedPipelineForm onClose={() => {}} />)
    assertIds(pipeHtml, MAIN_PIPELINE_FIELD_IDS)
    assertIds(pipeHtml, PIPE_CLEANING_FIELD_IDS)
    assertIds(pipeHtml, PIPE_TRAINING_FIELD_IDS)

    const driftHtml = renderToStaticMarkup(<DriftSettingsPanel />)
    assertIds(driftHtml, LIVE_DRIFT_POLICY_FIELD_IDS)
    expect(driftHtml).toContain('<label for="live-drift-maxAge">현재 관측 유효시간</label>')
    expect(driftHtml).toContain('aria-describedby="live-drift-maxAge-hint"')
    expect(driftHtml).toContain('<small id="live-drift-maxAge-hint">초</small>')

    const controlHtml = renderToStaticMarkup(<ControlPanel />)
    assertIds(controlHtml, CONTROL_TRAINING_FIELD_IDS)
    assertIds(controlHtml, CONTROL_CLEANING_FIELD_IDS)
    assertIds(controlHtml, CONTROL_LIVE_JOB_FIELD_IDS)
    for (const rendered of [modelHtml, pipeHtml, driftHtml, controlHtml]) {
      expect(rendered).not.toMatch(/시뮬레이션|예시|실서버|실데이터|VITE_/)
    }
    for (const rendered of [modelHtml, driftHtml, controlHtml]) {
      expect(rendered.includes('설정에서 서버 데이터 사용을 켜세요.')).toBe(mock)
    }
    expect(modelHtml).not.toMatch(/id="new-model-project"[^>]*title=/)
    expect(pipeHtml).not.toMatch(/id="new-job-target"[^>]*title=/)
    expect(controlHtml.includes('학습 작업을 선택한 뒤 ‘선택 작업 취소’를 누르세요.')).toBe(!mock && Boolean(api))
    expect(controlHtml).not.toContain('서버의 학습 작업 설정을 따릅니다')
    expect(pipeHtml).not.toMatch(/title="[^"]*최초 실행 시각과 반복 주기/)
  }
})

test('라이브 NewModelForm은 데모 정확도·라운드 기본값 90/20을 표시하지 않는다', async () => {
  await prepareMode(false, 'http://central')
  const { NewModelForm } = await import('@/components/models/NewModelForm')
  const html = renderToStaticMarkup(<NewModelForm defaultProject="p" onClose={() => {}} />)
  expect(html).not.toMatch(/id="new-model-accuracy"[^>]*value="90"/)
  expect(html).not.toMatch(/id="new-model-rounds"[^>]*value="20"/)
  expect(html).toContain('placeholder="—"')
})

test('ControlPanel은 두 작업 옵션과 미선택 시 일시정지·취소 비활성 안내를 렌더한다', async () => {
  await prepareMode(false, 'http://central')
  const { useLiveTrainingStore } = await import('@/store/useLiveTrainingStore')
  const jobs: TrainingJobApi[] = [
    {
      job_id: 'job-first',
      model_name: 'm',
      version: '1',
      status: 'active',
      rounds_completed: 0,
      max_rounds: 2,
      current_round_id: 'r1',
    },
    {
      job_id: 'job/second',
      model_name: 'm2',
      version: '1',
      status: 'paused',
      rounds_completed: 1,
      max_rounds: 3,
      current_round_id: 'r2',
    },
  ]
  useLiveTrainingStore.setState({ jobs, rounds: [], error: null, pending: false, pollPending: false, observers: 0 })
  const { ControlPanel } = await import('@/components/controls/ControlPanel')
  const html = renderToStaticMarkup(<ControlPanel />)
  expect(html).toContain('id="control-live-training-job"')
  expect(html).toContain('value="job-first"')
  expect(html).toContain('value="job/second"')
  expect(html).toContain(`title="${LIVE_JOB_SELECT_REASON}"`)
  expect(html).toContain('disabled')
})

test('trainingJobActionPath는 슬래시 포함 job_id를 encodeURIComponent 한다', () => {
  expect(trainingJobActionPath('job/second', 'pause')).toBe('/api/training-jobs/job%2Fsecond/pause')
  expect(trainingJobActionPath('job/second', 'cancel')).toBe('/api/training-jobs/job%2Fsecond/cancel')
})

test('UnifiedPipelineForm은 liveError·training store error를 각각 role=alert로 표시한다', async () => {
  await prepareMode(false, 'http://central')
  const { useDataStore } = await import('@/store/useDataStore')
  const { useLiveTrainingStore } = await import('@/store/useLiveTrainingStore')
  useDataStore.setState({ liveError: '정제 저장 실패' })
  useLiveTrainingStore.setState({ error: '학습 등록 실패', pending: false })
  const { UnifiedPipelineForm } = await import('@/components/data/UnifiedPipelineForm')
  const html = renderToStaticMarkup(<UnifiedPipelineForm onClose={() => {}} />)
  expect(html).toContain('role="alert"')
  expect(html).toContain('정제 저장 실패')
  expect(html).toContain('학습 등록 실패')
})

test('정제 시도와 오류는 늦게 등록된 두 사일로를 두 화면에서 이름으로 구별한다', async () => {
  await prepareMode(false, 'http://central')
  const { mapCleaningJobs } = await import('@/api/mappers')
  const { mapRegisteredSilos } = await import('@/lib/siloResources')
  const { useDataStore } = await import('@/store/useDataStore')
  const { useSiloStore } = await import('@/store/useSiloStore')
  const { PipelineLiveResults } = await import('@/components/data/PipelineLiveResults')
  const { LiveCleaningScheduler } = await import('@/components/data/LiveCleaningScheduler')
  const sites = [
    { silo_id: 'private-east', label: '동부 기관', error: '입력 누락' },
    { silo_id: 'private-west', label: '서부 기관', error: '읽기 실패' },
  ]
  const mapped = mapCleaningJobs([{ job_id: 'job', recipe_name: 'r', recipe_version: '1', status: 'failed',
    total_rows_in: 0, total_rows_out: 0, aggregated_counters: {}, dataset_label: '자료', updated_at: '',
    shards: sites.map((site, index) => ({ shard_index: index, silo_id: site.silo_id, error: site.error,
      attempt: index + 1, status: 'failed', rows_in: 0, rows_out: 0, step_counters: {} })) }])
  useDataStore.getState().applyLiveCleaning(mapped.dataBySilo, mapped.jobs)
  useSiloStore.setState({ silos: [] })
  expect(renderToStaticMarkup(<PipelineLiveResults />)).toContain('사일로: 1회 (실패)')
  const registrations = sites.map(({ silo_id, label }) => ({ silo_id, label, base_url: '', collect_interval_seconds: 15 }))
  useSiloStore.setState({ silos: mapRegisteredSilos(registrations, [], [], []) })
  for (const View of [PipelineLiveResults, LiveCleaningScheduler]) {
    const html = renderToStaticMarkup(<View />)
    expect(html).toContain('동부 기관: 1회 (실패) · 서부 기관: 2회 (실패)')
    expect(html).toContain('동부 기관: 입력 누락')
    expect(html).toContain('서부 기관: 읽기 실패')
    expect(html).not.toMatch(/private-east|private-west|사일로: /)
  }
})

test('PipelineLiveResults는 정제 카운터·라운드 결과 섹션을 렌더한다', async () => {
  const { useDataStore } = await import('@/store/useDataStore')
  const { useLiveTrainingStore } = await import('@/store/useLiveTrainingStore')
  useDataStore.setState({
    liveCleaningJobs: [
      {
        jobId: 'clean-1',
        status: 'running',
        progress: 42,
        recipe: 'r',
        datasetLabel: 'd',
        totalRowsIn: 10,
        totalRowsOut: 8,
        counters: { filter: 2 },
        shards: [{ siloId: 'silo-1', statusLabel: '정제 실패', attempt: 1, error: 'step failed' }],
        updatedAt: '2026-01-01T00:00:00Z',
      },
    ],
  })
  useLiveTrainingStore.setState({
    jobs: [
      {
        job_id: 'train-1',
        model_name: 'm',
        version: '1',
        status: 'active',
        rounds_completed: 1,
        max_rounds: 2,
        current_round_id: 'round-1',
      },
      { job_id: 'train-done', model_name: 'm', version: '1', status: 'completed',
        rounds_completed: 2, max_rounds: 2, current_round_id: null },
    ],
    rounds: [
      {
        round_id: 'round-1',
        status: 'completed',
        contributors: [],
        total_samples: 5,
        parent_round_id: 'parent',
        base_checksum: 'base',
        result: {
          result_id: 'res-1',
          checksum: 'abc',
          parameters: [1, 2],
          parameter_dim: 2,
          total_samples: 5,
          format: 'ridge_gradient_v1',
          features: ['x1', 'x2'],
          target: 'y',
        },
      },
    ],
    pending: false,
    error: null,
    pollPending: false,
    observers: 0,
  })
  const { PipelineLiveResults } = await import('@/components/data/PipelineLiveResults')
  const html = renderToStaticMarkup(<PipelineLiveResults />)
  expect(html).toContain('<span class="cleanse-counter">단계 건수 2</span>') // 단계 코드는 화면에 두지 않는다
  expect(html).toContain('step failed')
  expect(html).toContain('<h4>학습 train-done · 완료 · 2/2</h4>')
  expect(html).not.toContain('<span class="drift-settings-title">학습 train-done')
  expect(html).toContain('결과 저장됨')
  expect(html).toContain('시작 모델: 이전 라운드 결과')
  for (const internal of ['res-1', 'abc', 'round-1', '>filter']) expect(html).not.toContain(internal)
})
