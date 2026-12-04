import { isLiveConfigured } from '@/api/client'
import { TAB_META } from '@/constants/simulation'
import { useSimulationStore } from '@/store/useSimulationStore'
import type { TabId } from '@/types/simulation'
import { SettingsMenu } from './SettingsMenu'

const TAB_ORDER: TabId[] = [
  'dashboard',
  'nodes',
  'silos',
  'data',
  'recipes',
  'models',
  'analytics',
  'visualization',
  'logs',
]

export function Sidebar() {
  const activeTab = useSimulationStore((s) => s.activeTab)
  const mock = useSimulationStore((s) => s.mockEnabled)
  const status = useSimulationStore((s) => s.liveStatus)
  const statusLabel = mock ? '조회 안 함' : !isLiveConfigured() || status === 'error' ? '조회 실패'
    : status === 'loading' ? '조회 중' : '조회 완료'
  const setActiveTab = useSimulationStore((s) => s.setActiveTab)

  return (
    <aside className="sidebar glass-panel">
      <div className="sidebar-header">
        <div className="logo-wrapper">
          <i className="fa-solid fa-network-wired logo-icon" />
        </div>
        <div className="logo-title">
          <h2>연합컴퓨팅 플랫폼</h2>
        </div>
      </div>

      <nav className="sidebar-menu">
        {TAB_ORDER.map((id) => {
          const meta = TAB_META[id]
          const isActive = activeTab === id
          return (
            <button
              key={id}
              type="button"
              className={`menu-btn${isActive ? ' active' : ''}`}
              onClick={() => setActiveTab(id)}
            >
              <i className={`fa-solid ${meta.icon}`} /> {meta.title}
            </button>
          )
        })}
      </nav>

      <div className="sidebar-footer">
        <div className="user-profile">
          <div className="user-avatar">
            <i className="fa-solid fa-user-shield" />
          </div>
          <div className="user-info">
            <span className="user-name">관리자</span>
          </div>
          <SettingsMenu />
        </div>
        <div className="sidebar-status">
          {statusLabel === '조회 완료' && <span className="status-pulse" />}
          <span className="status-lbl">{statusLabel}</span>
        </div>
      </div>
    </aside>
  )
}
