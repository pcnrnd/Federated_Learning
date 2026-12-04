export type Algorithm = 'fedavg' | 'fedmedian' | 'secagg'

export type NodeStatus = 'idle' | 'syncing' | 'training' | 'uploading' | 'aggregating'

export type LogKind = 'system' | 'server' | 'client' | 'success' | 'error'

export type PacketDirection =
  | 'idle'
  | 'download'
  | 'upload'
  | 'local'
  | 'edge-download'
  | 'edge-upload'

export type TabId =
  | 'dashboard'
  | 'nodes'
  | 'silos'
  | 'data'
  | 'recipes'
  | 'models'
  | 'analytics'
  | 'visualization'
  | 'logs'

export type ModelStatus = 'deployed' | 'experimental' | 'archived'

export type LogFilter = 'all' | 'system' | 'server' | 'nodes'

/** UI 색상 테마. `<html data-theme>`로 반영된다. */
export type ThemeMode = 'dark' | 'light'

/**
 * 사일로의 학습 런타임 상태.
 * 엔진(`useSimulationStore.nodes`)이 다루는 학습 참여자이며,
 * `id`는 `useSiloStore`(리소스)·`useDataStore`(파이프라인)의 사일로와 동일 식별자다.
 */
export interface NodeState {
  id: number
  /** 사일로 전체 명칭 (SILO_SEEDS.name) */
  name: string
  /** 토폴로지용 축약 명칭 (SILO_SEEDS.shortName) */
  shortName: string
  size: number
  delay: number
  mult: number
  acc: number
  loss: number
  cpu: number
  status: NodeStatus
  normalPct: number
  abnormalPct: number
  /** 라운드 참여 여부. false면 학습/집계에서 제외 */
  enabled: boolean
  /**
   * 상위 사일로 id. undefined면 중앙 서버에 직결된 1단 사일로다.
   * 값이 있으면 계층형 연합학습(HFL)의 하위 노드이며,
   * 상위 사일로가 로컬(엣지) 집계자 역할을 맡는다.
   */
  parentId?: number
  /**
   * 라운드 진행 중에 증설되어 아직 참여 대기 중인 노드.
   * 학습을 한 번도 못 한 채(acc=0) 집계에 끼면 그 라운드 글로벌 지표가 오염되므로
   * 다음 라운드 시작(`incrementRound`) 시점에 해제된다.
   */
  pending?: boolean
}

export interface SimulationConfig {
  algorithm: Algorithm
  totalRounds: number
  localEpochs: number
  learningRate: number
}

export interface GlobalMetrics {
  accuracy: number
  loss: number
  accumulatedTraffic: number
}

export interface ChartPoint {
  round: number
  accuracy: number
  loss: number
}

export interface LogEntry {
  id: number
  time: string
  kind: LogKind
  nodeId?: number
  message: string
}

export interface ModelVersion {
  id: string
  project: string
  version: string
  status: ModelStatus
  accuracy: number | null
  algorithm: Algorithm
  algorithmRecorded?: boolean
  rounds: number | null
  createdAt: string
  note?: string
  artifactId?: string
  resultId?: string
  weightsChecksum?: string
}

export interface LiveModelDraft {
  mode: 'training' | 'artifact'
  round_id: string
  version: string
  name: string
  weights_path: string
}

/** 모델 패키징(컨테이너화) 진행 상태 */
export type PackageState = 'idle' | 'building' | 'built' | 'failed' | 'unknown'

/** 배포 전략: 일괄 / 실시간 / 에지 */
export type DeployStrategy = 'batch' | 'realtime' | 'edge'

/** 배포 라이프사이클 상태 (stopped/rolled_back은 실서버 배포 기록에서만 온다) */
export type DeployState = 'pending' | 'deploying' | 'done' | 'failed' | 'stopped' | 'rolled_back'

export interface ModelPackage {
  modelId: string
  state: PackageState
  runtime: string
  imageTag: string
  builtAt?: string
  imageDigest?: string
  artifactId?: string
  weightsChecksum?: string
  error?: string
}

export interface ServingGate {
  min_pairs: number
  window_seconds: number
  max_age_seconds: number
  max_error_rate: number
  max_mean_abs_difference: number
  max_latency_ratio: number | null
}

export interface ServingRoute {
  route_id: string
  primary_deployment_id: string
  shadow_deployment_id: string | null
  previous_deployment_id: string | null
  shadow_id: string | null
  status: 'active' | 'promoted' | 'rolled_back' | 'closed'
  generation: number
  mirror_pct: number
  comparison_gate: ServingGate | null
  comparison_started_at: string | null
  created_at: string
  changed_at: string
  cleanup_deployment_ids: string[]
  cleanup_pending: boolean
  error: string | null
}

export interface ServingRoleSummary {
  requests: number
  completed_requests?: number
  successes: number
  errors: number
  interrupted: number
  measured_requests: number
  mean_latency_ms: number | null
  throughput_rps: number | null
}

