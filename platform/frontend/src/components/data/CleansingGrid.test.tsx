import { beforeAll, describe, expect, test, vi } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import type { StepCatalogApi } from '@/api/client'
import contractJson from '../../../../backend/tests/contracts/cleaning_steps.json'
import { CleansingGrid, COUNTER_PREVIEW_LIMIT, CounterList } from '@/components/data/CleansingGrid'
import { RECIPE_STEP_CODES, cachedStepCatalog, counterLabel, counterSourceNumbers, loadStepCatalog } from '@/lib/recipes'
import type { SiloData } from '@/types/simulation'

vi.mock('@/api/client', async (actual) => ({
  ...(await actual<typeof import('@/api/client')>()),
  listCleaningSteps: async () => contractJson as StepCatalogApi[],
}))

/** HVC 정제 샤드가 보고하는 것과 같은 `<step>.<항목>[.<세부>]` 키 묶음 (실측 순서 그대로) */
const HVC_COUNTERS: Record<string, number> = {
  'map_schema.cast_failed': 4,
  map_schema: 639,
  'map_schema.rows.period_a': 189,
  'map_schema.rows.period_b': 150,
  'map_schema.rows.entity': 300,
  'union_sources.in.period_a': 189,
  'union_sources.duplicates.within': 9,
  'union_sources.duplicates.cross': 30,
  'union_sources.out': 300,
  'join_sources.excluded.left_only': 15,
  'join_sources.matched': 285,
  'parse_records.in': 429,
  'parse_records.conversion_failed': 5,
  'parse_records.conversion_failed.cast_failed': 1,
  'parse_records.conversion_failed.unknown_unit': 2,
  'parse_records.conversion_failed.unknown_code': 2,
  'reconcile.conflicts': 51,
  'reconcile.resolved.priority': 11,
  'reconcile.resolved.latest': 29,
  'reconcile.resolved.tolerance': 7,
  'reconcile.unresolved': 4,
  'validate_schema.excluded.missing': 32,
  'validate_schema.excluded.out_of_range': 6,
  'validate_schema.out': 1068,
}

const silo = (overrides: Partial<SiloData> = {}): SiloData => ({
  siloId: 1,
  name: 'silo-1',
  cleansePct: 100,
  shardCount: 1,
  records: 1068,
  cleanseStatus: 'completed',
  stepCounters: HVC_COUNTERS,
  ...overrides,
})

/** 렌더 결과에서 카운터 칩의 텍스트만 순서대로 뽑는다 (태그 제거) */
function counterChips(html: string): string[] {
  const block = html.match(/<div class="cleanse-counters"[^>]*>(.*?)<\/div>/)?.[1] ?? ''
  return block
    .split('<button')[0]
    .split('<span class="cleanse-counter">')
    .slice(1)
    .map((chip) => chip.replace(/<[^>]+>/g, ''))
}

describe('CleansingGrid step counters', () => {
  beforeAll(async () => {
    await loadStepCatalog() // 실서버에서 받은 것과 같은 설명표를 기억시켜 첫 그리기부터 한글 이름이 나오게 한다
  })

  test('renders the first counters as chips in the given order and folds the rest behind "더 보기"', () => {
    const html = renderToStaticMarkup(<CleansingGrid siloData={[silo()]} />)
    const chips = counterChips(html)

    expect(chips).toEqual(
      Object.entries(HVC_COUNTERS)
        .slice(0, COUNTER_PREVIEW_LIMIT)
        .map(([step, n]) => `${counterLabel(cachedStepCatalog(), step, counterSourceNumbers(cachedStepCatalog(), Object.keys(HVC_COUNTERS)))} ${n.toLocaleString('ko-KR')}`),
    )
    expect(html).toContain(`+${24 - COUNTER_PREVIEW_LIMIT} 더 보기`)
    expect(html).toContain('aria-expanded="false"')
  })

  test('few counters show all chips without a "더 보기" button, and the job table uses the same chips', () => {
    const html = renderToStaticMarkup(<CounterList counters={{ 'dedupe': 1, cast: 2 }} />)
    expect(counterChips(html)).toEqual(['중복 제거 · 제거 행 수 1', '자료형 변환 · 변환 건수 2'])
    expect(html).not.toContain('더 보기')
    expect(renderToStaticMarkup(<CounterList counters={{}} />)).toContain('—')
  })

  test('counters live in a separate wrapping block, not inside the badge row', () => {
    const html = renderToStaticMarkup(<CleansingGrid siloData={[silo()]} />)

    const badgeRow = html.match(/<div class="cleanse-progress-row"><span class="dep-state-badge[^"]*">정제 완료<\/span><\/div>/)
    expect(badgeRow).not.toBeNull()
    expect(badgeRow![0]).not.toContain('cleanse-counter')

    const block = html.match(/<div class="cleanse-counters"[^>]*>/)
    expect(block).not.toBeNull()
    expect(html.indexOf('cleanse-counters')).toBeGreaterThan(html.indexOf('정제 완료'))
  })

  test('chips show deck step names, never step codes, and hide source table codes in per-source counters', () => {
    const html = renderToStaticMarkup(<CleansingGrid siloData={[silo()]} />)

    expect(counterChips(html)[0]).toBe('형식 맞춤 · 형식 변환 실패 수 4')
    expect(renderToStaticMarkup(<CounterList counters={{ 'map_schema.rows.period_a': 189 }} />))
      .toContain('형식 맞춤 · 원천별 변환 행 수 · 원천 1 189')
    for (const code of RECIPE_STEP_CODES) expect(html).not.toContain(code)
  })

  test('no counter block when the shard has no counters or no live status', () => {
    const empty = renderToStaticMarkup(<CleansingGrid siloData={[silo({ stepCounters: {} })]} />)
    expect(empty).not.toContain('cleanse-counters')
    expect(empty).toContain('정제 완료')

    const noStatus = renderToStaticMarkup(
      <CleansingGrid siloData={[silo({ cleanseStatus: undefined })]} />,
    )
    expect(noStatus).not.toContain('cleanse-counters')
    expect(noStatus).not.toContain('dep-state-badge')
  })
})
