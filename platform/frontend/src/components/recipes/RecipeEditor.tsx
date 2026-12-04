import { DryRunPanel } from '@/components/recipes/DryRunPanel'
import { StepEditor } from '@/components/recipes/StepEditor'
import { canSaveRecipe, type RecipeDraft, type RecipeFieldHint, type RecipeRecord, type StepCatalogEntry } from '@/lib/recipes'

interface RecipeEditorProps {
  recipe: RecipeRecord | null
  draft: RecipeDraft | null
  versions: readonly string[]
  pending: boolean
  versionError: string | null
  formError: string | null
  catalog?: readonly StepCatalogEntry[]
  catalogStatus?: 'loading' | 'ready' | 'error'
  fieldHints?: readonly RecipeFieldHint[]
  onVersion: (version: string) => void
  onCopy: () => void
  onDraftChange: (patch: Partial<RecipeDraft>) => void
  onSave: () => void
  onExport: () => void
  onImport: (file: File) => void
}

/** 오른쪽 규칙 편집. 버전을 고르거나 복사하고, JSON 파일로 넣고 뺀다. */
export function RecipeEditor({
  recipe,
  draft,
  versions,
  pending,
  versionError,
  formError,
  catalog = [],
  catalogStatus = 'ready',
  fieldHints = [],
  onVersion,
  onCopy,
  onDraftChange,
  onSave,
  onExport,
  onImport,
}: RecipeEditorProps) {
  const editing = draft !== null
  const stepCount = draft?.steps.length ?? recipe?.steps.length ?? 0
  const hasMapping = Boolean(draft?.mapping ?? recipe?.mapping)
  const canExport = (draft?.steps.length ?? 0) > 0 || (recipe?.steps.length ?? 0) > 0
  const versionChoices = recipe && !versions.includes(recipe.version) ? [recipe.version, ...versions] : versions

  if (!recipe && !draft) {
    return (
      <section className="glass-panel content-card" aria-label="규칙 편집">
        <div className="card-header"><h3>규칙 편집</h3></div>
        <div className="card-body">
          <p className="deploy-empty">왼쪽에서 규칙을 고르거나 새 규칙을 누르세요.</p>
        </div>
      </section>
    )
  }

  return (
    <section className="glass-panel content-card" aria-label="규칙 편집">
      <div className="card-header"><h3>규칙 편집</h3></div>
      <div className="card-body">
        <div className="model-form-grid">
          {recipe ? (
            <label className="control-group" htmlFor="recipe-version-select">
              버전
              <select
                id="recipe-version-select"
                className="model-input"
                value={recipe.version}
                disabled={pending}
                onChange={(event) => onVersion(event.target.value)}
              >
                {versionChoices.map((version) => (
                  <option key={version} value={version}>{version}</option>
                ))}
              </select>
            </label>
          ) : null}
          <div className="control-group">
            <span className="desc">파일</span>
            <div className="action-btn-row">
              <button type="button" className="model-action" disabled={!recipe || pending} onClick={onCopy}>복사해서 새 버전</button>
              <label className="model-action" htmlFor="recipe-import">JSON 가져오기</label>
              <input
                id="recipe-import"
                type="file"
                accept="application/json,.json"
                hidden
                onChange={(event) => {
                  const file = event.target.files?.[0]
                  event.target.value = ''
                  if (file) onImport(file)
                }}
              />
              <button type="button" className="model-action" disabled={!canExport || pending} onClick={onExport}>JSON 내보내기</button>
            </div>
          </div>
          {editing && draft ? (
            <>
              <label className="control-group" htmlFor="recipe-name-draft">
                이름
                <input
                  id="recipe-name-draft"
                  className="model-input"
                  value={draft.name}
                  maxLength={64}
                  readOnly={recipe !== null}
                  disabled={pending}
                  onChange={(event) => onDraftChange({ name: event.target.value })}
                />
              </label>
              <label className="control-group" htmlFor="recipe-version-draft">
                새 버전
                <input
                  id="recipe-version-draft"
                  className="model-input"
                  value={draft.version}
                  disabled={pending}
                  aria-invalid={versionError ? true : undefined}
                  aria-describedby={versionError ? 'recipe-version-error' : undefined}
                  onChange={(event) => onDraftChange({ version: event.target.value })}
                />
                {versionError ? <span id="recipe-version-error" className="text-red" role="alert">{versionError}</span> : null}
              </label>
            </>
          ) : (
            <p className="desc">{recipe?.name} · 버전 {recipe?.version}</p>
          )}
          <label className="control-group" htmlFor="recipe-description">
            설명
            <textarea
              id="recipe-description"
              className="model-input"
              rows={3}
              value={draft?.description ?? recipe?.description ?? ''}
              readOnly={!editing}
              disabled={pending}
              onChange={(event) => onDraftChange({ description: event.target.value })}
            />
          </label>
          <p className="desc">단계 {stepCount}개{hasMapping ? ' · 매핑표를 함께 저장합니다.' : ''}</p>
          <StepEditor
            steps={draft?.steps ?? recipe?.steps ?? []}
            catalog={catalog}
            catalogStatus={catalogStatus}
            editable={editing && !pending}
            hints={fieldHints}
            mapping={draft?.mapping ?? recipe?.mapping ?? null}
            onSteps={(steps) => onDraftChange({ steps })}
            onMapping={(mapping) => onDraftChange({ mapping })}
          />
          {recipe && !editing ? (
            <DryRunPanel key={`${recipe.name}@${recipe.version}`} name={recipe.name} version={recipe.version} catalog={catalog} />
          ) : null}
          {formError ? <p className="text-red" role="alert">{formError}</p> : null}
          {editing && draft ? (
            <button type="button" className="btn btn-primary" disabled={pending || !canSaveRecipe(draft)} onClick={onSave}>
              새 버전으로 저장
            </button>
          ) : null}
        </div>
      </div>
    </section>
  )
}
