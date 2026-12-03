import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ApiStatusError } from '@/api/client'
import {
  DUPLICATE_VERSION_MESSAGE,
  RECIPE_STEP_CODES,
  canSaveRecipe,
  compareSemver,
  draftFromRecipe,
  emptyRecipeDraft,
  formatRegisteredAt,
  invalidateRecipeCatalog,
  isSemver,
  parseRecipeDocument,
  recipeFileName,
  recipeNames,
  recipeSaveFailure,
  recipeVersions,
  recipeWriteBody,
  suggestNextVersion,
  summarizeRecipes,
  visibleRecipeMessage,
  type RecipeRecord,
} from '@/lib/recipes'

const sample = (version: string, steps: number, createdAt: string): RecipeRecord => ({
  name: '병원',
  version,
  description: '공통 정제',
  steps: Array.from({ length: steps }, () => ({ type: 'drop_nulls', params: { columns: ['id'] } })),
  createdAt,
  mapping: null,
})

beforeEach(() => {
  invalidateRecipeCatalog()
  vi.resetModules()
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.unstubAllEnvs()
  invalidateRecipeCatalog()
})

test('최신 버전은 숫자 기준이며 단계 수와 등록 시각은 그 버전의 값이다', () => {
  const summaries = summarizeRecipes([
    sample('1.2.0', 2, '2026-01-01T00:00:00Z'),
    sample('1.10.0', 4, '2026-06-01T00:00:00Z'),
    sample('1.9.0', 3, '2026-05-01T00:00:00Z'),
    { ...sample('1.0.0', 1, '2026-02-01T00:00:00Z'), name: '의원' },
  ])
  expect(summaries.map((item) => item.name)).toEqual(['병원', '의원'])
  expect(summaries[0]).toMatchObject({ latestVersion: '1.10.0', stepCount: 4, createdAt: '2026-06-01T00:00:00Z' })
  expect(compareSemver('1.10.0', '1.9.0')).toBeGreaterThan(0)
})

test('다음 버전은 패치만 올리고 세 자리가 아니면 비운다', () => {
  expect(suggestNextVersion('1.2.9')).toBe('1.2.10')
  expect(suggestNextVersion('1.0')).toBe('')
  expect(isSemver('01.2.3')).toBe(true)
})

test('JSON 문서는 단계를 유지하고 화면용 요약에는 단계 코드를 넣지 않는다', () => {
  const parsed = parseRecipeDocument({
    name: ' 병원 ',
    version: '1.0.0',
    description: '공통',
    steps: [{ type: 'drop_nulls', params: { columns: ['id'] } }],
    mapping: { key: 'id' },
  })
  expect(parsed.ok).toBe(true)
  if (!parsed.ok) return
  expect(recipeWriteBody(parsed.draft).steps[0]?.type).toBe('drop_nulls')
  expect(recipeWriteBody(parsed.draft).mapping).toEqual({ key: 'id' })
  expect(recipeFileName(parsed.draft.name, parsed.draft.version)).toBe('병원-1.0.0.json')
  const summary = summarizeRecipes([{ ...parsed.draft, createdAt: '2026-12-03T00:00:00Z' }])
  expect(JSON.stringify(summary)).not.toContain('drop_nulls')
})

test('잘못된 JSON은 단계 코드 없이 거절한다', () => {
  const result = parseRecipeDocument({ name: '병원', version: '1', steps: [] })
  expect(result.ok).toBe(false)
  if (result.ok) return
  expect(result.message).toContain('이름')
  for (const code of RECIPE_STEP_CODES) expect(result.message).not.toContain(code)
})

test('409는 버전 칸, 단계 코드가 섞인 오류는 일반 안내로 바꾼다', () => {
  expect(recipeSaveFailure(new ApiStatusError(409, "'병원@1.0.0'은 이미 등록됨"))).toEqual({
    field: 'version',
    message: DUPLICATE_VERSION_MESSAGE,
    hints: [],
  })
  expect(recipeSaveFailure(new ApiStatusError(400, '입력값을 확인한 뒤 다시 시도하세요', [
    { stepType: 'drop_nulls', field: 'columns' },
  ])).hints[0]).toMatchObject({ field: 'columns', message: '이 값을 확인해 주세요.' })
  const leaked = recipeSaveFailure(new ApiStatusError(400, "'drop_nulls' 누락 필수 파라미터"))
  expect(leaked.field).toBe('form')
  expect(leaked.message).not.toContain('drop_nulls')
  expect(visibleRecipeMessage(new Error('VITE_API_BASE가 설정되지 않았습니다'), '연결을 확인하세요')).toBe('연결을 확인하세요')
})

test('저장은 이름·세 자리 버전·단계가 있을 때만 되고 복사는 단계를 새로 만든다', () => {
  expect(canSaveRecipe(emptyRecipeDraft())).toBe(false)
  const source = sample('1.0.0', 1, '2026-01-01T00:00:00Z')
  const copied = draftFromRecipe(source)
  expect(copied.version).toBe('1.0.1')
  expect(canSaveRecipe(copied)).toBe(true)
  expect(copied.steps[0]).not.toBe(source.steps[0])
  expect(copied.steps[0]?.params).not.toBe(source.steps[0]?.params)
})

test('이름별 버전은 최신순이다', () => {
  const recipes = [sample('1.0.0', 1, '2026-01-01T00:00:00Z'), sample('1.2.0', 1, '2026-03-01T00:00:00Z')]
  expect(recipeNames(recipes)).toEqual(['병원'])
  expect(recipeVersions(recipes, '병원')).toEqual(['1.2.0', '1.0.0'])
  expect(formatRegisteredAt('2026-12-03T00:28:00Z')).toContain('2026')
})

test('목록 조회는 정제 규칙 경로를 한 번 호출하고 같은 기억을 재사용한다', async () => {
  vi.stubEnv('VITE_API_BASE', 'http://central')
  const fetchMock = vi.fn(async (url: string) => {
    if (!url.endsWith('/api/cleaning-recipes')) throw new Error('wrong path')
    return new Response(JSON.stringify([
      { name: '병원', version: '1.0.0', description: '', steps: [{ type: 'dedupe', params: { keys: ['id'] } }], created_at: '2026-01-01T00:00:00Z' },
    ]))
  })
  vi.stubGlobal('fetch', fetchMock)
  const { loadRecipeCatalog: loadFresh } = await import('@/lib/recipes')
  const first = await loadFresh(true)
  const second = await loadFresh()
  expect(first).toHaveLength(1)
  expect(second).toBe(first)
  expect(fetchMock).toHaveBeenCalledTimes(1)
  expect(String(fetchMock.mock.calls[0]?.[0])).toBe('http://central/api/cleaning-recipes')
})
