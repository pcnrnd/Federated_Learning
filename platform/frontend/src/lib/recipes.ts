/**
 * 정제 규칙 화면·작업 폼이 공유하는 목록 정리, 파일 해석, 저장 오류 문구.
 * 단계 코드는 서버로 보내는 문서에만 두고 화면 문구에는 넣지 않는다.
 */

import {
  ApiStatusError,
  getCleaningRecipe,
  listCleaningRecipeVersions,
  listCleaningRecipes,
  listCleaningSteps,
  registerCleaningRecipe,
  type CleaningErrorHint,
  type CleaningRecipeApi,
  type CleaningRecipeWriteApi,
  type StepCatalogApi,
} from '@/api/client'

/** 화면 문구에 그대로 두면 안 되는 단계 코드. 메시지 거름과 화면 시험이 함께 쓴다. */
export const RECIPE_STEP_CODES = [
  'drop_nulls',
  'clip_outliers',
  'dedupe',
  'cast',
  'normalize',
  'trim_whitespace',
  'lowercase',
  'regex_filter',
  'map_schema',
  'validate_schema',
  'union_sources',
  'join_sources',
  'parse_records',
  'reconcile',
] as const

const STEP_CODE_PATTERN = new RegExp(`(?:^|[^A-Za-z0-9_])(?:${RECIPE_STEP_CODES.join('|')})(?:[^A-Za-z0-9_]|$)`)

/** 같은 이름·버전이 이미 있을 때 버전 칸 옆에 보이는 안내. */
export const DUPLICATE_VERSION_MESSAGE = '같은 이름과 버전으로 이미 등록된 규칙이 있습니다.'

export interface RecipeStep {
  type: string
  params: Record<string, unknown>
}

export interface RecipeRecord {
  name: string
  version: string
  description: string
  steps: RecipeStep[]
  createdAt: string
  mapping: Record<string, unknown> | null
}

export interface RecipeSummary {
  name: string
  latestVersion: string
  stepCount: number
  createdAt: string
}

export interface RecipeDraft {
  name: string
  version: string
  description: string
  steps: RecipeStep[]
  mapping: Record<string, unknown> | null
}

export type RecipeParseResult =
  | { ok: true; draft: RecipeDraft }
  | { ok: false; message: string }

export const PARAM_FIELD_HINT = '이 값을 확인해 주세요.'
export const MAPPING_FIELD_HINT = '매핑표를 확인해 주세요.'

export interface StepParamSpec {
  name: string
  label: string
  type: 'column' | 'columns' | 'table' | 'tables' | 'source' | 'sources' | 'number' | 'text' | 'choice'
  required: boolean
  default: unknown
  allowed: { value: string; label: string }[] | null
}

export interface StepCatalogEntry {
  type: string
  label: string
  groupLabel: string
  needsMapping: boolean
  params: StepParamSpec[]
}

export interface RecipeFieldHint {
  stepType: string | null
  field: string
  message: string
}

export type RecipeSaveFailure = { field: 'version' | 'form'; message: string; hints: RecipeFieldHint[] }

const IMPORT_MESSAGE = '규칙 파일을 확인한 뒤 다시 가져오세요. 이름, 버전, 단계가 있어야 합니다.'
const SAVE_FALLBACK = '규칙을 저장하지 못했습니다. 입력값을 확인한 뒤 다시 시도하세요.'
const LOAD_FALLBACK = '규칙을 불러오지 못했습니다. 연결 상태를 확인하세요.'

let catalogCache: RecipeRecord[] | null = null
let catalogRequest: Promise<RecipeRecord[]> | null = null

/** 서버 응답을 화면이 다루는 규칙 레코드로 복사한다. */
export function toRecipeRecord(api: CleaningRecipeApi): RecipeRecord {
  return {
    name: api.name,
    version: api.version,
    description: api.description ?? '',
    steps: (api.steps ?? []).map((step) => ({
      type: step.type,
      params: cloneParams(step.params),
    })),
    createdAt: api.created_at ?? '',
    mapping: api.mapping ? cloneRecord(api.mapping) : null,
  }
}

