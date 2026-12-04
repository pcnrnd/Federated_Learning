import { useMemo } from 'react'
import { useDataStore } from '@/store/useDataStore'
import { useSiloName } from './useSiloName'

export function useCleaningJobResults() {
  const jobs = useDataStore((state) => state.liveCleaningJobs)
  const siloName = useSiloName()
  return useMemo(() => jobs.map((job) => {
    const shards = job.shards ?? []
    return {
      ...job,
      attempts: shards.map((shard) =>
        `${siloName(shard.siloId)}: ${shard.attempt}회 (${shard.statusLabel})`).join(' · '),
      errors: shards.flatMap((shard) => shard.error ? [`${siloName(shard.siloId)}: ${shard.error}`] : []),
    }
  }), [jobs, siloName])
}
