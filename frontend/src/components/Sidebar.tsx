import { BarChart3, FolderOpen, LayoutGrid, Moon, Plus, Power, Settings, Sun, Trash2 } from 'lucide-react'
import { useState } from 'react'
import { NavLink, useMatch, useNavigate } from 'react-router-dom'
import { TEXTS } from '../texts.ts'
import type { Theme } from '../theme.ts'
import { requestQuit } from '../lifecycle.ts'
import QuitDialog from './QuitDialog.tsx'
import RemoveSessionDialog from './RemoveSessionDialog.tsx'
import { useSessions } from './SessionsContext.tsx'

const row = 'flex h-10 items-center gap-3 rounded px-2.5 text-xs'

export default function Sidebar({ theme, onToggleTheme }: { theme: Theme; onToggleTheme: () => void }) {
  const { sessions, loaded, failed, refresh } = useSessions()
  const navigate = useNavigate()
  const [removing, setRemoving] = useState<number | null>(null)
  // Fase 12: conferma di Quit (solo con un lavoro in corso, o dopo un errore).
  const [quitAsk, setQuitAsk] = useState<{ busy: string[]; failed: boolean } | null>(null)
  const [quitting, setQuitting] = useState(false)
  const quit = async () => {
    setQuitting(true)
    const result = await requestQuit()
    setQuitting(false)
    if (result === 'error') setQuitAsk({ busy: [], failed: true })
    else if (result !== 'stopped') setQuitAsk({ busy: result.busy, failed: false })
  }
  // La sessione aperta (anche da Export, Summary, Statistics) decide dove portano le voci del menu.
  const openId = Number(useMatch('/sessions/:id/*')?.params.id)
  const current = sessions.find((s) => s.id === openId) ?? sessions[0]
  const link = ({ isActive }: { isActive: boolean }) =>
    `${row} ${isActive ? 'border border-bd bg-sel text-tw' : 'text-t2 hover:bg-hov'}`

  return (
    <aside className="flex h-full w-16 shrink-0 flex-col border-r border-bd bg-sf lg:w-64">
      <nav className="flex flex-col gap-1.5 px-3 pt-3">
        <NavLink to="/" end className={link}>
          <Plus size={16} />
          <span className="hidden lg:inline">{TEXTS.nav.newSession}</span>
        </NavLink>
        {current ? (
          <>
            <NavLink to={`/sessions/${current.id}`} end className={link}>
              <LayoutGrid size={16} />
              <span className="hidden lg:inline">{TEXTS.nav.reviewGrid}</span>
            </NavLink>
            <NavLink to={`/sessions/${current.id}/stats`} className={link}>
              <BarChart3 size={16} />
              <span className="hidden lg:inline">{TEXTS.nav.statistics}</span>
            </NavLink>
          </>
        ) : (
          <>
            <div className={`${row} cursor-not-allowed text-t3 opacity-50`} aria-disabled="true">
              <LayoutGrid size={16} />
              <span className="hidden lg:inline">{TEXTS.nav.reviewGrid}</span>
            </div>
            <div className={`${row} cursor-not-allowed text-t3 opacity-50`} aria-disabled="true">
              <BarChart3 size={16} />
              <span className="hidden lg:inline">{TEXTS.nav.statistics}</span>
            </div>
          </>
        )}
      </nav>

      <div className="mt-6 flex min-h-0 flex-1 flex-col border-t border-bd px-3 pt-4">
        <div className="mb-3 hidden items-center justify-between px-2.5 lg:flex">
          <span className="lbl">
            {TEXTS.nav.workspaces} ({sessions.length})
          </span>
          <button
            type="button"
            aria-label={TEXTS.sessions.newSession}
            onClick={() => navigate('/')}
            className="text-t3 hover:text-t1"
          >
            <Plus size={14} />
          </button>
        </div>
        <div className="hidden min-h-0 flex-1 flex-col gap-1 overflow-y-auto lg:flex">
          {loaded && sessions.length === 0 && !failed && (
            <div className="flex flex-col items-center gap-2 px-3 py-6 text-center">
              <FolderOpen size={20} className="text-t4" />
              <span className="text-xs font-bold text-t2">{TEXTS.sessions.emptyTitle}</span>
              <span className="text-[10px] text-t3">{TEXTS.sessions.emptyBody}</span>
            </div>
          )}
          {failed && <div className="px-2.5 text-[10px] text-red">{TEXTS.sessions.loadError}</div>}
          {sessions.map((s) => (
            <div key={s.id} className="group relative">
              <NavLink
                to={`/sessions/${s.id}`}
                className={() =>
                  `flex flex-col rounded border px-2.5 py-2 ${s.id === openId ? 'border-bd bg-sel' : 'border-transparent hover:bg-hov'}`
                }
              >
                <span className="truncate pr-6 text-xs font-bold text-t1">{s.name || s.folder}</span>
                <span className="flex justify-between text-[10px] text-t3">
                  <span>{s.profile?.name.split(' / ')[0]}</span>
                  <span>{TEXTS.sessions.selected(s.selected ?? 0, s.processed)}</span>
                </span>
              </NavLink>
              <button
                type="button"
                aria-label={`${TEXTS.removeDialog.label}: ${s.name || s.folder}`}
                onClick={() => setRemoving(s.id)}
                className="absolute right-1.5 top-1.5 rounded p-1 text-t3 opacity-0 hover:bg-hov hover:text-red focus:opacity-100 group-hover:opacity-100"
              >
                <Trash2 size={12} />
              </button>
            </div>
          ))}
        </div>
      </div>

      <div className="flex flex-col gap-1.5 border-t border-bd p-3">
        <button type="button" onClick={onToggleTheme} className={`${row} text-t2 hover:bg-hov`}>
          {theme === 'dark' ? <Sun size={16} /> : <Moon size={16} />}
          <span className="hidden lg:inline">
            {theme === 'dark' ? TEXTS.nav.lightTheme : TEXTS.nav.darkTheme}
          </span>
        </button>
        <NavLink to="/settings" className={link}>
          <Settings size={16} />
          <span className="hidden lg:inline">{TEXTS.nav.settings}</span>
        </NavLink>
        <button
          type="button"
          onClick={quit}
          disabled={quitting}
          aria-label={TEXTS.app.quit}
          title={TEXTS.app.quit}
          className={`${row} text-t2 hover:bg-hov hover:text-red disabled:opacity-50`}
        >
          <Power size={16} />
          <span className="hidden lg:inline">{TEXTS.app.quit}</span>
        </button>
      </div>
      {quitAsk !== null && (
        <QuitDialog busy={quitAsk.busy} failed={quitAsk.failed} onClose={() => setQuitAsk(null)} />
      )}
      {removing !== null && (
        <RemoveSessionDialog
          sessionId={removing}
          onClose={() => setRemoving(null)}
          onRemoved={() => {
            const gone = removing
            setRemoving(null)
            refresh()
            if (gone === openId) navigate('/', { replace: true })
          }}
        />
      )}
    </aside>
  )
}
