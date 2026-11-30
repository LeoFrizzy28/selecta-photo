import { Check, ChevronLeft, ChevronRight, X } from 'lucide-react'
import { api } from '../api.ts'
import type { Photo } from '../api.ts'
import type { PhotoState } from '../decisions.ts'
import { TEXTS } from '../texts.ts'
import Badges from './Badges.tsx'
import { RawBadge, StateLabel } from './PhotoGrid.tsx'

const V = TEXTS.viewer
const D = TEXTS.defects

// Photo Detail: anteprima grande con frecce, dati EXIF, punteggi, motivazione dell'AI e i pulsanti
// «Keep Shot» e «Reject». I tasti li gestisce GroupsView (un solo ascoltatore): Esc o Spazio chiudono.
export default function Viewer({
  sessionId,
  photos,
  index,
  onIndex,
  onClose,
  aiPickId = null,
  stateOf,
  onKeep,
  onReject,
}: {
  sessionId: number
  photos: Photo[]
  index: number
  onIndex: (i: number) => void
  onClose: () => void
  aiPickId?: number | null
  stateOf: (photoId: number) => PhotoState
  onKeep: () => void
  onReject: () => void
}) {
  const photo = photos[index]
  const go = (d: number) => onIndex(Math.min(photos.length - 1, Math.max(0, index + d)))

  if (!photo) return null
  const hasExif = Boolean(photo.taken_at || photo.camera || photo.lens || photo.shutter || photo.aperture || photo.iso)
  const rows: [string, string | number | null][] = [
    [V.dateTime, photo.taken_at && photo.date_from_file ? `${photo.taken_at} *` : photo.taken_at],
    [V.camera, photo.camera],
    [V.lens, photo.lens],
    [V.shutter, photo.shutter],
    [V.aperture, photo.aperture],
    [V.iso, photo.iso],
  ]

  return (
    <div
      className="fixed inset-0 z-40 flex bg-bg"
      role="dialog"
      aria-modal="true"
      aria-label={photo.name}
      data-review-detail
    >
      <div className="relative flex min-w-0 flex-1 flex-col">
        <div className="flex h-12 items-center justify-between border-b border-bd px-4">
          <button type="button" onClick={onClose} className="flex items-center gap-2 text-xs text-t2 hover:text-t1">
            <ChevronLeft size={14} /> {V.back}
          </button>
          <span className="flex items-center gap-2 text-xs text-t3">
            {index + 1} / {photos.length}
            <RawBadge photo={photo} />
          </span>
          <div className="flex items-center gap-2">
            <StateLabel state={stateOf(photo.id)} />
            <DecisionButtons onKeep={onKeep} onReject={onReject} />
          </div>
        </div>
        <div className="relative flex min-h-0 flex-1 items-center justify-center bg-photobg">
          <img
            key={photo.id}
            src={api.previewUrl(sessionId, photo.id)}
            alt={photo.name}
            className="max-h-full max-w-full object-contain"
          />
          <button
            type="button"
            aria-label={V.previous}
            disabled={index === 0}
            onClick={() => go(-1)}
            className="absolute left-3 rounded-full border border-bd bg-sf p-2 text-t1 disabled:opacity-30"
          >
            <ChevronLeft size={18} />
          </button>
          <button
            type="button"
            aria-label={V.next}
            disabled={index === photos.length - 1}
            onClick={() => go(1)}
            className="absolute right-3 rounded-full border border-bd bg-sf p-2 text-t1 disabled:opacity-30"
          >
            <ChevronRight size={18} />
          </button>
        </div>
      </div>
      <aside className="hidden w-80 shrink-0 flex-col gap-5 overflow-y-auto border-l border-bd bg-sf p-5 md:flex">
        <div className="flex items-start justify-between gap-2">
          <span className="break-all text-sm font-bold text-tw">{photo.name}</span>
          <button type="button" onClick={onClose} aria-label={V.back} className="text-t3 hover:text-t1">
            <X size={16} />
          </button>
        </div>
        <AiSection photo={photo} isPick={photo.id === aiPickId} />
        <section>
          <div className="lbl mb-2">{D.quality}</div>
          {photo.metrics ? (
            <>
              <dl className="mb-2 flex gap-6 text-xs">
                <div>
                  <dt className="text-t3">{D.sharpness}</dt>
                  <dd className="font-bold text-t1">{photo.metrics.sharpness}</dd>
                </div>
                <div>
                  <dt className="text-t3">{D.exposure}</dt>
                  <dd className="font-bold text-t1">{photo.metrics.exposure}</dd>
                </div>
              </dl>
              {photo.defects.length > 0 ? <Badges defects={photo.defects} /> : <div className="text-xs text-t3">{D.none}</div>}
            </>
          ) : (
            <div className="text-xs text-t3">{D.notAnalyzed}</div>
          )}
        </section>
        <section>
          <div className="lbl mb-2">{V.exif}</div>
          {hasExif ? (
            <dl className="flex flex-col gap-1.5 text-xs">
              {rows.map(([k, v]) => (
                <div key={k} className="flex justify-between gap-3">
                  <dt className="text-t3">{k}</dt>
                  <dd className="text-right text-t1">{v ?? '—'}</dd>
                </div>
              ))}
              {photo.date_from_file && <div className="text-[10px] text-t3">* {V.dateFromFile}</div>}
            </dl>
          ) : (
            <div className="text-xs">
              <div className="font-bold text-t2">{V.noExif}</div>
              <div className="text-t3">{V.noExifBody}</div>
            </div>
          )}
        </section>
      </aside>
    </div>
  )
}

