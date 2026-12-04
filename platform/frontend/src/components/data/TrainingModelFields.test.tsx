import '@/test/currentSnapshotSsr'
import { renderToStaticMarkup } from 'react-dom/server'
import { describe, expect, test } from 'vitest'
import type { TrainingRoundSummary } from '@/api/client'
import { liveTrainingRequest } from '@/lib/liveTraining'
import { initialTrainingDraftRecord } from '@/lib/pipelineFields'
import { TrainingModelFields } from './TrainingModelFields'
import { LiveRoundResult } from './LiveTrainingScheduler'

const INTERNAL = /xgboost_v1|xgb-bagging|ridge_gradient|solver|flower|LiveTrainingScheduler|engine/i
const visibleText = (html: string) => html.replace(/<[^>]*>/g, ' ')
const draft: Record<string, string> = { ...initialTrainingDraftRecord(), job_id: 'learn', model_name: 'm', version: '1.0.0', group_id: 'root',
  cleaning_job_id: 'cleaned', features: 'grade, sex', target: 'obesity', initial: '0,0,0', min_contributions: '6' }
const render = (value: Record<string, string>) =>
  renderToStaticMarkup(<TrainingModelFields draft={value} onChange={() => {}} disabled={false} />)

describe('학습 모델 선택', () => {
  test('기본은 릿지이고 릿지 칸만 보인다', () => {
    const html = render(draft)
    expect(html).toMatch(/<option value="ridge" selected="">/)
    expect(html).toContain('id="pipe-training-l2"')
    expect(html).not.toContain('id="pipe-training-num_class"')
    const payload = liveTrainingRequest(draft)
    expect(payload.learning.solver).toBe('ridge_gradient_v1')
    expect('engine' in payload).toBe(false)
  })

  test('XGBoost를 고르면 XGBoost 칸(기본값)을 보이고 Flower 엔진으로 보낸다', () => {
    const html = render({ ...draft, solver: 'xgboost' })
    expect(html).toMatch(/<option value="xgboost" selected="">/)
    for (const key of ['num_class', 'max_depth', 'eta', 'local_rounds']) expect(html).toContain(`id="pipe-training-${key}"`)
    expect(html).toMatch(/id="pipe-training-num_class"[^>]*value="4"/)
    expect(html).not.toContain('id="pipe-training-l2"')
    expect(html).not.toContain('id="pipe-training-initial"')
    expect(liveTrainingRequest({ ...draft, solver: 'xgboost' })).toEqual({ job_id: 'learn', model_name: 'm',
      version: '1.0.0', group_id: 'root', cleaning_job_id: 'cleaned', schedule_kind: 'chain',
      max_rounds: Number(draft.max_rounds), min_contributions: 6, engine: 'flower',
      learning: { solver: 'xgboost_v1', features: ['grade', 'sex'], target: 'obesity', num_class: 4,
        max_depth: 4, eta: 0.3, local_rounds: 2 } })
  })

  const outOfRange: Record<string, string>[] = [{ num_class: '1' }, { max_depth: '0' }, { eta: '0' }, { eta: '1.5' },
    { local_rounds: '2.5' }, { target: 'sex' }, { features: '' }]
  test.each(outOfRange)('XGBoost 설정 범위 밖 거부: %o', (change) => {
    expect(() => liveTrainingRequest({ ...draft, solver: 'xgboost', ...change })).toThrow()
  })

  test('화면 글자에 내부 코드가 없다', async () => {
    const { UnifiedPipelineForm } = await import('./UnifiedPipelineForm')
    for (const html of [render(draft), render({ ...draft, solver: 'xgboost' }),
      renderToStaticMarkup(<UnifiedPipelineForm onClose={() => {}} />)]) {
      expect(visibleText(html)).not.toMatch(INTERNAL)
    }
  })

  test('XGBoost 결과는 나무 수만 보이고 결과 ID·모델 sha256은 화면에 두지 않는다', () => {
    const round: TrainingRoundSummary = { round_id: 'r', status: 'completed', contributors: [], total_samples: 60,
      result: { result_id: 'result-x', checksum: 'abc', parameters: [], parameter_dim: 48, total_samples: 60,
        format: 'xgb-bagging-v1', features: ['grade'], target: 'obesity', model_sha256: 'abc' } }
    const html = renderToStaticMarkup(<LiveRoundResult round={round} />)
    expect(html).toContain('나무 48개')
    expect(html).not.toContain('result-x')
    expect(html).not.toContain('abc')
    expect(visibleText(html)).not.toMatch(INTERNAL)
  })
})
