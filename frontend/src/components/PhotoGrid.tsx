import { useVirtualizer } from '@tanstack/react-virtual'
import { useEffect, useLayoutEffect, useRef, useState } from 'react'
import { api } from '../api.ts'
import type { Photo } from '../api.ts'
import type { PhotoState } from '../decisions.ts'
import { TEXTS } from '../texts.ts'
import Badges from './Badges.tsx'
import SuggestedMark from './SuggestedMark.tsx'

const R = TEXTS.review
const V = TEXTS.viewer

// Fase 11: «RAW» o «RAW+JPEG» sulle foto RAW (una coppia è una sola foto).
export function RawBadge({ photo, className = '' }: { photo: Photo; className?: string }) {
  if (photo.kind !== 'raw') return null
  const tip = photo.companion
    ? V.rawPairTip(photo.companion)
    : photo.preview_source === 'developed'
      ? V.rawDevelopedTip
      : V.rawTip
  return (
    <span
      className={`rounded border border-bd bg-chip px-1.5 py-px text-[10px] font-bold text-t2 ${className}`}
      title={tip}
      data-testid="raw-badge"
    >
      {photo.companion ? V.rawPair : V.raw}
    </span>
  )
}
const MIN_CELL = 200
const GAP = 12
const CAPTION = 66

// Etichetta di stato sotto la foto: Kept, Dropped o Your pick (scelta cambiata dall'utente).
export function StateLabel({ state }: { state: PhotoState }) {
  if (state === 'drop') return <span className="font-bold text-red" title={R.droppedTip}>{R.dropped}</span>
  if (state === 'yourPick') return <span className="font-bold text-bluet" title={R.yourPickTip}>{R.yourPick}</span>
  return <span className="font-bold text-green" title={R.keptTip}>{R.kept}</span>
}

// Griglia virtualizzata: nel DOM ci sono solo le righe visibili (più qualche riga di margine),
// quindi con centinaia di foto scorre in modo fluido.
export default function PhotoGrid({
  sessionId,
  photos,
  selected,
  onSelect,
  onOpen,
  recommendedId = null,
  aiPickId = null,
  stateOf,
}: {
  sessionId: number
  photos: Photo[]
  selected: number
  onSelect: (index: number) => void
  onOpen: (index: number) => void
  recommendedId?: number | null
  aiPickId?: number | null // scelta dell'AI nella scena (Fase 7)
  // Stato di revisione di ogni foto: tenuta, scelta dell'utente o scartata (Fase 8).
  stateOf: (photoId: number) => PhotoState
}) {
  const scroller = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(0)

  useLayoutEffect(() => {
    const el = scroller.current
    if (!el) return
    const ro = new ResizeObserver(() => setWidth(el.clientWidth))
    ro.observe(el)
    setWidth(el.clientWidth)
    return () => ro.disconnect()
  }, [])

  const inner = Math.max(0, width - 32)
  const cols = Math.max(1, Math.floor((inner + GAP) / (MIN_CELL + GAP)))
  const cell = cols > 0 ? (inner - GAP * (cols - 1)) / cols : MIN_CELL
  const rowH = Math.round(cell * 0.75) + CAPTION + GAP
  const rows = Math.ceil(photos.length / cols)

  const virt = useVirtualizer({
    count: rows,
    getScrollElement: () => scroller.current,
    estimateSize: () => rowH,
    overscan: 3,
  })

  useEffect(() => virt.measure(), [rowH, virt])

  // I tasti rapidi stanno in GroupsView (un solo ascoltatore per griglia e dettaglio): qui ci
  // si limita a tenere visibile la foto selezionata.
  useEffect(() => {
    virt.scrollToIndex(Math.floor(selected / cols), { align: 'auto' })
  }, [selected, cols, virt])

  return (
    <div ref={scroller} className="h-full overflow-y-auto px-4 py-4" data-testid="photo-grid">
      <div style={{ height: virt.getTotalSize(), position: 'relative' }}>
        {virt.getVirtualItems().map((vr) => (
          <div
            key={vr.key}
            className="absolute left-0 top-0 grid w-full"
            style={{
              transform: `translateY(${vr.start}px)`,
              height: rowH - GAP,
              gridTemplateColumns: `repeat(${cols}, minmax(0, 1fr))`,
              gap: GAP,
            }}
          >
            {photos.slice(vr.index * cols, vr.index * cols + cols).map((p, i) => {
              const index = vr.index * cols + i
              const on = index === selected
              return (
                <button
                  key={p.id}
                  type="button"
                  onClick={() => onSelect(index)}
                  onDoubleClick={() => onOpen(index)}
                  className={`flex min-w-0 flex-col overflow-hidden rounded-lg border text-left ${
                    on ? 'border-blue bg-sel' : 'border-bd bg-sf hover:border-bd2'
                  }`}
                  aria-pressed={on}
                  data-review-item
                >
                  <div className="relative flex w-full items-center justify-center bg-photobg" style={{ height: Math.round(cell * 0.75) }}>
                    <img
                      src={api.previewUrl(sessionId, p.id)}
                      alt={p.name}
                      loading="lazy"
                      decoding="async"
                      className="h-full w-full object-contain"
                    />
                    <Badges defects={p.defects} className="absolute left-1.5 top-1.5 max-w-[calc(100%-12px)]" />
                    {p.id === recommendedId && <SuggestedMark />}
                    <RawBadge photo={p} className="absolute bottom-1.5 right-1.5" />
                    {p.id === aiPickId && (
                      <span
                        className="absolute right-1.5 top-1.5 rounded bg-pbg px-1.5 py-0.5 text-[10px] font-bold text-pt"
                        title={TEXTS.evaluation.aiPickTip}
                      >
                        {TEXTS.evaluation.aiPick}
                      </span>
                    )}
                  </div>
                  <div className="flex flex-col justify-center gap-0.5 px-2.5" style={{ height: CAPTION }}>
                    <span className="flex items-baseline justify-between gap-2">
                      <span className="truncate text-xs font-bold text-t1">{p.name}</span>
                      {p.ai?.score != null && (
                        <span className="shrink-0 text-xs font-bold text-bluet" title={TEXTS.evaluation.score}>
                          {p.ai.score}
                        </span>
                      )}
                    </span>
                    <span className="flex items-center justify-between gap-2 text-[10px]">
                      <StateLabel state={stateOf(p.id)} />
                      <span className="shrink-0 text-t3">
                        {R.sharpness} {p.metrics?.sharpness ?? '—'} · {R.exposure} {p.metrics?.exposure ?? '—'}
                      </span>
                    </span>
                    <span className="truncate text-[10px] text-t3" title={p.date_from_file ? V.dateFromFile : undefined}>
                      {p.taken_at ?? '—'}
                      {p.date_from_file && ' *'}
                    </span>
                  </div>
                </button>
              )
            })}
          </div>
        ))}
      </div>
      <span className="sr-only">{TEXTS.grid.hint}</span>
    </div>
  )
}