export interface ServingComparison {
  route_id: string
  generation: number
  window_start: string
  window_end: string
  window_seconds: number
  request_count: number
  pending: number
  interrupted: number
  pairs: number
  difference_count: number
  mean_abs_difference: number | null
  latest_pair_at: string | null
  roles: Record<string, ServingRoleSummary>
  paired_roles: Record<string, ServingRoleSummary>
  gate_ready: boolean
  gate_reasons: string[]
  gate: ServingGate | null
}

export interface ServingEvent {
  request_id: string
  route_id: string
  generation: number
  started_at: string
  completed_at: string | null
  status: 'pending' | 'completed' | 'interrupted'
  input_count: number
  paired: boolean
  mean_abs_difference: number | null
  comparison_error: string | null
  roles: Record<string, { deployment_id: string; model_name: string; version: string; node_id: string | null;
    image_id: string | null; status: 'ok' | 'error' | 'interrupted'; duration_ms: number | null; error_code: string | null }>
}

export interface ServingGateDraft {
  min_pairs: string
  window_seconds: string
  max_age_seconds: string
  max_error_rate: string
  max_mean_abs_difference: string
  max_latency_ratio: string
}

export interface ServingShadow {
  shadow_id: string
  route_id: string | null
  shadow_deployment_id: string
  shadow_version: string
  status: 'initializing' | 'active' | 'promoted' | 'aborted' | 'rolled_back' | 'failed'
  cleanup_pending: boolean
  error: string | null
}

export interface Deployment {
  id: string
  modelId: string
  /** 표시용 모델 라벨(프로젝트 + 버전) 스냅샷 */
  modelLabel: string
  strategy: DeployStrategy
  /** 배포 대상 사일로 id 목록. 선택 배포(edge)에서만 채워지고, 그 외 전략은 전체 사일로 대상이라 빈 배열 */
  targetSiloIds: number[]
  /** 일괄 배포 주기(초). batch 전략에서만 사용 */
  intervalSec?: number
  state: DeployState
  createdAt?: string
  ts: string
  targetNodeIds?: string[]
  env?: Record<string, string>
  inferencePort?: number
  probeInputs?: unknown[]
  verifiedAt?: string
  imageId?: string
  targets?: Record<string, { status: 'pending' | 'launching' | 'running' | 'failed'; endpoint?: string | null;
    image_id?: string | null; weights_checksum?: string | null; error_code?: string | null }>
  isSchedule?: boolean
  scheduleActive?: boolean
  nextDueAt?: string
  occurrence?: number
  error?: string
  cleanupPending?: boolean
  previousDeploymentId?: string
}

// --- 6.6 사일로 리소스 모니터링 + 등록 ---

export interface SiloThresholds {
  cpu: number | null
  mem: number | null
  disk: number | null
}

export type ResourceHistoryMetric = keyof SiloThresholds | 'cpu_cores' | 'mem_used_bytes'

export interface Silo {
  id: number
  name: string
  endpoint: string
  collectIntervalSec: number
  cpu: number | null
  mem: number | null
  disk: number | null
  thresholds: SiloThresholds
  /** 상위 사일로 id. undefined면 1단 사일로. `NodeState.parentId`와 동일 의미 */
  parentId?: number
  serverId?: string
  parentServerId?: string
  lastSampleAt?: string
  sampleState?: 'fresh' | 'stale' | 'uncollected' | 'unsupported' | 'unverified'
  measurementScope?: Record<string, string>
  unavailable?: Record<string, string>
  cpuCores?: number | null
  memUsedBytes?: number | null
  capabilities?: Record<string, boolean>
  resourceGate?: 'unknown' | 'unmonitored' | 'available' | 'over_budget'
  gpuThreshold?: number | null
  /** 사일로 안 저장소의 실제 구성 값. 재지 못했으면 null */
  storage?: { datanodes: number | null; disks: number | null; blocks: number | null } | null
}

// --- 6.4 사일로 데이터 정제 · 샤딩 ---

export interface SiloData {
  siloId: number
  name: string
  /** 정제 완료율(%) */
  cleansePct: number
  /** 분산 샤드 수 */
  shardCount: number
  /** 원본 레코드 수 */
  records: number
  /** 실서버 정제 샤드 상태. undefined면 목 시드 데이터 */
  cleanseStatus?: 'pending' | 'running' | 'retry_wait' | 'completed' | 'failed'
  /** 실서버 step별 정제 카운터 (해당 사일로 샤드분) */
  stepCounters?: Record<string, number>
}

// --- 정제 잡 현황 (실서버 연동 — /api/cleaning-jobs) ---

export type CleaningJobStatus = 'pending' | 'running' | 'completed' | 'partial' | 'failed'

