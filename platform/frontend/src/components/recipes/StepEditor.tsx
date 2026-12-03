import { useState } from 'react'
import {
  appendStep,
  applyParamInput,
  catalogGroups,
  draftNeedsMapping,
  moveStep,
  paramInputValue,
  removeStep,
  replaceStepParams,
  stepFromCatalog,
  stepLabel,
  type RecipeFieldHint,
  type RecipeStep,
  type StepCatalogEntry,
  type StepParamSpec,
} from '@/lib/recipes'

interface StepEditorProps {
  steps: readonly RecipeStep[]
  catalog: readonly StepCatalogEntry[]
  catalogStatus?: 'loading' | 'ready' | 'error'
  editable: boolean
  hints: readonly RecipeFieldHint[]
  mapping: Record<string, unknown> | null
  onSteps: (steps: RecipeStep[]) => void
  onMapping: (mapping: Record<string, unknown> | null) => void
}

/** 단계 순서와 설정 칸. 화면에는 한글 이름과 설정 이름만 둔다. */
export function StepEditor({
  steps,
  catalog,
  catalogStatus = 'ready',
  editable,
  hints,
  mapping,
  onSteps,
  onMapping,
}: StepEditorProps) {
  const [selected, setSelected] = useState(0)
  const [mappingText, setMappingText] = useState(() => (mapping ? JSON.stringify(mapping, null, 2) : ''))
  const [mappingFormatError, setMappingFormatError] = useState<string | null>(null)
  const index = steps.length === 0 ? 0 : Math.min(selected, steps.length - 1)
  const current = steps[index]
  const currentSpec = catalog.find((entry) => entry.type === current?.type)
  const showMapping = draftNeedsMapping(steps, catalog)
  const mappingHint = hints.find((hint) => hint.field === 'mapping')?.message ?? mappingFormatError

  const changeParam = (spec: StepParamSpec, raw: string) => {
    if (!current) return
    onSteps(replaceStepParams(steps, index, applyParamInput(current.params, spec, raw)))
  }

  const changeMapping = (text: string) => {
    setMappingText(text)
    if (text.trim() === '') {
      setMappingFormatError(null)
      onMapping(null)
      return
    }
    try {
      const parsed = JSON.parse(text) as unknown
      if (!isPlainObject(parsed)) {
        setMappingFormatError('매핑표 형식을 확인해 주세요.')
        return
      }
      setMappingFormatError(null)
      onMapping(parsed)
    } catch {
      setMappingFormatError('매핑표 형식을 확인해 주세요.')
    }
  }

  return (
    <div>
      <p className="data-subhead">단계 순서</p>
      {steps.length === 0 ? <p className="deploy-empty">단계를 추가하세요.</p> : null}
      <ol>
        {steps.map((step, stepIndex) => (
          <li key={`${stepLabel(catalog, step.type)}-${stepIndex}`}>
            <button
              type="button"
              className="model-action"
              aria-current={stepIndex === index ? 'true' : undefined}
              onClick={() => setSelected(stepIndex)}
            >
              {stepLabel(catalog, step.type)}
            </button>
            {editable ? (
              <>
                <button type="button" className="model-action" disabled={stepIndex === 0} onClick={() => onSteps(moveStep(steps, stepIndex, -1))}>위로</button>
                <button type="button" className="model-action" disabled={stepIndex === steps.length - 1} onClick={() => onSteps(moveStep(steps, stepIndex, 1))}>아래로</button>
                <button type="button" className="model-action" onClick={() => onSteps(removeStep(steps, stepIndex))}>빼기</button>
              </>
            ) : null}
          </li>
        ))}
      </ol>
      {editable ? (
        <div>
          {catalogStatus === 'loading' ? <p className="desc">단계를 불러오는 중입니다.</p> : null}
          {catalogStatus === 'error' ? <p className="desc">단계를 불러오지 못했습니다. 연결 상태를 확인하세요.</p> : null}
          {catalogGroups(catalog).map((group) => (
            <div key={group.groupLabel}>
              <p className="data-subhead">{group.groupLabel}</p>
              <div className="action-btn-row">
                {group.steps.map((entry) => (
                  <button
                    key={entry.label}
                    type="button"
                    className="model-action"
                    onClick={() => {
                      onSteps(appendStep(steps, stepFromCatalog(entry)))
                      setSelected(steps.length)
                    }}
                  >
                    {entry.label}
                  </button>
                ))}
              </div>
            </div>
          ))}
        </div>
      ) : null}
      {currentSpec ? (
        <div>
          {currentSpec.params.map((spec, paramIndex) => {
            const hint = hints.find((item) => item.field === spec.name && (item.stepType === null || item.stepType === current?.type))
            const id = `step-param-${index}-${paramIndex}`
            const value = paramInputValue(current?.params ?? {}, spec)
            return (
              <label key={spec.label} className="control-group" htmlFor={id}>
                {spec.label}
                <span className="desc">{spec.required ? '필수' : '선택'}</span>
                {spec.type === 'choice' ? (
                  <select
                    id={id}
                    className="model-input"
                    value={value}
                    disabled={!editable}
                    aria-invalid={hint ? true : undefined}
                    onChange={(event) => changeParam(spec, event.target.value)}
                  >
                    <option value="">선택</option>
                    {(spec.allowed ?? []).map((choice, choiceIndex) => (
                      <option key={choice.label} value={String(choiceIndex)}>{choice.label}</option>
                    ))}
                  </select>
                ) : (
                  <input
                    id={id}
                    className="model-input"
                    type={spec.type === 'number' ? 'number' : 'text'}
                    value={value}
                    disabled={!editable}
                    aria-invalid={hint ? true : undefined}
                    onChange={(event) => changeParam(spec, event.target.value)}
                  />
                )}
                {hint ? <span className="text-red" role="alert">{hint.message}</span> : null}
              </label>
            )
          })}
        </div>
      ) : null}
      {showMapping ? (
        <label className="control-group" htmlFor="recipe-mapping">
          매핑표
          <textarea
            id="recipe-mapping"
            className="model-input"
            rows={6}
            value={mappingText}
            readOnly={!editable}
            disabled={!editable}
            aria-invalid={mappingHint ? true : undefined}
            onChange={(event) => changeMapping(event.target.value)}
          />
          {mappingHint ? <span className="text-red" role="alert">{mappingHint}</span> : null}
        </label>
      ) : null}
    </div>
  )
}

/** 매핑표로 쓸 수 있는 일반 객체인지 확인한다. */
function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}
