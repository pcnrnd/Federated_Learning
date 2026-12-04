import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, expect, test, vi } from 'vitest'
import type { DryRunApi, StepCatalogApi } from '@/api/client'
import contractJson from '../../../../backend/tests/contracts/cleaning_steps.json'
import { DryRunPanel } from '@/components/recipes/DryRunPanel'
import { MappingTable } from '@/components/recipes/MappingTable'
import {
  MAPPING_NUMBER_HINT,
  MAPPING_TABLE_HINT,
  RECIPE_STEP_CODES,
  counterLabel,
  dryRunCount,
  mappingRows,
  removeAt,
  replaceAt,
  rowsToMapping,
  toStepCatalog,
} from '@/lib/recipes'

afterEach(() => { vi.unstubAllGlobals(); vi.unstubAllEnvs(); vi.resetModules() })

const catalog = (contractJson as StepCatalogApi[]).map(toStepCatalog)

const mapping = {
  key: '환자번호',
  common_schema: {
    환자번호: { type: 'str' },
    체온: { type: 'float', min: 30, max: 45 },
    나이: { type: 'int', min: 0 },
  },
  sources: {
    병원A: { format: 'table', columns: { pid: '환자번호', temp_f: '체온' }, units: { 체온: 'F' } },
    병원B: {
      format: 'records',
      columns: { id: '환자번호' },
      attribute_field: 'code',
      value_field: 'value',
      attribute_codes: '속성',
    },
  },
  units: { 체온: { F: { scale: 0.5556, offset: -17.78 } } },
  codes: { 속성: { T: '체온' } },
}

test('매핑표를 표로 풀었다가 되돌리면 같은 매핑표다 (표에 없는 원천 설정도 그대로)', () => {
  expect(rowsToMapping(mappingRows(mapping))).toEqual({ mapping, error: null })
})

test('표 편집은 원본을 바꾸지 않고 새 행으로 매핑표를 만든다', () => {
  const rows = mappingRows(mapping)
  const columns = replaceAt(rows.columns, 1, { ...rows.columns[1]!, max: '42' })
  const next = rowsToMapping({ ...rows, columns: removeAt(columns, 2) }).mapping as typeof mapping

  expect(next.common_schema).toEqual({ 환자번호: { type: 'str' }, 체온: { type: 'float', min: 30, max: 42 } })
  expect(mapping.common_schema.체온.max).toBe(45)
  expect(rows.columns).toHaveLength(3)
})

test('빈 이름 행은 건너뛰고, 다 비면 매핑표가 없다', () => {
  const rows = mappingRows(null)
  expect(rowsToMapping(rows)).toEqual({ mapping: null, error: null })
  expect(rowsToMapping({ ...rows, columns: [{ name: ' ', type: 'str', min: '', max: '', rest: {} }] }).mapping).toBeNull()
  const pairs = [{ from: 'pid', to: '' }, { from: 'id', to: '환자번호' }]
  expect(rowsToMapping({ ...rows, sources: [{ name: 'A', format: 'table', pairs, rest: {} }] }).mapping)
    .toEqual({ sources: { A: { format: 'table', columns: { id: '환자번호' } } } })
})

test('숫자가 아닌 범위와 형식이 틀린 단위표는 안내만 하고 매핑표를 만들지 않는다', () => {
  const rows = mappingRows(mapping)
  const bad = replaceAt(rows.columns, 1, { ...rows.columns[1]!, min: '삼십' })
  expect(rowsToMapping({ ...rows, columns: bad })).toEqual({ mapping: null, error: MAPPING_NUMBER_HINT })
  expect(rowsToMapping({ ...rows, units: '[1]' })).toEqual({ mapping: null, error: MAPPING_TABLE_HINT })
  expect(rowsToMapping({ ...rows, codes: '{' })).toEqual({ mapping: null, error: MAPPING_TABLE_HINT })
})

