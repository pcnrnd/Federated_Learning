import { describe, expect, test } from 'vitest'
import {
  baselineKey,
  compareSiloId,
  mapHistogram,
  mapParticipation,
  mapSiloBar,
  mapTimeseriesToLines,
  mapApiDeployments,
  mapCleaningJobs,
  mapMetricsToChartPoints,
  recentTrainingAccuracy,
  mapMetricsToMonitorPoints,
  mapModelsToVersions,
  mapUsageToSilos,
  modelKey,
  parseModelKey,
  siloIdToNumber,
  shortLocalTime,
} from '@/api/mappers'
import type {
  ParticipationPayload,
  CleaningJobApi,
  DeploymentEntryApi,
  MetricSample,
  TrainingJobApi,
  TrainingRoundSummary,
  ModelEntryApi,
  ResourceUsageSummary,
} from '@/api/client'

const usage = (siloId: string, cpu: number): ResourceUsageSummary => ({
  silo_id: siloId,
  last_sample_at: '2026-08-21T00:00:00Z',
  cpu_pct: cpu,
  mem_pct: 50,
  gpu_pct: null,
  disk_pct: null,
  over_budget: false,
})

const sample = (metric: string, value: number, ts: string, node = 'silo-1'): MetricSample => ({
  node_id: node,
  model_name: 'm',
  version: '1.0.0',
  metric,
  value,
  timestamp: ts,
})

describe('siloIdToNumber', () => {
  test('extracts trailing digits and falls back to offset index', () => {
    expect(siloIdToNumber('silo-3', 0)).toBe(3)
    expect(siloIdToNumber('hospital-A', 2)).toBe(1002)
  })
})

describe('mapUsageToSilos', () => {
  test('maps usage with limit thresholds and defaults', () => {
    // Arrange: silo-1은 임계값 지정, silo-2는 미지정
    const silos = mapUsageToSilos(
      [usage('silo-1', 62.4), usage('silo-2', 30)],
      [
        {
          silo_id: 'silo-1',
          cpu_pct_max: 70,
          mem_pct_max: null,
          gpu_pct_max: null,
          disk_pct_max: null,
        },
      ],
    )

    // Assert
    expect(silos[0]).toMatchObject({ id: 1, name: 'silo-1', cpu: 62, disk: 0 })
    expect(silos[0].thresholds).toEqual({ cpu: 70, mem: 80, disk: 90 })
    expect(silos[1].thresholds).toEqual({ cpu: 85, mem: 80, disk: 90 })
  })
})

const modelEntry = (overrides: Partial<ModelEntryApi> = {}): ModelEntryApi => ({
  name: 'demo-alpha',
  version: '1.0.0',
  framework: 'pytorch',
  weights_path: '/srv/weights/demo.pt',
  metadata: {},
  created_at: '2026-09-01T08:30:00+00:00',
  ...overrides,
})

const deploymentEntry = (overrides: Partial<DeploymentEntryApi> = {}): DeploymentEntryApi => ({
  deployment_id: 'dep-abc',
  model_name: 'demo-alpha',
  version: '1.0.0',
  image_tag: 'fed-model-demo-alpha:1.0.0',
  strategy: 'realtime',
  target_node_ids: ['silo-1', 'silo-2'],
  status: 'running',
  created_at: '2026-09-01T08:45:12+00:00',
  previous_deployment_id: null,
  error: null,
  ...overrides,
})

describe('modelKey / parseModelKey', () => {
  test('round-trips name@version, tolerating @ inside names', () => {
    expect(parseModelKey(modelKey('demo-alpha', '1.0.0'))).toEqual({
      name: 'demo-alpha',
      version: '1.0.0',
    })
    expect(parseModelKey('a@b@2.0.0')).toEqual({ name: 'a@b', version: '2.0.0' })
  })
})

