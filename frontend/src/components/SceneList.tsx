import { CheckCircle2, Circle } from 'lucide-react'
import type { Group } from '../api.ts'
import type { Filter } from '../decisions.ts'
import { timeOf } from '../format.ts'
import { TEXTS } from '../texts.ts'

const S = TEXTS.scenes
const R = TEXTS.review
const FILTERS: Filter[] = ['all', 'ai', 'rejected', 'notReviewed']

// Colonna sinistra della revisione: avanzamento («x of y reviewed»), filtri e una riga per
// scena (titolo, ora, numero di scatti e stato: rivista o da rivedere).
export default function SceneList({
  groups,
  total,
  reviewed,
  isReviewed,
  filter,
  onFilter,
  selectedId,
  onSelect,
}: {
  groups: Group[] // scene visibili con il filtro attivo
  total: number // tutte le scene
  reviewed: number
  isReviewed: (g: Group) => boolean
  filter: Filter
  onFilter: (f: Filter) => void
  selectedId: number | null
  onSelect: (id: number) => void
}) {
  return (
    <nav className="flex w-72 shrink-0 flex-col border-r border-bd bg-bg" aria-label={S.title(total)}>
      <div className="flex flex-col gap-3 border-b border-bd p-4">
        <div className="flex items-baseline justify-between gap-2">
          <span className="lbl">{S.title(total)}</span>
          <span className="text-[10px] text-t3" data-testid="reviewed-count">
            {R.reviewedOf(reviewed, total)}
          </span>
        </div>
        <div className="flex flex-wrap gap-1" role="group" aria-label={R.filterLabel}>
          {FILTERS.map((f) => (
            <button
              key={f}
              type="button"
              aria-pressed={filter === f}
              onClick={() => onFilter(f)}
              className={`rounded border px-2 py-1 text-[10px] ${
                filter === f ? 'border-bd2 bg-sel font-bold text-tw' : 'border-bd text-t3 hover:bg-hov'
              }`}
            >
              {R.filters[f]}
            </button>
          ))}
        </div>
      </div>
      {groups.length === 0 ? (
        <div className="p-4 text-xs text-t3">{R.noMatch}</div>
      ) : (
        <ul className="flex min-h-0 flex-1 flex-col gap-1.5 overflow-y-auto p-3" data-testid="scene-list">
          {groups.map((g) => {
            const on = g.id === selectedId
            const done = isReviewed(g)
            return (
              <li key={g.id}>
                <button
                  type="button"
                  onClick={() => onSelect(g.id)}
                  aria-current={on ? 'true' : undefined}
                  className={`flex w-full flex-col gap-1.5 rounded border px-3 py-2.5 text-left ${
                    on ? 'border-bd2 bg-sel' : 'border-transparent hover:bg-hov'
                  }`}
                >
                  <span className="flex items-center justify-between gap-2">
                    <span className={`truncate text-xs font-bold ${on ? 'text-tw' : 'text-t2'}`}>{S.scene(g.index)}</span>
                    <span className={`flex items-center gap-1 text-[10px] ${done ? 'text-green' : 'text-t3'}`}>
                      {done ? <CheckCircle2 size={11} /> : <Circle size={11} />}
                      {done ? R.reviewed : R.toReview}
                    </span>
                  </span>
                  <span className="flex items-center justify-between text-[10px]">
                    <span className="text-t3">{timeOf(g.start)}</span>
                    <span className="rounded border border-bd bg-chip px-1.5 py-px text-t2">{S.shots(g.count)}</span>
                  </span>
                </button>
              </li>
            )
          })}
        </ul>
      )}
    </nav>
  )
}
