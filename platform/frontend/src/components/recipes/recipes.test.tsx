import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import type { StepCatalogApi } from '@/api/client'
import contractJson from '../../../../backend/tests/contracts/cleaning_steps.json'
import { CleaningFields } from '@/components/recipes/CleaningFields'
import { RecipeEditor } from '@/components/recipes/RecipeEditor'
import { RecipeList } from '@/components/recipes/RecipeList'
import {
  DUPLICATE_VERSION_MESSAGE,
  PARAM_FIELD_HINT,
  RECIPE_STEP_CODES,
  applyParamInput,
  formatRegisteredAt,
  recipeWriteBody,
  stepFromCatalog,
  toStepCatalog,
  type RecipeRecord,
  type StepCatalogEntry,
  type StepParamSpec,
} from '@/lib/recipes'

const allSteps = RECIPE_STEP_CODES.map((type) => ({ type, params: { column: 'x' } }))

const recipe: RecipeRecord = {
  name: '병원',
  version: '1.10.0',
  description: '공통 정제',
  steps: allSteps,
  createdAt: '2026-06-01T00:00:00Z',
  mapping: { key: 'id' },
}

test('규칙 목록은 이름·최신 버전·단계 수·등록 시각만 보여 주고 단계 코드는 빼 둔다', () => {
  const html = renderToStaticMarkup(
    <RecipeList
      summaries={[{ name: '병원', latestVersion: '1.10.0', stepCount: allSteps.length, createdAt: recipe.createdAt }]}
      selectedName="병원"
      loading={false}
      loadError={null}
      onSelect={() => {}}
      onCreate={() => {}}
    />,
  )
  expect(html).toContain('병원')
  expect(html).toContain('1.10.0')
  expect(html).toContain(String(allSteps.length))
  expect(html).toContain(formatRegisteredAt(recipe.createdAt))
  expect(html).toContain('새 규칙')
  assertNoStepCodes(html)
})

test('빈 목록은 할 일만 안내한다', () => {
  const html = renderToStaticMarkup(
    <RecipeList summaries={[]} selectedName={null} loading={false} loadError={null} onSelect={() => {}} onCreate={() => {}} />,
  )
  expect(html).toContain('새 규칙을 눌러')
  expect(html).not.toContain('제약')
  expect(html).not.toContain('한계')
})

test('규칙 보기와 409 안내는 단계 코드를 화면에 올리지 않는다', () => {
  const html = renderToStaticMarkup(
    <RecipeEditor
      recipe={recipe}
      draft={{ name: '병원', version: '1.10.1', description: '공통 정제', steps: allSteps, mapping: { key: 'id' } }}
      versions={['1.10.0', '1.0.0']}
      pending={false}
      versionError={DUPLICATE_VERSION_MESSAGE}
      formError={null}
      onVersion={() => {}}
      onCopy={() => {}}
      onDraftChange={() => {}}
      onSave={() => {}}
      onExport={() => {}}
      onImport={() => {}}
    />,
  )
  expect(html).toContain('복사해서 새 버전')
  expect(html).toContain('JSON 가져오기')
  expect(html).toContain('JSON 내보내기')
  expect(html).toContain('새 버전으로 저장')
  expect(html).toContain(`단계 ${allSteps.length}개`)
  expect(html).toContain('매핑표를 함께 저장합니다.')
  const versionAt = html.indexOf('id="recipe-version-draft"')
  const messageAt = html.indexOf(DUPLICATE_VERSION_MESSAGE)
  expect(versionAt).toBeGreaterThan(-1)
  expect(messageAt).toBeGreaterThan(versionAt)
  assertNoStepCodes(html)
})

test('작업 폼의 규칙 이름과 버전은 목록에서 고른다', () => {
  const html = renderToStaticMarkup(
    <CleaningFields
      idPrefix="pipe-cleaning"
      values={{ job_id: '', recipe_name: '병원', recipe_version: '1.10.0', dataset_label: '' }}
      disabled={false}
      catalog={[recipe, { ...recipe, version: '1.0.0', steps: allSteps.slice(0, 1) }]}
      onPatch={() => {}}
    />,
  )
  expect(html).toContain('<select id="pipe-cleaning-recipe_name"')
  expect(html).toContain('<select id="pipe-cleaning-recipe_version"')
  expect(html).not.toContain('id="pipe-cleaning-recipe_name" class="model-input" type="text"')
  expect(html).toContain('규칙 이름')
  expect(html).toContain('규칙 버전')
  expect(html).toContain('>병원</option>')
  expect(html).toContain('>1.10.0</option>')
  expect(html).toContain('>1.0.0</option>')
  expect(html).toContain('id="pipe-cleaning-job_id"')
  assertNoStepCodes(html)
})

function assertNoStepCodes(html: string) {
  for (const code of RECIPE_STEP_CODES) {
    expect(html, code).not.toContain(code)
  }
  expect(html).not.toMatch(/제약|한계|sha256|fingerprint/)
}

const contract = contractJson as StepCatalogApi[]
const catalog = contract.map(toStepCatalog)

