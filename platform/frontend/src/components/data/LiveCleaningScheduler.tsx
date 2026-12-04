import { useCleaningJobResults } from '@/hooks/useCleaningJobResults'
import { groupDisplayName } from '@/lib/siloResources'
import { CleaningFields } from '@/components/recipes/CleaningFields'
import { CLEANING_STATUS_LABEL as STATUS } from '@/lib/screenLabels'
import { useDataStore } from '@/store/useDataStore'
import { useSiloStore } from '@/store/useSiloStore'

export function LiveCleaningScheduler() {
  const state = useDataStore()
  const jobs = useCleaningJobResults()
  const groups = useSiloStore((s) => s.groups)
  return <div className="job-scheduler">
    <p className="desc">서버에 저장된 시각과 의존 조건에 따라 사일로의 로컬 원천을 정제합니다. 진행률은 완료한 실행 단계 기준입니다.</p>
    {state.liveError && <p role="alert" className="text-red">{state.liveError}</p>}
    <form className="silo-register-form" onSubmit={(event) => { event.preventDefault(); void state.createLiveJob() }}>
      <CleaningFields idPrefix="live-cleaning" values={state.liveDraft} disabled={state.livePending} onPatch={state.patchLiveDraft} />
      <label className="control-group">대상 그룹<select className="model-input" value={state.liveDraft.group_id} onChange={(event) => state.patchLiveDraft({ group_id: event.target.value })}>
        <option value="">그룹 선택</option>{groups.map((g) => <option key={g.group_id} value={g.group_id}>{groupDisplayName(g)}</option>)}
      </select></label>
      <button className="btn btn-primary" disabled={state.livePending} type="submit">정제 예약 저장</button>
    </form>
    {jobs.map((job) => <div className="glass-panel content-card" key={job.jobId}>
      <p><strong>{job.jobId}</strong> · {job.occurrence}회차 / 재예약 {job.generation} · {STATUS[job.status]} · 단계 진행 {job.progress}%</p>
      <p>실행 시각: {job.scheduledAt ? new Date(job.scheduledAt).toLocaleString() : '즉시'} · 주기: {job.intervalSeconds ? `${job.intervalSeconds}초` : '1회'} · 선행: {job.dependsOn?.join(', ') || '없음'}</p>
      <p>{job.attempts}</p>{job.errors?.map((error) => <p className="text-red" key={error}>{error}</p>)}
      <button className="model-action" type="button" disabled={state.livePending} onClick={() => void state.rescheduleLiveJob(job.jobId, new Date().toISOString())}>현재 시각으로 재예약</button>
      <label>재예약 시각<input className="model-input" type="datetime-local" value={state.liveDraft[`reschedule:${job.jobId}`] ?? ''} onChange={(event) => state.patchLiveDraft({ [`reschedule:${job.jobId}`]: event.target.value })} /></label>
      <button className="model-action" type="button" disabled={state.livePending || !state.liveDraft[`reschedule:${job.jobId}`]} onClick={() => void state.rescheduleLiveJob(job.jobId, state.liveDraft[`reschedule:${job.jobId}`])}>지정 시각으로 재예약</button>
    </div>)}
  </div>
}
