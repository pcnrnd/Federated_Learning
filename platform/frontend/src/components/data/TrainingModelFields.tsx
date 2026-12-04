import { RIDGE_ONLY_FIELDS, SOLVER_OPTIONS, XGB_DEFAULTS, XGB_FORM_FIELDS } from '@/lib/liveTraining'
import { TRAINING_FORM_FIELDS, trainingFieldHint } from '@/lib/pipelineFields'

type Draft = Record<string, string>

/** 학습 모델 선택(기본 릿지)과 모델별 입력 칸. XGBoost면 릿지 전용 칸을 숨기고 XGBoost 칸을 보인다. */
export function TrainingModelFields({ draft, onChange, disabled }: {
  draft: Draft
  onChange: (next: Draft) => void
  disabled: boolean
}) {
  const xgb = draft.solver === 'xgboost'
  const fields = xgb
    ? [...TRAINING_FORM_FIELDS.filter(([key]) => !RIDGE_ONLY_FIELDS.has(key)), ...XGB_FORM_FIELDS]
    : TRAINING_FORM_FIELDS
  return <>
    <label className="control-group">
      학습 모델
      <select id="pipe-training-solver" className="model-input" value={xgb ? 'xgboost' : 'ridge'} disabled={disabled}
        onChange={(event) => onChange({ ...XGB_DEFAULTS, ...draft, solver: event.target.value })}>
        {SOLVER_OPTIONS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
    </label>
    {fields.map(([key, label]) => (
      <label key={key} className="control-group">
        {label}
        <input
          aria-describedby={trainingFieldHint(key) ? `pipe-hint-${key}` : undefined}
          id={`pipe-training-${key}`}
          className="model-input"
          value={draft[key] ?? XGB_DEFAULTS[key] ?? ''}
          disabled={disabled}
          onChange={(event) => onChange({ ...draft, [key]: event.target.value })}
        />
        {trainingFieldHint(key) && <small id={`pipe-hint-${key}`}>{trainingFieldHint(key)}</small>}
      </label>
    ))}
  </>
}