/** 세 자리 숫자 버전인지 확인한다. */
export function isSemver(version: string): boolean {
  const parts = version.split('.')
  return parts.length === 3 && parts.every((part) => /^\d+$/.test(part))
}

/** 버전을 숫자로 비교한다. 1.10이 1.9보다 크다. */
export function compareSemver(left: string, right: string): number {
  const a = left.split('.').map((part) => Number(part))
  const b = right.split('.').map((part) => Number(part))
  for (let index = 0; index < 3; index += 1) {
    const delta = (a[index] ?? 0) - (b[index] ?? 0)
    if (delta !== 0) return delta
  }
  return 0
}

/** 패치 번호를 하나 올린 다음 버전을 제안한다. 버전이 세 자리가 아니면 빈 문자열이다. */
export function suggestNextVersion(version: string): string {
  if (!isSemver(version)) return ''
  const [major, minor, patch] = version.split('.').map((part) => Number(part))
  return `${major}.${minor}.${patch + 1}`
}

/** 이름마다 가장 높은 버전 한 줄로 목록을 접는다. */
export function summarizeRecipes(recipes: readonly RecipeRecord[]): RecipeSummary[] {
  const latest = new Map<string, RecipeRecord>()
  for (const recipe of recipes) {
    const current = latest.get(recipe.name)
    if (!current || compareSemver(recipe.version, current.version) > 0) latest.set(recipe.name, recipe)
  }
  return [...latest.values()]
    .map((recipe) => ({
      name: recipe.name,
      latestVersion: recipe.version,
      stepCount: recipe.steps.length,
      createdAt: recipe.createdAt,
    }))
    .sort((left, right) => left.name.localeCompare(right.name, 'ko'))
}

/** 등록 시각을 화면용 날짜로 바꾼다. 해석하지 못하면 빈 문자열이다. */
export function formatRegisteredAt(iso: string): string {
  const date = new Date(iso)
  if (Number.isNaN(date.getTime())) return ''
  return new Intl.DateTimeFormat('ko-KR', {
    year: 'numeric',
    month: '2-digit',
    day: '2-digit',
    hour: '2-digit',
    minute: '2-digit',
    hour12: false,
  }).format(date)
}

/** 규칙 이름 목록. 같은 이름은 한 번만, 가나다순이다. */
export function recipeNames(recipes: readonly RecipeRecord[]): string[] {
  return [...new Set(recipes.map((recipe) => recipe.name))].sort((left, right) => left.localeCompare(right, 'ko'))
}

/** 한 규칙의 버전을 최신순으로 돌려준다. */
export function recipeVersions(recipes: readonly RecipeRecord[], name: string): string[] {
  return recipes
    .filter((recipe) => recipe.name === name)
    .map((recipe) => recipe.version)
    .sort((left, right) => compareSemver(right, left))
}

/** 아직 단계가 없는 새 규칙 초안이다. */
export function emptyRecipeDraft(): RecipeDraft {
  return { name: '', version: '1.0.0', description: '', steps: [], mapping: null }
}

/** 보고 있는 규칙을 다음 패치 버전 초안으로 복사한다. */
export function draftFromRecipe(recipe: RecipeRecord, version = suggestNextVersion(recipe.version)): RecipeDraft {
  return {
    name: recipe.name,
    version,
    description: recipe.description,
    steps: recipe.steps.map((step) => ({ type: step.type, params: cloneParams(step.params) })),
    mapping: recipe.mapping ? cloneRecord(recipe.mapping) : null,
  }
}

/** 이름·버전·단계가 있어야 저장할 수 있다. */
export function canSaveRecipe(draft: RecipeDraft): boolean {
  const name = draft.name.trim()
  return name.length > 0 && name.length <= 64 && isSemver(draft.version.trim()) && draft.steps.length > 0
}

/** 저장 요청 본문. 매핑표가 없을 때는 그 칸을 빼서 빈 객체를 만들지 않는다. */
export function recipeWriteBody(draft: RecipeDraft): CleaningRecipeWriteApi {
  const body: CleaningRecipeWriteApi = {
    name: draft.name.trim(),
    version: draft.version.trim(),
    description: draft.description,
    steps: draft.steps.map((step) => ({ type: step.type, params: cloneParams(step.params) })),
  }
  if (draft.mapping) body.mapping = cloneRecord(draft.mapping)
  return body
}

