import { describe, expect, test } from 'vitest'
import { formatStorageConfig } from '@/lib/storage'

describe('formatStorageConfig', () => {
  test('shows the measured configuration values', () => {
    expect(formatStorageConfig({ datanodes: 1, disks: 2, blocks: 1234 }))
      .toBe(`데이터노드 1 · 디스크 2 · 블록 ${(1234).toLocaleString()}`)
  })

  test("shows '-' for every value that was not measured", () => {
    expect(formatStorageConfig(undefined)).toBe('데이터노드 - · 디스크 - · 블록 -')
    expect(formatStorageConfig(null)).toBe('데이터노드 - · 디스크 - · 블록 -')
    expect(formatStorageConfig({ datanodes: 1, disks: null, blocks: 0 }))
      .toBe('데이터노드 1 · 디스크 - · 블록 0')
  })
})