test('단계 추가는 통합 다음 기본 정제 순이다', () => {
  const html = renderEditor(catalog[0] as StepCatalogEntry, false)
  expect(html.indexOf('통합')).toBeGreaterThan(-1)
  expect(html.indexOf('통합')).toBeLessThan(html.indexOf('기본 정제'))
  expect(html.indexOf('형식 맞춤')).toBeLessThan(html.indexOf('결측 행 제거'))
  expect(html).toContain('위로')
  expect(html).toContain('아래로')
  expect(html).toContain('빼기')
})

test.each(contract)('화면에서 설정·저장·작업 지정: $label', (raw) => {
  const entry = toStepCatalog(raw)
  const html = renderEditor(entry, raw.needs_mapping)
  const text = visibleText(html)
  expect(text).toContain(raw.label)
  expect(text).toContain(raw.group_label)
  for (const param of raw.params) {
    expect(text).toContain(param.label)
    expect(text).toContain(param.required ? '필수' : '선택')
    for (const choice of param.allowed ?? []) {
      expect(text).toContain(choice.label)
      expect(html).not.toContain(choice.value)
    }
    if (param.description) expect(text).not.toContain(param.description)
    expect(word(text, param.name)).toBe(false)
  }
  expect(text).not.toContain(raw.summary)
  expect(text).not.toContain(raw.report_label)
  expect(html).not.toContain(raw.type)
  expect(word(text, raw.group)).toBe(false)
  if (raw.needs_mapping) expect(text).toContain('매핑표')
  else expect(text).not.toContain('매핑표')

  const filled = configuredStep(entry)
  const body = recipeWriteBody({
    name: raw.label,
    version: '1.0.0',
    description: '',
    steps: [filled],
    mapping: raw.needs_mapping ? { 표: '환자' } : null,
  })
  expect(body.steps[0]?.type).toBe(raw.type)
  expect(body.steps).toHaveLength(1)
  if (raw.needs_mapping) expect(body.mapping).toEqual({ 표: '환자' })

  const job = renderToStaticMarkup(
    <CleaningFields
      idPrefix="pipe-cleaning"
      values={{ recipe_name: raw.label, recipe_version: '1.0.0' }}
      disabled={false}
      catalog={[{
        name: raw.label,
        version: '1.0.0',
        description: '',
        steps: [filled],
        createdAt: '2026-06-01T00:00:00Z',
        mapping: null,
      }]}
      onPatch={() => {}}
    />,
  )
  expect(visibleText(job)).toContain(raw.label)
  expect(job).toContain('1.0.0')
  expect(job).not.toContain(raw.type)
})

test('서버가 가리킨 칸 옆에만 안내를 둔다', () => {
  const entry = catalog.find((item) => item.label === '결측 행 제거')
  if (!entry) throw new Error('missing step')
  const html = renderToStaticMarkup(
    <RecipeEditor
      recipe={null}
      draft={{ name: '결측 행 제거', version: '1.0.0', description: '', steps: [configuredStep(entry)], mapping: null }}
      versions={[]}
      pending={false}
      versionError={null}
      formError={null}
      catalog={catalog}
      fieldHints={[{ stepType: entry.type, field: 'columns', message: PARAM_FIELD_HINT }]}
      onVersion={() => {}}
      onCopy={() => {}}
      onDraftChange={() => {}}
      onSave={() => {}}
      onExport={() => {}}
      onImport={() => {}}
    />,
  )
  const text = visibleText(html)
  expect(text.indexOf('열 목록')).toBeLessThan(text.indexOf(PARAM_FIELD_HINT))
  expect(html).not.toContain(entry.type)
})

function renderEditor(entry: StepCatalogEntry, withMapping: boolean) {
  const filled = configuredStep(entry)
  return renderToStaticMarkup(
    <RecipeEditor
      recipe={null}
      draft={{
        name: entry.label,
        version: '1.0.0',
        description: '',
        steps: [filled],
        mapping: withMapping ? { 표: '환자' } : null,
      }}
      versions={[]}
      pending={false}
      versionError={null}
      formError={null}
      catalog={catalog}
      onVersion={() => {}}
      onCopy={() => {}}
      onDraftChange={() => {}}
      onSave={() => {}}
      onExport={() => {}}
      onImport={() => {}}
    />,
  )
}

function configuredStep(entry: StepCatalogEntry) {
  return entry.params.reduce((step, spec) => {
    if (step.params[spec.name] !== undefined) return step
    return { ...step, params: applyParamInput(step.params, spec, sampleRaw(spec)) }
  }, stepFromCatalog(entry))
}

function sampleRaw(spec: StepParamSpec): string {
  if (spec.type === 'choice') return '0'
  if (spec.type === 'number') return '1'
  if (spec.type === 'columns' || spec.type === 'tables' || spec.type === 'sources') return '환자번호'
  return '환자번호'
}

function visibleText(html: string): string {
  return html.replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ')
}

function word(text: string, token: string): boolean {
  return new RegExp(`(?:^|[^A-Za-z0-9_])${token}(?:[^A-Za-z0-9_]|$)`).test(text)
}
