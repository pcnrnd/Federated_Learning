import { useSiloName } from '@/hooks/useSiloName'
import { useEffect, useState } from 'react'
import { getCleaningDryRun, startCleaningDryRun, type DryRunApi } from '@/api/client'
import {
  counterLabel,
  counterSourceNumbers,
  dryRunCount,
  dryRunErrorMessage,
  dryRunStatusLabel,
  visibleRecipeMessage,
  type StepCatalogEntry,
} from '@/lib/recipes'

const POLL_MS = 3000
const START_FALLBACK = '시험 실행을 시작하지 못했습니다. 잠시 뒤 다시 눌러 주세요.'

interface DryRunPanelProps {
  name: string
  version: string
  catalog: readonly StepCatalogEntry[]
  /** 처음 그릴 결과. 화면 시험용이다. */
  initial?: DryRunApi | null
}

/** 저장된 규칙을 그룹 사일로에서 저장 없이 돌려 단계별 건수만 본다. */
export function DryRunPanel({ name, version, catalog, initial = null }: DryRunPanelProps) {
  const siloName = useSiloName()
  const [groupId, setGroupId] = useState('')
  const [dataset, setDataset] = useState('')
  const [result, setResult] = useState<DryRunApi | null>(initial)
  const [error, setError] = useState<string | null>(null)
  const [pending, setPending] = useState(false)
  const running = result?.status === 'running'

  useEffect(() => {
    if (!result || result.status !== 'running') return
    const timer = setTimeout(() => {
      getCleaningDryRun(name, version, result.dry_run_id)
        .then(setResult)
        .catch((reason: unknown) => setError(visibleRecipeMessage(reason, '결과를 불러오지 못했습니다.')))
    }, POLL_MS)
    return () => clearTimeout(timer)
  }, [name, version, result])

  const start = async () => {
    setPending(true)
    setError(null)
    try {
      setResult(await startCleaningDryRun(name, version, groupId.trim(), dataset.trim()))
    } catch (reason) {
      setError(visibleRecipeMessage(reason, START_FALLBACK))
    } finally {
      setPending(false)
    }
  }

  return (
    <section className="control-group" aria-label="시험 실행">
      <p className="data-subhead">시험 실행</p>
      <div className="action-btn-row">
        <label className="control-group" htmlFor="dry-run-group">
          사일로 그룹
          <input id="dry-run-group" className="model-input" value={groupId} disabled={pending || running} onChange={(event) => setGroupId(event.target.value)} />
        </label>
        <label className="control-group" htmlFor="dry-run-dataset">
          데이터셋
          <input id="dry-run-dataset" className="model-input" value={dataset} disabled={pending || running} onChange={(event) => setDataset(event.target.value)} />
        </label>
        <button type="button" className="model-action" disabled={pending || running || !groupId.trim() || !dataset.trim()} onClick={() => void start()}>
          시험 실행
        </button>
      </div>
      {error ? <p className="text-red" role="alert">{error}</p> : null}
      {result ? <p className="desc">상태: {dryRunStatusLabel(result.status)}</p> : null}
      {result?.silos.map((silo) => {
        const sources = counterSourceNumbers(catalog, Object.keys(silo.step_counters))
        return (
          <div key={silo.silo_id} className="model-table-wrapper">
            <table className="model-table" aria-label={`${siloName(silo.silo_id)} 건수`}>
              <caption>{siloName(silo.silo_id)} · {dryRunStatusLabel(silo.status)}</caption>
              <tbody>
                {silo.status === 'failed' ? (
                  <tr><td colSpan={2}>{dryRunErrorMessage(silo.error)}</td></tr>
                ) : null}
                {silo.status === 'completed' ? (
                  <>
                    <tr><th scope="row">들어온 행</th><td>{dryRunCount(silo.rows_in)}</td></tr>
                    <tr><th scope="row">남은 행</th><td>{dryRunCount(silo.rows_out)}</td></tr>
                    {Object.entries(silo.step_counters).map(([key, value]) => (
                      <tr key={key}><th scope="row">{counterLabel(catalog, key, sources)}</th><td>{dryRunCount(value)}</td></tr>
                    ))}
                  </>
                ) : null}
              </tbody>
            </table>
          </div>
        )
      })}
    </section>
  )
}