/** 내려받을 파일 이름. 화면 경로에 단계 코드를 붙이지 않는다. */
export function recipeFileName(name: string, version: string): string {
  const safe = `${name}-${version}`.replace(/[^\w.\-가-힣]+/g, '_')
  return `${safe || 'recipe'}.json`
}

/** JSON 값에서 규칙 초안을 읽는다. 실패 문구에는 단계 코드를 넣지 않는다. */
export function parseRecipeDocument(value: unknown): RecipeParseResult {
  if (!isRecord(value)) return { ok: false, message: IMPORT_MESSAGE }
  const name = value.name
  const version = value.version
  const description = value.description
  const steps = value.steps
  if (typeof name !== 'string' || name.trim().length === 0 || name.trim().length > 64) {
    return { ok: false, message: IMPORT_MESSAGE }
  }
  if (typeof version !== 'string' || !isSemver(version.trim())) return { ok: false, message: IMPORT_MESSAGE }
  if (description !== undefined && typeof description !== 'string') return { ok: false, message: IMPORT_MESSAGE }
  if (!Array.isArray(steps) || steps.length === 0) return { ok: false, message: IMPORT_MESSAGE }
  const parsedSteps: RecipeStep[] = []
  for (const step of steps) {
    if (!isRecord(step) || typeof step.type !== 'string' || step.type.length === 0) {
      return { ok: false, message: IMPORT_MESSAGE }
    }
    if (step.params !== undefined && !isRecord(step.params)) return { ok: false, message: IMPORT_MESSAGE }
    parsedSteps.push({ type: step.type, params: cloneParams(isRecord(step.params) ? step.params : {}) })
  }
  if (value.mapping !== undefined && value.mapping !== null && !isRecord(value.mapping)) {
    return { ok: false, message: IMPORT_MESSAGE }
  }
  return {
    ok: true,
    draft: {
      name: name.trim(),
      version: version.trim(),
      description: typeof description === 'string' ? description : '',
      steps: parsedSteps,
      mapping: isRecord(value.mapping) ? cloneRecord(value.mapping) : null,
    },
  }
}

const PARAM_TYPES = ['column', 'columns', 'table', 'tables', 'source', 'sources', 'number', 'text', 'choice'] as const

/** 설명표 응답에서 화면에 필요한 이름과 칸만 남긴다. */
export function toStepCatalog(api: StepCatalogApi): StepCatalogEntry {
  return {
    type: api.type,
    label: api.label,
    groupLabel: api.group_label,
    needsMapping: api.needs_mapping,
    params: api.params.map((param) => ({
      name: param.name,
      label: param.label,
      type: isParamType(param.type) ? param.type : 'text',
      required: param.required,
      default: param.default ?? null,
      allowed: param.allowed?.map((choice) => ({ value: choice.value, label: choice.label })) ?? null,
    })),
  }
}

/** 설명표 순서를 유지한 채 묶음 제목으로 나눈다. */
export function catalogGroups(entries: readonly StepCatalogEntry[]): { groupLabel: string; steps: StepCatalogEntry[] }[] {
  const groups: { groupLabel: string; steps: StepCatalogEntry[] }[] = []
  for (const entry of entries) {
    const last = groups[groups.length - 1]
    if (!last || last.groupLabel !== entry.groupLabel) groups.push({ groupLabel: entry.groupLabel, steps: [entry] })
    else last.steps.push(entry)
  }
  return groups
}

/** 단계 코드 대신 설명표의 한글 이름을 돌려준다. 표에 없으면 번호만 남긴다. */
export function stepLabel(entries: readonly StepCatalogEntry[], type: string): string {
  return entries.find((entry) => entry.type === type)?.label ?? '단계'
}

/** 기본값이 있는 칸만 채운 새 단계를 만든다. */
export function stepFromCatalog(entry: StepCatalogEntry): RecipeStep {
  const params: Record<string, unknown> = {}
  for (const param of entry.params) {
    if (param.default !== null && param.default !== undefined) params[param.name] = param.default
  }
  return { type: entry.type, params }
}

