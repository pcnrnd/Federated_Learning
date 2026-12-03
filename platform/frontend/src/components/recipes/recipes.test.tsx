import { renderToStaticMarkup } from 'react-dom/server'
import { expect, test } from 'vitest'
import { CleaningFields } from '@/components/recipes/CleaningFields'
import { RecipeEditor } from '@/components/recipes/RecipeEditor'
import { RecipeList } from '@/components/recipes/RecipeList'
import { DUPLICATE_VERSION_MESSAGE, RECIPE_STEP_CODES, formatRegisteredAt, type RecipeRecord } from '@/lib/recipes'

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
