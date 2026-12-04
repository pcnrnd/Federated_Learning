import { NodeCard } from '@/components/nodes/NodeCard'
import { useDisplayNodes } from '@/hooks/useDisplayNodes'

export function NodesView() {
  const { mode, nodes, emptyHint } = useDisplayNodes()

  if (emptyHint) {
    return (
      <div className="tab-pane">
        <div className="deploy-empty">{emptyHint}</div>
      </div>
    )
  }

  return (
    <div className="tab-pane">
      {mode === 'live' && <p className="silo-observation">연합 학습 분석에서 사일로별 성능을 확인하세요.</p>}
      <div className="nodes-full-grid">
        {nodes.map((node) => (
          <NodeCard
            key={node.id}
            node={node}
            interactive={mode === 'demo'}
            allNodes={mode === 'demo' ? undefined : nodes}
          />
        ))}
      </div>
    </div>
  )
}