test('매핑표 편집기는 한글 칸 이름만 보이고 내부 이름은 화면에 없다', () => {
  const html = renderToStaticMarkup(<MappingTable mapping={mapping} editable hint={null} onMapping={() => {}} />)
  const text = visibleText(html)
  for (const label of ['결합 키', '공통 컬럼', '형식', '최솟값', '최댓값', '원천 컬럼', '단위표', '코드표', '기록']) {
    expect(text).toContain(label)
  }
  expect(html).toContain('value="병원A"')
  expect(html).toContain('<option value="환자번호" selected="">환자번호</option>')
  for (const internal of ['common_schema', 'sources', 'format', 'columns', 'records', 'float']) {
    expect(text).not.toContain(internal)
  }
  assertNoStepCodes(html)
})

test('시험 실행 결과는 사일로별 건수만, 1~9건은 10 미만으로, 오류는 한글 문장으로 보인다', () => {
  const result: DryRunApi = {
    dry_run_id: 'dryrun-abc',
    status: 'failed',
    silos: [
      { silo_id: 'silo-1', status: 'completed', rows_in: 1200, rows_out: -1, step_counters: { drop_nulls: -1, 'union_sources.in.병원A': 40, 'parse_records.conversion_failed.bad_value': 12 }, error: null },
      { silo_id: 'silo-2', status: 'failed', rows_in: null, rows_out: null, step_counters: {}, error: 'input_missing' },
      { silo_id: 'silo-3', status: 'no_reply', rows_in: null, rows_out: null, step_counters: {}, error: null },
    ],
  }
  const html = renderToStaticMarkup(<DryRunPanel name="병원" version="1.0.0" catalog={catalog} initial={result} />)
  const text = visibleText(html)

  expect(text).toContain('1,200')
  expect(text).toContain('결측 행 제거 · 제거 행 수 10 미만')
  expect(text).toContain('수평 결합 · 원천별 입력 행 수 · 원천 1 40')
  expect(text).toContain('기록 변환 · 사유별 변환 실패 수 12')
  expect(text).toContain('데이터셋을 찾지 못했습니다.')
  expect(text).toContain('회신 없음')
  expect(text).not.toMatch(/input_missing|bad_value|dryrun-/)
  assertNoStepCodes(html)
})

test('건수 표시: 0은 0, 가린 값은 10 미만, 없으면 -', () => {
  expect([0, -1, 10, null].map(dryRunCount)).toEqual(['0', '10 미만', '10', '-'])
  expect(counterLabel(catalog, 'dedupe')).toBe('중복 제거 · 제거 행 수')
})

test('시험 실행 제출·조회 경로와 본문', async () => {
  vi.stubEnv('VITE_API_BASE', 'http://central')
  const calls: { url: string; method: string; body: unknown }[] = []
  vi.stubGlobal('fetch', vi.fn(async (url: string, init: RequestInit) => {
    calls.push({ url, method: init.method ?? 'GET', body: init.body ? JSON.parse(init.body as string) : null })
    return new Response(JSON.stringify({ dry_run_id: 'dryrun-1', status: 'running', silos: [] }))
  }))
  const { getCleaningDryRun, startCleaningDryRun } = await import('@/api/client')

  await startCleaningDryRun('병원/a', '1.0.0', 'g1', 'patients')
  await getCleaningDryRun('병원/a', '1.0.0', 'dryrun-1')

  const base = 'http://central/api/cleaning-recipes/%EB%B3%91%EC%9B%90%2Fa/1.0.0/dry-runs'
  expect(calls).toEqual([
    { url: base, method: 'POST', body: { group_id: 'g1', dataset_label: 'patients' } },
    { url: `${base}/dryrun-1`, method: 'GET', body: null },
  ])
})

function assertNoStepCodes(html: string) {
  for (const code of RECIPE_STEP_CODES) expect(html, code).not.toContain(code)
  expect(html).not.toMatch(/제약|한계|sha256|fingerprint/)
}

function visibleText(html: string): string {
  return html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')
}