export interface CleaningJobSummary {
  jobId: string
  /** 'name@version' 표시용 레시피 라벨 */
  recipe: string
  status: CleaningJobStatus
  datasetLabel: string
  totalRowsIn: number
  totalRowsOut: number
  /** step별 합산 카운터 (예: {drop_nulls: 20}) */
  counters: Record<string, number>
  updatedAt: string
  scheduledAt?: string | null
  intervalSeconds?: number | null
  dependsOn?: string[]
  occurrence?: number
  generation?: number
  progress?: number
  shards?: Array<{ siloId: string; attempt: number; statusLabel: string; error?: string | null }>
  events?: Array<{ event_id: string; message: string; at: string; kind: string }>
}

// --- 6.5 배치 스케줄러 · 데이터 파이프라인 ---

export type JobState = 'queued' | 'running' | 'done' | 'failed'

export interface Job {
  id: string
  name: string
  /** cron 또는 주기 표현 문자열 */
  schedule: string
  /** 선행 의존 작업 id 목록 */
  dependsOn: string[]
  state: JobState
  /** 대상 사일로 id. undefined면 전체 사일로 공통 단계 */
  targetSiloId?: number
}

// --- 6.3 모델 모니터링 (Analytics 확장) ---

export interface MonitorPoint {
  round: number
  /** 처리량 (req/s) */
  throughput: number | null
  /** 처리시간 (ms) */
  latency: number | null
  /** 데이터 드리프트 점수 (0~1) */
  drift: number
}

/** 실제 분포의 원본 값은 수신하지 않는다. PSI는 백분율이 아니다. */
export interface DistributionConfig {
  config_id: string
  model_name: string
  version: string
  node_ids: string[]
  feature: string
  bin_edges: number[]
  window_seconds: number
}

export interface DistributionPolicyInput {
  config_id: string
  warning_threshold: number
  critical_threshold: number
  min_valid_count: number
  max_age_seconds: number
}

export interface DistributionPolicy extends DistributionPolicyInput {
  policy_id: string
  policy_version: number
  created_at: string
  resolution: 'next_valid_stable'
}

export type DriftAvailability = 'ready' | 'unconfigured' | 'missing_baseline' | 'missing_current' | 'stale' | 'invalid' | 'insufficient'

export interface DriftObservation {
  event_id: string
  config_id: string
  node_id: string
  model_name: string
  version: string
  feature: string
  state: DriftAvailability
  reason: string
  psi: number | null
  severity: 'stable' | 'warning' | 'critical' | null
  policy: DistributionPolicy | null
  baseline_id: string | null
  baseline_report_id: string | null
  current_report_id: string | null
  baseline_at: string | null
  current_at: string | null
  window_start: string | null
  window_end: string | null
  baseline_window_start: string | null
  baseline_window_end: string | null
  baseline_total_count: number | null
  baseline_valid_count: number | null
  baseline_excluded_count: number | null
  current_total_count: number | null
  current_valid_count: number | null
  current_excluded_count: number | null
  bin_edges: number[]
  baseline_bin_counts: number[] | null
  current_bin_counts: number[] | null
  evaluated_at: string
  basis_revision: number
}

export interface DistributionAlert {
  alert_id: string
  event_id: string
  config_id: string
  node_id: string
  model_name: string
  version: string
  feature: string
  policy_id: string
  policy_version: number
  severity: 'stable' | 'warning' | 'critical'
  cause: DriftAvailability
  psi: number | null
  message: string
  status: 'open' | 'acked' | 'resolved'
  triggered_at: string
  acked_at: string | null
  resolved_at: string | null
  resolved_by_event_id: string | null
}

export interface DistributionOverview {
  configs: DistributionConfig[]
  items: DriftObservation[]
  alerts: DistributionAlert[]
}
export interface RetrainingConfigInput {
  config_id: string
  policy_id: string
  group_id: string
  dataset_label: string
  max_rounds: number
  enabled: boolean
  auto_enabled: boolean
  cleaning?: { max_attempts: number; retry_backoff_seconds: number; timeout_seconds: number; partitions: number; parallelism: number }
  learning?: { l2: number; step_size: number; steps: number }
  worker_endpoints?: Record<string, string>
}

export interface RetrainingConfig {
  retrain_config_id: string
  config_version: number
  error_code?: string | null
  definition: RetrainingConfigInput & { model_name: string; version: string }
}

export interface RetrainingOption {
  config_id: string
  model_name: string
  version: string
  feature: string
  policy_id: string | null
}

export interface RetrainingEvent {
  event_id: string
  request_id?: string
  retrain_config_id: string
  status: string
  automatic: boolean
  error_code: string | null
  created_at: string
  updated_at: string
  cleaning_request: { job_id: string }
  training_request: { job_id: string; model_name: string; version: string }
  round_ids: string[]
  registered_model: { name: string; version: string; weights_sha256: string; result_id: string; round_id: string } | null
}

export interface RetrainingOverview {
  configs: RetrainingConfig[]
  events: RetrainingEvent[]
  options: RetrainingOption[]
  groups: Array<{ group_id: string; members: number }>
}