describe('mapModelsToVersions', () => {
  test('promotes versions with a running deployment and reads metadata safely', () => {
    const versions = mapModelsToVersions(
      [
        modelEntry({ metadata: { accuracy: 0.947, algorithm: 'secagg', rounds: 28, note: '메모' } }),
        modelEntry({ version: '0.9.0', metadata: { algorithm: 'unknown-algo' } }),
      ],
      [deploymentEntry()],
    )

    expect(versions[0]).toEqual({
      id: 'demo-alpha@1.0.0',
      project: 'demo-alpha',
      version: '1.0.0',
      status: 'deployed',
      accuracy: 94.7,
      algorithm: 'secagg',
      rounds: 28,
      createdAt: '2026-09-01',
      note: '메모',
    })
    // 알 수 없는 metadata는 기본값으로 폴백, running 배포 없음 → 실험
    expect(versions[1]).toMatchObject({ status: 'experimental', algorithm: 'fedavg', algorithmRecorded: false, accuracy: null, rounds: null })
  })
})

describe('mapApiDeployments', () => {
  test('maps ids, states, target results and persisted deployment configuration exactly', () => {
    const targets: NonNullable<DeploymentEntryApi['target_results']> = {
      'silo-1': { status: 'running', endpoint: 'http://silo-1:31001', image_id: 'sha256:actual' },
      'silo-2': { status: 'failed', error_code: 'HTTPError' },
    }
    const [dep] = mapApiDeployments([deploymentEntry({ status: 'rolled_back',
      configuration: { model_name: 'demo-alpha', version: '1.0.0', strategy: 'realtime',
        target_node_ids: ['silo-1', 'silo-2'], env: { APP: 'preserved' }, inference_port: 8000,
        probe_inputs: [[1, 2]], interval_seconds: 30 },
      interval_seconds: 45, expected_image_id: 'sha256:actual', verified_at: 'observed-verify',
      target_results: targets, is_schedule: true, schedule_active: false, next_due_at: 'observed-due',
      occurrence: 2, error: 'actual failure', cleanup_pending: true, previous_deployment_id: 'dep-before',
    })])
    expect(dep).toEqual({
      id: 'dep-abc',
      modelId: 'demo-alpha@1.0.0',
      modelLabel: 'demo-alpha 1.0.0',
      strategy: 'realtime',
      targetSiloIds: [1, 2],
      state: 'rolled_back',
      ts: shortLocalTime(deploymentEntry().created_at),
      createdAt: deploymentEntry().created_at,
      targetNodeIds: ['silo-1', 'silo-2'],
      env: { APP: 'preserved' },
      inferencePort: 8000,
      probeInputs: [[1, 2]],
      intervalSec: 45,
      verifiedAt: 'observed-verify',
      imageId: 'sha256:actual',
      targets,
      isSchedule: true,
      scheduleActive: false,
      nextDueAt: 'observed-due',
      occurrence: 2,
      error: 'actual failure',
      cleanupPending: true,
      previousDeploymentId: 'dep-before',
    })
  })

  test('absent optional server fields stay undefined rather than fabricated deployment facts', () => {
    const [dep] = mapApiDeployments([deploymentEntry()])
    expect(dep.targetNodeIds).toEqual(['silo-1', 'silo-2'])
    for (const key of ['env', 'inferencePort', 'probeInputs', 'intervalSec', 'verifiedAt', 'imageId',
      'targets', 'isSchedule', 'scheduleActive', 'nextDueAt', 'occurrence', 'error', 'cleanupPending',
      'previousDeploymentId'] as const) {
      expect(dep[key]).toBeUndefined()
    }
  })

  test('schedule interval falls back to the saved command only when the top-level value is absent', () => {
    const [dep] = mapApiDeployments([deploymentEntry({ interval_seconds: null, configuration: {
      model_name: 'demo-alpha', version: '1.0.0', strategy: 'batch', target_node_ids: ['silo-1'], interval_seconds: 30,
    } })])
    expect(dep.intervalSec).toBe(30)
  })

  test('running maps to done (rollback-eligible)', () => {
    expect(mapApiDeployments([deploymentEntry()])[0].state).toBe('done')
  })
})