/** 단계 순서를 한 칸 올리거나 내린다. 끝을 넘기면 같은 순서를 돌려준다. */
export function moveStep(steps: readonly RecipeStep[], index: number, direction: -1 | 1): RecipeStep[] {
  const target = index + direction
  if (target < 0 || target >= steps.length) return [...steps]
  const next = [...steps]
  const current = next[index]
  const swapped = next[target]
  if (!current || !swapped) return next
  next[index] = swapped
  next[target] = current
  return next
}

/** 단계에서 하나를 빼 새 배열을 만든다. */
export function removeStep(steps: readonly RecipeStep[], index: number): RecipeStep[] {
  return steps.filter((_, stepIndex) => stepIndex !== index)
}

/** 단계 목록 끝에 하나를 붙인다. */
export function appendStep(steps: readonly RecipeStep[], step: RecipeStep): RecipeStep[] {
  return [...steps, step]
}

/** 칸에 입력한 글자를 저장 값으로 바꾼다. 비우면 그 칸을 뺀다. */
export function applyParamInput(
  params: Record<string, unknown>,
  spec: StepParamSpec,
  raw: string,
): Record<string, unknown> {
  const next = { ...params }
  const clear = (): Record<string, unknown> => {
    delete next[spec.name]
    return next
  }
  if (spec.type === 'columns' || spec.type === 'tables' || spec.type === 'sources') {
    const items = raw.split(',').map((item) => item.trim()).filter(Boolean)
    if (!items.length) return clear()
    next[spec.name] = items
    return next
  }
  if (spec.type === 'number') {
    if (raw.trim() === '') return clear()
    const value = Number(raw)
    if (!Number.isFinite(value)) return clear()
    next[spec.name] = value
    return next
  }
  if (spec.type === 'choice') {
    const choice = spec.allowed?.[Number(raw)]
    if (!choice) return clear()
    next[spec.name] = choice.value
    return next
  }
  if (raw.trim() === '') return clear()
  next[spec.name] = raw
  return next
}

/** 저장 값을 칸에 보여줄 글자로 바꾼다. 허용값은 목록 번호만 돌려준다. */
export function paramInputValue(params: Record<string, unknown>, spec: StepParamSpec): string {
  const value = params[spec.name]
  if (spec.type === 'columns' || spec.type === 'tables' || spec.type === 'sources') {
    return Array.isArray(value) ? value.filter((item) => typeof item === 'string').join(', ') : ''
  }
  if (spec.type === 'number') return typeof value === 'number' && Number.isFinite(value) ? String(value) : ''
  if (spec.type === 'choice') {
    const index = spec.allowed?.findIndex((choice) => choice.value === value) ?? -1
    return index >= 0 ? String(index) : ''
  }
  return typeof value === 'string' ? value : ''
}

/** 한 단계의 칸 값을 바꾼 새 목록을 만든다. */
export function replaceStepParams(steps: readonly RecipeStep[], index: number, params: Record<string, unknown>): RecipeStep[] {
  return steps.map((step, stepIndex) => (stepIndex === index ? { ...step, params } : step))
}

/** 통합 단계가 하나라도 있으면 매핑표 칸이 필요하다. */
export function draftNeedsMapping(steps: readonly RecipeStep[], entries: readonly StepCatalogEntry[]): boolean {
  const needing = new Set(entries.filter((entry) => entry.needsMapping).map((entry) => entry.type))
  return steps.some((step) => needing.has(step.type))
}

/** 저장 실패를 버전 칸, 설정 칸, 또는 폼 안내로 나눈다. 409만 버전 칸이다. */
export function recipeSaveFailure(error: unknown): RecipeSaveFailure {
  if (error instanceof ApiStatusError && error.status === 409) {
    return { field: 'version', message: DUPLICATE_VERSION_MESSAGE, hints: [] }
  }
  const hints = error instanceof ApiStatusError ? fieldHints(error.hints) : []
  if (hints.length) return { field: 'form', message: '', hints }
  return { field: 'form', message: visibleRecipeMessage(error, SAVE_FALLBACK), hints: [] }
}

