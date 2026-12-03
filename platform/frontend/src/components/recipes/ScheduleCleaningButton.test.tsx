import '@/test/currentSnapshotSsr'
import { renderToStaticMarkup } from 'react-dom/server'
import { afterEach, expect, test } from 'vitest'

afterEach(async () => {
  const { useDataStore } = await import('@/store/useDataStore')
  useDataStore.setState({ cleaningPrefill: false })
})

test('이 규칙으로 정제 예약을 누르면 데이터 파이프라인으로 옮겨 정제 예약 칸을 열고 규칙 이름·버전을 채운다', async () => {
  const { ScheduleCleaningButton } = await import('./RecipesScreen')
  const { useDataStore } = await import('@/store/useDataStore')
  const { useSimulationStore } = await import('@/store/useSimulationStore')
  const { JobScheduler } = await import('@/components/data/JobScheduler')
  useSimulationStore.getState().setActiveTab('recipes')

  const button = ScheduleCleaningButton({ name: 'student-health-hvc', version: '1.0.0' })
  expect(renderToStaticMarkup(button)).toContain('이 규칙으로 정제 예약')
  button.props.onClick()

  expect(useSimulationStore.getState().activeTab).toBe('data')
  expect(useDataStore.getState().liveDraft).toMatchObject({ recipe_name: 'student-health-hvc',
    recipe_version: '1.0.0', group_id: '' })
  const html = renderToStaticMarkup(<JobScheduler />)
  expect(html).toMatch(/<details id="pipe-cleaning-advanced"[^>]*open=""/)
  expect(html).toMatch(/<option value="student-health-hvc" selected="">/)
  expect(html.replace(/<[^>]*>/g, ' ')).not.toMatch(/LiveCleaningScheduler|LiveTrainingScheduler/)
})