const cleaningJob = (overrides: Partial<CleaningJobApi> = {}): CleaningJobApi => ({
  job_id: 'job-1',
  recipe_name: 'basic',
  recipe_version: '1.0.0',
  status: 'completed',
  shards: [
    {
      shard_index: 0,
      silo_id: 'silo-1',
      status: 'completed',
      rows_in: 210,
      rows_out: 182,
      step_counters: { drop_nulls: 20, dedupe: 8 },
    },
    {
      shard_index: 1,
      silo_id: 'silo-2',
      status: 'running',
      rows_in: 0,
      rows_out: 0,
      step_counters: {},
    },
  ],
  total_rows_in: 210,
  total_rows_out: 182,
  aggregated_counters: { drop_nulls: 20, dedupe: 8 },
  dataset_label: 'patients_2026Q3',
  updated_at: '2026-09-01T00:00:00Z',
  ...overrides,
})

describe('mapCleaningJobs', () => {
  test('uses real stage progress, retry status, partitions and distinct registered silo identities', () => {
    const input = cleaningJob({ status: 'running', partitions: 4, occurrence: 2, generation: 1,
      depends_on: ['pre'], events: [{ event_id: 'failed:1', kind: 'failed', at: 'now', message: '최종 실패' }],
      shards: [{ shard_index: 0, silo_id: 'silo-1', status: 'running', rows_in: 0, rows_out: 0,
        step_counters: {}, processed_units: 2, total_units: 4, attempt: 1 },
      { shard_index: 1, silo_id: 'silo-01', status: 'retry_wait', rows_in: 0, rows_out: 0,
        step_counters: {}, processed_units: 0, total_units: 4, attempt: 2, error: '일시 실패' }] })
    const result = mapCleaningJobs([input])
    expect(Object.keys(result.dataBySilo)).toHaveLength(2)
    expect(Object.values(result.dataBySilo).map((s) => s.cleansePct).sort()).toEqual([0, 50])
    expect(Object.values(result.dataBySilo).every((s) => s.shardCount === 4)).toBe(true)
    expect(result.jobs[0].shards).toEqual([
      { siloId: 'silo-1', attempt: 1, statusLabel: '정제중', error: undefined },
      { siloId: 'silo-01', attempt: 2, statusLabel: '재시도 대기', error: '일시 실패' },
    ])
    expect(result.jobs[0]).toMatchObject({ progress: 25, occurrence: 2, generation: 1, dependsOn: ['pre'], events: input.events })
  })
  test('maps shard status/counters into per-silo data and job summaries', () => {
    const { dataBySilo, jobs } = mapCleaningJobs([cleaningJob()])

    expect(dataBySilo[1]).toEqual({
      cleansePct: 100,
      shardCount: 1,
      records: 210,
      cleanseStatus: 'completed',
      stepCounters: { drop_nulls: 20, dedupe: 8 },
    })
    expect(dataBySilo[2]).toMatchObject({ cleansePct: 0, cleanseStatus: 'running' })

    expect(jobs).toMatchObject([
      {
        jobId: 'job-1',
        recipe: 'basic@1.0.0',
        status: 'completed',
        datasetLabel: 'patients_2026Q3',
        totalRowsIn: 210,
        totalRowsOut: 182,
        counters: { drop_nulls: 20, dedupe: 8 },
        updatedAt: '2026-09-01T00:00:00Z',
      },
    ])
  })

  test('the newest job (first in list) wins per silo', () => {
    const newest = cleaningJob({ job_id: 'job-new' })
    const older = cleaningJob({
      job_id: 'job-old',
      shards: [
        {
          shard_index: 0,
          silo_id: 'silo-1',
          status: 'failed',
          rows_in: 999,
          rows_out: 0,
          step_counters: {},
        },
      ],
    })

    const { dataBySilo } = mapCleaningJobs([newest, older])
    expect(dataBySilo[1].cleanseStatus).toBe('completed')
    expect(dataBySilo[1].records).toBe(210)
  })

  test('empty job list maps to empty state', () => {
    expect(mapCleaningJobs([])).toEqual({ dataBySilo: {}, jobs: [] })
  })
})

