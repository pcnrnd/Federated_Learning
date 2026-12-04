import { formatRegisteredAt, type RecipeSummary } from '@/lib/recipes'

interface RecipeListProps {
  summaries: readonly RecipeSummary[]
  selectedName: string | null
  loading: boolean
  loadError: string | null
  onSelect: (name: string) => void
  onCreate: () => void
}

/** 왼쪽 규칙 목록. 이름, 최신 버전, 단계 수, 등록 시각만 보여 준다. */
export function RecipeList({ summaries, selectedName, loading, loadError, onSelect, onCreate }: RecipeListProps) {
  return (
    <section className="glass-panel content-card" aria-label="규칙 목록">
      <div className="card-header">
        <h3>규칙 목록</h3>
      </div>
      <div className="card-body">
        <button type="button" className="model-action" onClick={onCreate}>새 규칙</button>
        {loading ? <p className="desc">규칙을 불러오는 중입니다.</p> : null}
        {loadError ? <p className="text-red" role="alert">{loadError}</p> : null}
        {!loading && !loadError && summaries.length === 0 ? (
          <p className="deploy-empty">등록된 정제 규칙이 없습니다. 새 규칙을 눌러 이름과 버전을 정한 뒤 JSON 파일로 가져오세요.</p>
        ) : null}
        {summaries.length > 0 ? (
          <div className="model-table-wrapper">
            <table className="model-table recipe-list-table">
              <thead>
                <tr>
                  <th>이름</th>
                  <th>최신 버전</th>
                  <th>단계 수</th>
                  <th>등록 시각</th>
                </tr>
              </thead>
              <tbody>
                {summaries.map((item) => (
                  <tr key={item.name}>
                    <td>
                      <button
                        type="button"
                        className="model-action"
                        aria-current={item.name === selectedName ? 'true' : undefined}
                        onClick={() => onSelect(item.name)}
                      >
                        {item.name}
                      </button>
                    </td>
                    <td>{item.latestVersion}</td>
                    <td>{item.stepCount}</td>
                    <td>{formatRegisteredAt(item.createdAt)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : null}
      </div>
    </section>
  )
}