function fieldHints(hints: readonly CleaningErrorHint[]): RecipeFieldHint[] {
  return hints.map((hint) => ({
    stepType: hint.stepType,
    field: hint.field,
    message: hint.field === 'mapping' ? MAPPING_FIELD_HINT : PARAM_FIELD_HINT,
  }))
}

function isParamType(value: string): value is StepParamSpec['type'] {
  return (PARAM_TYPES as readonly string[]).includes(value)
}

/** 불러오기 실패를 화면 문장으로 바꾼다. 주소·단계 코드·환경 변수 이름은 빼 둔다. */
export function recipeLoadMessage(error: unknown): string {
  return visibleRecipeMessage(error, LOAD_FALLBACK)
}

/** 오류 문장에 단계 코드나 주소가 있으면 대체 문장을 쓴다. */
export function visibleRecipeMessage(error: unknown, fallback: string): string {
  const message = error instanceof Error ? error.message : ''
  if (!message || !/[가-힣]/.test(message)) return fallback
  if (STEP_CODE_PATTERN.test(message) || /VITE_|\/api\/|https?:|HTTP|제약|한계|[{}<>]/.test(message)) return fallback
  return message
}

/** 규칙 목록을 한 번 가져와 잠시 기억한다. force면 다시 받는다. */
export function loadRecipeCatalog(force = false): Promise<RecipeRecord[]> {
  if (!force && catalogCache) return Promise.resolve(catalogCache)
  if (!force && catalogRequest) return catalogRequest
  catalogRequest = listCleaningRecipes()
    .then((rows) => {
      catalogCache = rows.map(toRecipeRecord)
      catalogRequest = null
      return catalogCache
    })
    .catch((error: unknown) => {
      catalogRequest = null
      throw error
    })
  return catalogRequest
}

/** 규칙을 저장한 뒤 목록 기억을 비운다. */
export function invalidateRecipeCatalog(): void {
  catalogCache = null
}

let stepCache: StepCatalogEntry[] | null = null
let stepRequest: Promise<StepCatalogEntry[]> | null = null

/** 단계 설명표를 한 번 가져와 잠시 기억한다. */
export function loadStepCatalog(force = false): Promise<StepCatalogEntry[]> {
  if (!force && stepCache) return Promise.resolve(stepCache)
  if (!force && stepRequest) return stepRequest
  stepRequest = listCleaningSteps()
    .then((rows) => {
      stepCache = rows.map(toStepCatalog)
      stepRequest = null
      return stepCache
    })
    .catch((error: unknown) => {
      stepRequest = null
      throw error
    })
  return stepRequest
}

/** 한 규칙의 버전 목록을 서버에서 다시 읽는다. */
export async function fetchRecipeVersions(name: string): Promise<RecipeRecord[]> {
  const rows = await listCleaningRecipeVersions(name)
  return rows.map(toRecipeRecord)
}

/** 규칙 한 건을 서버에서 읽는다. */
export async function fetchRecipeDetail(name: string, version: string): Promise<RecipeRecord> {
  return toRecipeRecord(await getCleaningRecipe(name, version))
}

/** 초안을 새 버전으로 등록하고 저장된 레코드를 돌려준다. */
export async function saveRecipe(draft: RecipeDraft): Promise<RecipeRecord> {
  const saved = toRecipeRecord(await registerCleaningRecipe(recipeWriteBody(draft)))
  invalidateRecipeCatalog()
  return saved
}

/** 브라우저에서 규칙 JSON 파일을 내려받게 한다. */
export function triggerRecipeDownload(draft: RecipeDraft): void {
  const json = JSON.stringify(recipeWriteBody(draft), null, 2)
  const blob = new Blob([json], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = recipeFileName(draft.name, draft.version)
  link.click()
  URL.revokeObjectURL(url)
}

/** 배열이 아닌 일반 객체인지 확인한다. */
function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** 단계 매개변수를 복사한다. 없으면 빈 객체다. */
function cloneParams(params: Record<string, unknown> | undefined): Record<string, unknown> {
  return params ? cloneRecord(params) : {}
}

/** 매핑표·매개변수를 원본과 분리해 복사한다. */
function cloneRecord<T extends Record<string, unknown>>(value: T): T {
  return structuredClone(value)
}