describe('mapMetricsToChartPoints', () => {
  test('groups by timestamp, averages silos, and scales accuracy to percent', () => {
    // Arrange: t1에 두 사일로(0.8, 0.9), t0에 하나(0.7) — 시간순 정렬 확인
    const points = mapMetricsToChartPoints([
      sample('accuracy', 0.8, '2026-08-21T00:05:00Z', 'silo-1'),
      sample('accuracy', 0.9, '2026-08-21T00:05:00Z', 'silo-2'),
      sample('accuracy', 0.7, '2026-08-21T00:00:00Z'),
    ])

    // Assert
    expect(points).toEqual([
      { round: 0, accuracy: 70, loss: 0 },
      { round: 1, accuracy: 85, loss: 0 },
    ])
  })
})

describe('mapMetricsToMonitorPoints', () => {
  test('pairs actual timestamps and preserves an uncollected metric as null', () => {
    const points = mapMetricsToMonitorPoints(
      [sample('throughput_rps', 51.26, '2026-08-21T00:00:00Z')],
      [
        sample('latency_ms', 130.5, '2026-08-21T00:00:00Z'),
        sample('latency_ms', 128.1, '2026-08-21T00:05:00Z'),
      ],
    )

    expect(points).toEqual([
      { round: 0, throughput: 51.3, latency: 130.5, drift: 0 },
      { round: 1, throughput: null, latency: 128.1, drift: 0 },
    ])
  })
})

// --- 시각화 5종 ----------------------------------------------------------------

describe('compareSiloId', () => {
  test('orders silo-2 before silo-10', () => {
    expect(['silo-10', 'silo-2', 'silo-1'].sort(compareSiloId)).toEqual([
      'silo-1',
      'silo-2',
      'silo-10',
    ])
  })
})

describe('mapTimeseriesToLines', () => {
  test('aligns silos on a shared time axis with null gaps and scale', () => {
    // Arrange: silo-1은 두 시점, silo-2는 두 번째 시점만 보냄 (0~1 정확도)
    const payload = {
      series: {
        'silo-2': [{ timestamp: '2026-10-06T03:00:10Z', value: 0.9 }],
        'silo-1': [
          { timestamp: '2026-10-06T03:00:00Z', value: 0.5 },
          { timestamp: '2026-10-06T03:00:10Z', value: 0.61234 },
        ],
      },
    }

    // Act
    const lines = mapTimeseriesToLines(payload, 100)

    // Assert
    expect(lines.labels).toEqual(['03:00:00', '03:00:10'])
    expect(lines.series).toEqual([
      { siloId: 'silo-1', values: [50, 61.23] },
      { siloId: 'silo-2', values: [null, 90] },
    ])
  })

  test('returns empty axes for empty series', () => {
    expect(mapTimeseriesToLines({ series: {} })).toEqual({ labels: [], series: [] })
  })
})

