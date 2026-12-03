import { describe, expect, test } from 'vitest'
import type { ResourceUsageSummary, SiloRegistrationApi } from '@/api/client'
import { mapRegisteredSilos } from '@/lib/siloResources'
import { formatStorageConfig } from '@/lib/storage'

const registered: SiloRegistrationApi[] = [
  { silo_id: 'silo-1', label: 'a', base_url: 'tcp://silo-1:2375', collect_interval_seconds: 15 },
  { silo_id: 'silo-2', label: 'b', base_url: 'tcp://silo-2:2375', collect_interval_seconds: 15 },
]
const usage = (silo_id: string, extra: Partial<ResourceUsageSummary> = {}): ResourceUsageSummary => ({
  silo_id, cpu_pct: null, mem_pct: null, disk_pct: null, gpu_pct: null,
  last_sample_at: '2026-12-03T00:00:00Z', over_budget: false, ...extra,
})

describe('silo storage configuration on screen', () => {
  test("a sample without storage (older silo SDK) shows '-', a measured one shows its values", () => {
    const [older, measured] = mapRegisteredSilos(registered, [
      usage('silo-1'),
      usage('silo-2', { storage: { datanodes: 1, disks: 2, blocks: 9 } }),
    ], [], [])

    expect(older.storage).toBeNull()
    expect(formatStorageConfig(older.storage)).toBe('데이터노드 - · 디스크 - · 블록 -')
    expect(formatStorageConfig(measured.storage)).toBe('데이터노드 1 · 디스크 2 · 블록 9')
  })
})
