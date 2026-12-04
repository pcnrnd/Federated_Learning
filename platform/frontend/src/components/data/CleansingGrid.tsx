import { useEffect, useState } from 'react'
import { formatNumber } from '@/lib/format'
import { cachedStepCatalog, counterLabel, counterSourceNumbers, loadStepCatalog, type StepCatalogEntry } from '@/lib/recipes'
import { resolveUiDataMode } from '@/lib/uiMode'
import { useSimulationStore } from '@/store/useSimulationStore'
import type { SiloData } from '@/types/simulation'

interface CleansingGridProps {
  siloData: SiloData[]
}

function cleanseClass(pct: number): string {
  if (pct >= 100) return 'text-green'
  if (pct >= 60) return 'text-cyan'
  return 'text-yellow'
}

/** 실서버 샤드 상태 → 배포 타임라인 상태 칩 클래스/라벨 재사용 */
const SHARD_STATE_META: Record<
  NonNullable<SiloData['cleanseStatus']>,
  { label: string; cls: string }
> = {
  pending: { label: '대기', cls: 'dep-state-pending' },
  running: { label: '정제중', cls: 'dep-state-deploying' },
  retry_wait: { label: '재시도 대기', cls: 'dep-state-pending' },
  completed: { label: '정제 완료', cls: 'dep-state-done' },
  failed: { label: '실패', cls: 'dep-state-failed' },
}

/** 정제 단계 설명표(실서버에서 한 번 받아 기억). 없으면 빈 표라 이름은 '단계 건수'로만 보인다. */
function useStepCatalog(): StepCatalogEntry[] {
  const [catalog, setCatalog] = useState<StepCatalogEntry[]>(cachedStepCatalog)
  const mode = resolveUiDataMode(useSimulationStore((state) => state.mockEnabled))
  useEffect(() => {
    if (mode !== 'live') return
    let live = true
    loadStepCatalog()
      .then((entries) => {
        if (live) setCatalog(entries)
      })
      .catch(() => {
        // 설명표가 없으면(데모·연결 끊김) 단계 코드를 보이지 않도록 일반 이름을 쓴다
      })
    return () => {
      live = false
    }
  }, [mode])
  return catalog
}

/** 접힌 상태에서 보여 줄 카운터 칩 수 — 카드·표 행 높이를 제한한다 */
export const COUNTER_PREVIEW_LIMIT = 8

/**
 * step별 적용 건수를 카운터 하나당 칩 하나로, 들어온 순서 그대로 나열한다.
 * 사일로 카드와 정제 잡 표가 같이 쓰며, 많으면 처음 몇 개만 보이고 "더 보기"로 펼친다.
 */
export function CounterList({ counters }: { counters: Record<string, number> }) {
  const [expanded, setExpanded] = useState(false)
  const catalog = useStepCatalog()
  const entries = Object.entries(counters)
  const sources = counterSourceNumbers(catalog, Object.keys(counters))
  if (entries.length === 0) return <span className="cleanse-counter-empty">—</span>
  const hidden = entries.length - COUNTER_PREVIEW_LIMIT
  const visible = expanded || hidden <= 0 ? entries : entries.slice(0, COUNTER_PREVIEW_LIMIT)
  return (
    <div className="cleanse-counters" title="정제 단계별 적용 건수">
      {visible.map(([step, n]) => (
        <span key={step} className="cleanse-counter">
          {counterLabel(catalog, step, sources)} {formatNumber(n)}
        </span>
      ))}
      {hidden > 0 && (
        <button
          type="button"
          className="cleanse-counter-more"
          aria-expanded={expanded}
          onClick={() => setExpanded((v) => !v)}
        >
          {expanded ? '접기' : `+${hidden} 더 보기`}
        </button>
      )}
    </div>
  )
}

export function CleansingGrid({ siloData }: CleansingGridProps) {
  return (
    <div className="cleanse-grid">
      {siloData.map((d) => {
        const complete = d.cleansePct >= 100
        const liveState = d.cleanseStatus ? SHARD_STATE_META[d.cleanseStatus] : null
        return (
          <div key={d.siloId} className="glass-panel cleanse-card">
            <div className="cleanse-card-head">
              <h4>{d.name}</h4>
              <span className="cleanse-shards">
                <i className="fa-solid fa-layer-group" /> {d.shardCount} 샤드
              </span>
            </div>
            <div className="cleanse-records">
              원본 레코드 <strong>{formatNumber(d.records)}</strong> 건
            </div>
            <div className="cleanse-progress-row">
              <span className="cleanse-label">{liveState ? '실행 단계 진행률' : '정제율'}</span>
              <span className={`cleanse-pct ${cleanseClass(d.cleansePct)}`}>{d.cleansePct}%</span>
            </div>
            <div className="silo-bar-track">
              <div
                className={`silo-bar-fill${complete ? ' done' : ''}`}
                style={{ width: `${d.cleansePct}%` }}
              />
            </div>
            {liveState && (
              <>
                <div className="cleanse-progress-row">
                  <span className={`dep-state-badge ${liveState.cls}`}>{liveState.label}</span>
                </div>
                {d.stepCounters && Object.keys(d.stepCounters).length > 0 && (
                  <CounterList counters={d.stepCounters} />
                )}
              </>
            )}
          </div>
        )
      })}
    </div>
  )
}