describe('mapParticipation', () => {
  // 승인된 응답 형식 ① 예시 그대로
  const payload: ParticipationPayload = {
    row_labels: ['silo-1', 'silo-2', 'silo-3'],
    col_labels: ['3f2a9c1e', '7d4e5f6a'],
    col_meta: [
      {
        round_id: '3f2a9c1e-0000',
        status: 'completed',
        created_at: '2026-10-06T03:29:13+00:00',
        group_id: 'demo-six-silos',
      },
      {
        round_id: '7d4e5f6a-0000',
        status: 'open',
        created_at: '2026-10-06T03:34:13+00:00',
        group_id: 'demo-six-silos',
      },
    ],
    matrix: [
      [500, null],
      [1100, 600],
      [null, null],
    ],
    cell_status: [
      ['contributed', 'pending'],
      ['contributed', 'contributed'],
      ['via_aggregator', 'pending'],
    ],
  }

  test('maps cells with status, value and intensity relative to the max', () => {
    const grid = mapParticipation(payload)

    expect(grid.rows.map((r) => r.siloId)).toEqual(['silo-1', 'silo-2', 'silo-3'])
    expect(grid.rows[0].cells[0]).toEqual({ status: 'contributed', value: 500, intensity: 500 / 1100 })
    expect(grid.rows[1].cells[0].intensity).toBe(1)
    expect(grid.rows[2].cells[0]).toEqual({ status: 'via_aggregator', value: null, intensity: 0 })
    expect(grid.rows[0].cells[1]).toEqual({ status: 'pending', value: null, intensity: 0 })
  })

  test('summarizes each round column (participated / members)', () => {
    const [first, second] = mapParticipation(payload).columns

    expect(first).toEqual({
      roundId: '3f2a9c1e-0000',
      label: shortLocalTime('2026-10-06T03:29:13+00:00'), // 라운드 ID 조각 대신 시작 시각
      status: 'completed',
      createdAt: '2026-10-06T03:29:13+00:00',
      participated: 3,
      members: 3,
    })
    expect(second.status).toBe('open')
    expect(second.participated).toBe(1)
  })

  test('treats missing status cells as not_member and ignores values of non-contributed cells', () => {
    const grid = mapParticipation({
      ...payload,
      matrix: [[500, 999]],
      cell_status: [['contributed']],
      row_labels: ['silo-1'],
    })

    expect(grid.rows[0].cells[1]).toEqual({ status: 'not_member', value: null, intensity: 0 })
    expect(grid.columns[1].members).toBe(0)
  })

  test('returns empty grid for no rounds', () => {
    const grid = mapParticipation({
      row_labels: [],
      col_labels: [],
      col_meta: [],
      matrix: [],
      cell_status: [],
    })
    expect(grid).toEqual({ columns: [], rows: [] })
  })
})

describe('mapSiloBar', () => {
  test('sorts by silo id and rounds values', () => {
    const bar = mapSiloBar({
      items: [
        { silo_id: 'silo-10', value: 12.345 },
        { silo_id: 'silo-2', value: 80 },
      ],
    })
    expect(bar).toEqual({ labels: ['silo-2', 'silo-10'], values: [80, 12.35] })
  })
})

describe('mapHistogram', () => {
  test('labels each bin by its edges', () => {
    const hist = mapHistogram({ bin_edges: [0, 10.5, 21.333], bin_counts: [3, 5] })
    expect(hist).toEqual({ labels: ['0–10.5', '10.5–21.33'], values: [3, 5] })
  })
})

describe('baselineKey', () => {
  test('matches the server storage key shape', () => {
    expect(
      baselineKey({ model_name: 'demo-alpha', version: '1.0.0', feature: 'age', bin_count: 5 }),
    ).toBe('demo-alpha::1.0.0::age')
  })
})

test('최근 완료 작업의 마지막 라운드에 연결된 학습 측정값만 표시한다', () => {
  const job: TrainingJobApi = { job_id: 'new', model_name: 'm', version: '1', status: 'completed',
    rounds_completed: 1, max_rounds: 1, current_round_id: null, last_completed_round_id: 'r2',
    last_round_completed_at: '2026-12-02T00:00:00Z' }
  const previous = { ...job, job_id: 'old', last_completed_round_id: 'r1', last_round_completed_at: '2026-12-01T00:00:00Z' }
  const round: TrainingRoundSummary = { round_id: 'r2', status: 'completed', contributors: [], total_samples: 10,
    result: { result_id: 'res2', parameters: [], parameter_dim: 0, total_samples: 10, format: 'ridge-v1',
      checksum: '', features: null, target: null } }
  const measured = modelEntry({ metadata: { result_id: 'res2', training_data_accuracy: 0.25 } })
  expect(recentTrainingAccuracy([previous, job], [round], [measured])).toBe(25)
  expect(recentTrainingAccuracy([job], [round], [modelEntry({ metadata: { result_id: 'res2', accuracy: 0.99 } })])).toBeNull()
  expect(recentTrainingAccuracy([previous, job], [{ ...round, round_id: 'r1' }], [measured])).toBeNull()
  expect(recentTrainingAccuracy([], [round], [measured])).toBeNull()
})

test('관측 시각은 브라우저 현지 시각으로 표시한다', () => {
  const date = new Date(2026, 0, 2, 3, 4)
  expect(shortLocalTime(date.toISOString())).toBe('01-02 03:04')
})
