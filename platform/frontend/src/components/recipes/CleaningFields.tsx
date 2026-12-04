import { useEffect, useState } from 'react'
import { CLEANING_FORM_FIELDS, CLEANING_FIELD_HINTS } from '@/lib/pipelineFields'
import { loadRecipeCatalog, recipeNames, recipeVersions, type RecipeRecord } from '@/lib/recipes'

interface CleaningFieldsProps {
  idPrefix: string
  values: Record<string, string>
  disabled: boolean
  onPatch: (patch: Record<string, string>) => void
  /** 시험이 목록을 직접 넘기면 서버를 다시 부르지 않는다. */
  catalog?: readonly RecipeRecord[]
}

/** 정제 작업 폼의 공통 칸. 규칙 이름과 버전만 등록 목록에서 고른다. */
export function CleaningFields({ idPrefix, values, disabled, onPatch, catalog }: CleaningFieldsProps) {
  const loaded = useCatalog(catalog === undefined)
  const recipes = catalog ?? loaded.recipes
  const selectedName = values.recipe_name ?? ''
  const names = withCurrent(recipeNames(recipes), selectedName)
  const versions = withCurrent(selectedName ? recipeVersions(recipes, selectedName) : [], selectedName ? (values.recipe_version ?? '') : '')
  const showEmpty = recipes.length === 0 && (catalog !== undefined || loaded.status === 'ready')

  return (
    <>
      {CLEANING_FORM_FIELDS.map(([key, label, kind]) => {
        const id = `${idPrefix}-${key}`
        if (kind === 'recipe-name') {
          return (
            <label key={key} className="control-group" htmlFor={id}>
              {label}
              <select
                id={id}
                className="model-input"
                value={selectedName}
                disabled={disabled}
                onChange={(event) => {
                  const name = event.target.value
                  const nextVersions = recipeVersions(recipes, name)
                  const current = values.recipe_version ?? ''
                  onPatch({ recipe_name: name, recipe_version: nextVersions.includes(current) ? current : (nextVersions[0] ?? '') })
                }}
              >
                <option value="">규칙 선택</option>
                {names.map((name) => (
                  <option key={name} value={name}>{name}</option>
                ))}
              </select>
              {showEmpty ? <span className="desc">등록된 규칙이 없습니다.</span> : null}
              {catalog === undefined && loaded.status === 'error' ? (
                <span className="desc">규칙을 불러오지 못했습니다.</span>
              ) : null}
            </label>
          )
        }
        if (kind === 'recipe-version') {
          const current = values.recipe_version ?? ''
          return (
            <label key={key} className="control-group" htmlFor={id}>
              {label}
              <select
                id={id}
                className="model-input"
                value={versions.includes(current) ? current : ''}
                disabled={disabled || selectedName.length === 0}
                onChange={(event) => onPatch({ recipe_version: event.target.value })}
              >
                <option value="">버전 선택</option>
                {versions.map((version) => (
                  <option key={version} value={version}>{version}</option>
                ))}
              </select>
            </label>
          )
        }
        return (
          <label key={key} className="control-group" htmlFor={id}>
            {label}
            <span className="input-with-unit">
              <input
                aria-describedby={CLEANING_FIELD_HINTS[key] ? `${id}-hint` : undefined}
                id={id}
                className="model-input"
                type={kind}
                value={values[key] ?? ''}
                disabled={disabled}
                onChange={(event) => onPatch({ [key]: event.target.value })}
              />
              {key.endsWith('_seconds') && <span>초</span>}
            </span>
            {CLEANING_FIELD_HINTS[key] && <small id={`${id}-hint`}>{CLEANING_FIELD_HINTS[key]}</small>}
          </label>
        )
      })}
    </>
  )
}

/** 목록에 없는 현재 값도 선택 칸에 남겨, 불러오는 동안 선택이 비지 않게 한다. */
function withCurrent(options: readonly string[], current: string): string[] {
  if (!current || options.includes(current)) return [...options]
  return [current, ...options]
}

function useCatalog(enabled: boolean): { recipes: readonly RecipeRecord[]; status: 'loading' | 'ready' | 'error' } {
  const [state, setState] = useState<{ recipes: readonly RecipeRecord[]; status: 'loading' | 'ready' | 'error' }>({
    recipes: [],
    status: 'loading',
  })
  useEffect(() => {
    if (!enabled) return undefined
    let cancelled = false
    loadRecipeCatalog()
      .then((recipes) => {
        if (!cancelled) setState({ recipes, status: 'ready' })
      })
      .catch(() => {
        if (!cancelled) setState({ recipes: [], status: 'error' })
      })
    return () => {
      cancelled = true
    }
  }, [enabled])
  if (!enabled) return { recipes: [], status: 'ready' }
  return state
}