// «Reject» e «Keep Shot»: stesso componente nel dettaglio e nel riquadro fluttuante.
export function DecisionButtons({ onKeep, onReject }: { onKeep: () => void; onReject: () => void }) {
  return (
    <div className="flex items-center gap-2">
      <button
        type="button"
        onClick={onReject}
        className="flex items-center gap-1.5 rounded border border-redbd bg-redbg px-3 py-1.5 text-xs font-bold text-red hover:opacity-80"
      >
        <X size={12} /> {TEXTS.review.reject}
      </button>
      <button
        type="button"
        onClick={onKeep}
        className="flex items-center gap-1.5 rounded bg-pbg px-3 py-1.5 text-xs font-bold text-pt hover:opacity-80"
      >
        <Check size={12} /> {TEXTS.review.keep}
      </button>
    </div>
  )
}

// Riquadro «AI Evaluation»: punteggio, motivazione e difetti indicati dall'AI (Fase 7).
function AiSection({ photo, isPick }: { photo: Photo; isPick: boolean }) {
  const E = TEXTS.evaluation
  const ai = photo.ai
  return (
    <section>
      <div className="lbl mb-2 flex items-center gap-2">
        {E.reason}
        {isPick && (
          <span className="rounded bg-pbg px-1.5 py-0.5 text-[10px] text-pt" title={E.aiPickTip}>
            {E.aiPick}
          </span>
        )}
      </div>
      {!ai ? (
        <div className="text-xs text-t3">{E.notEvaluated}</div>
      ) : ai.error ? (
        <div className="text-xs text-amber">{E.photoError}</div>
      ) : (
        <div className="flex flex-col gap-2 text-xs">
          <div>
            <span className="text-t3">{E.score} </span>
            <span className="text-lg font-bold text-t1">{ai.score}</span>
            <span className="text-t3"> / 10</span>
          </div>
          <p className="text-t1">{ai.reason || E.noNote}</p>
          {ai.defects.length > 0 && (
            <div>
              <div className="text-t3">{E.aiDefects}</div>
              <ul className="mt-1 flex flex-wrap gap-1">
                {ai.defects.map((d) => (
                  <li key={d} className="rounded border border-bd bg-chip px-1.5 py-0.5 text-[10px] text-t2">
                    {d}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
    </section>
  )
}
