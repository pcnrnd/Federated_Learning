import { useEffect, useState } from 'react'
import {
  draftFromRecipe,
  emptyRecipeDraft,
  fetchRecipeDetail,
  fetchRecipeVersions,
  loadRecipeCatalog,
  loadStepCatalog,
  parseRecipeDocument,
  recipeLoadMessage,
  recipeSaveFailure,
  recipeVersions,
  saveRecipe,
  summarizeRecipes,
  triggerRecipeDownload,
  type RecipeDraft,
  type RecipeFieldHint,
  type RecipeRecord,
  type StepCatalogEntry,
} from '@/lib/recipes'
import { useDataStore } from '@/store/useDataStore'
import { useSimulationStore } from '@/store/useSimulationStore'
import { RecipeEditor } from './RecipeEditor'
import { RecipeList } from './RecipeList'

const IMPORT_MESSAGE = '규칙 파일을 확인한 뒤 다시 가져오세요. 이름, 버전, 단계가 있어야 합니다.'

/** 보고 있는 저장 규칙으로 정제 예약: 데이터 파이프라인 화면으로 옮겨 규칙 이름·버전을 미리 채운다. 대상 그룹은 사용자가 고른다. */
export function ScheduleCleaningButton({ name, version }: { name: string; version: string }) {
  return (
    <button type="button" className="btn btn-primary" onClick={() => {
      useDataStore.getState().prefillCleaning(name, version)
      useSimulationStore.getState().setActiveTab('data')
    }}>
      이 규칙으로 정제 예약
    </button>
  )
}

/** 정제 규칙 화면. 목록과 편집을 나란히 두고 서버 목록·버전·단건을 읽는다. */
export function RecipesScreen() {
  const [records, setRecords] = useState<RecipeRecord[]>([])
  const [active, setActive] = useState<RecipeRecord | null>(null)
  const [draft, setDraft] = useState<RecipeDraft | null>(null)
  const [versions, setVersions] = useState<string[]>([])
  const [loading, setLoading] = useState(true)
  const [pending, setPending] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [versionError, setVersionError] = useState<string | null>(null)
  const [formError, setFormError] = useState<string | null>(null)
  const [fieldHints, setFieldHints] = useState<RecipeFieldHint[]>([])
  const [catalog, setCatalog] = useState<StepCatalogEntry[]>([])
  const [catalogStatus, setCatalogStatus] = useState<'loading' | 'ready' | 'error'>('loading')

  useEffect(() => {
    let cancelled = false
    loadRecipeCatalog(true)
      .then((next) => {
        if (cancelled) return
        setRecords(next)
        setLoadError(null)
      })
      .catch((error: unknown) => {
        if (!cancelled) setLoadError(recipeLoadMessage(error))
      })
      .finally(() => {
        if (!cancelled) setLoading(false)
      })
    return () => {
      cancelled = true
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    loadStepCatalog()
      .then((next) => {
        if (cancelled) return
        setCatalog(next)
        setCatalogStatus('ready')
      })
      .catch(() => {
        if (!cancelled) setCatalogStatus('error')
      })
    return () => {
      cancelled = true
    }
  }, [])

  const openVersion = async (name: string, version: string) => {
    setPending(true)
    setVersionError(null)
    setFormError(null)
    setFieldHints([])
    try {
      const listed = await fetchRecipeVersions(name)
      const detail = await fetchRecipeDetail(name, version)
      setVersions(recipeVersions(listed, name))
      setActive(detail)
      setDraft(null)
    } catch (error) {
      setFormError(recipeLoadMessage(error))
    } finally {
      setPending(false)
    }
  }

  const selectRule = (name: string) => {
    const summary = summarizeRecipes(records).find((item) => item.name === name)
    if (!summary) return
    void openVersion(name, summary.latestVersion)
  }

  const changeDraft = (patch: Partial<RecipeDraft>) => {
    setDraft((current) => (current ? { ...current, ...patch } : current))
    setVersionError(null)
    setFieldHints([])
  }

  const importFile = async (file: File) => {
    try {
      const parsed = parseRecipeDocument(JSON.parse(await file.text()) as unknown)
      if (!parsed.ok) {
        setFormError(parsed.message)
        return
      }
      setDraft(parsed.draft)
      setActive(null)
      setVersions([])
      setVersionError(null)
      setFormError(null)
      setFieldHints([])
    } catch {
      setFormError(IMPORT_MESSAGE)
    }
  }

  const exportFile = () => {
    if (draft && draft.steps.length > 0) {
      triggerRecipeDownload(draft)
      return
    }
    if (active) triggerRecipeDownload(draftFromRecipe(active, active.version))
  }

  const save = async () => {
    if (!draft) return
    setPending(true)
    setVersionError(null)
    setFormError(null)
    setFieldHints([])
    try {
      const saved = await saveRecipe(draft)
      const next = await loadRecipeCatalog(true)
      setRecords(next)
      setActive(saved)
      setDraft(null)
      setVersions(recipeVersions(next, saved.name))
    } catch (error) {
      const failure = recipeSaveFailure(error)
      if (failure.field === 'version') setVersionError(failure.message)
      else if (failure.hints.length) setFieldHints(failure.hints)
      else setFormError(failure.message)
    } finally {
      setPending(false)
    }
  }

  return (
    <div className="tab-pane">
      {active && !draft ? (
        <div className="job-toolbar-actions">
          <ScheduleCleaningButton name={active.name} version={active.version} />
        </div>
      ) : null}
      <div className="dashboard-split-grid">
        <RecipeList
          summaries={summarizeRecipes(records)}
          selectedName={draft && !active ? null : active?.name ?? null}
          loading={loading}
          loadError={loadError}
          onSelect={selectRule}
          onCreate={() => {
            setActive(null)
            setDraft(emptyRecipeDraft())
            setVersions([])
            setVersionError(null)
            setFormError(null)
            setFieldHints([])
          }}
        />
        <RecipeEditor
          recipe={active}
          draft={draft}
          versions={versions}
          pending={pending}
          versionError={versionError}
          formError={formError}
          catalog={catalog}
          catalogStatus={catalogStatus}
          fieldHints={fieldHints}
          onVersion={(version) => {
            if (active) void openVersion(active.name, version)
          }}
          onCopy={() => {
            if (!active) return
            setDraft(draftFromRecipe(active))
            setVersionError(null)
            setFormError(null)
            setFieldHints([])
          }}
          onDraftChange={changeDraft}
          onSave={() => void save()}
          onExport={exportFile}
          onImport={(file) => void importFile(file)}
        />
      </div>
    </div>
  )
}
