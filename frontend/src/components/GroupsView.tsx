import { MoreHorizontal } from 'lucide-react'
import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { api } from '../api.ts'
import type { Group, Photo } from '../api.ts'
import { isReviewed, matchesFilter, photoState } from '../decisions.ts'
import type { Filter } from '../decisions.ts'
import { timeOf } from '../format.ts'
import { createKeyHandler, toKeyEvent } from '../reviewKeys.ts'
import type { KeyHandlers } from '../reviewKeys.ts'
import { TEXTS } from '../texts.ts'
import type { PhotoState } from '../decisions.ts'
import PhotoGrid, { StateLabel } from './PhotoGrid.tsx'
import SceneList from './SceneList.tsx'
import { useDecisions } from './useDecisions.ts'
import Viewer, { DecisionButtons } from './Viewer.tsx'

const S = TEXTS.scenes
const R = TEXTS.review

// Vista a gruppi: scene a sinistra, foto della scena scelta al centro, vista ingrandita sopra.
export default function GroupsView({
  sessionId,
  photos,
  groups,
  onGroups,
}: {
  sessionId: number
  photos: Photo[]
  groups: Group[]
  onGroups: (g: Group[]) => void
}) {
  const { user, error: decisionError, decide } = useDecisions(sessionId)
  const [filter, setFilter] = useState<Filter>('all')
  const [groupId, setGroupId] = useState<number | null>(groups[0]?.id ?? null)
  const [selected, setSelected] = useState(0)
  const [viewer, setViewer] = useState(false)
  const [menu, setMenu] = useState(false)
  const [error, setError] = useState(false)
  const [busy, setBusy] = useState(false)
  const menuRef = useRef<HTMLDivElement>(null)

  const byId = useMemo(() => new Map(photos.map((p) => [p.id, p])), [photos])
  // Scene visibili con il filtro attivo; quella aperta resta visibile anche se, dopo una
  // decisione, non corrisponde più (altrimenti sparirebbe da sotto le mani).
  const visible = useMemo(
    () => groups.filter((g) => g.id === groupId || matchesFilter(g, user, filter)),
    [groups, user, filter, groupId],
  )
  const reviewedCount = useMemo(() => groups.filter((g) => isReviewed(g, user)).length, [groups, user])
  const gIndex = Math.max(0, visible.findIndex((g) => g.id === groupId))
  const group: Group | undefined = visible[gIndex]
  const groupPhotos = useMemo(
    () => (group ? group.photo_ids.map((id) => byId.get(id)).filter((p): p is Photo => p !== undefined) : []),
    [group, byId],
  )

  const pickGroup = useCallback((id: number) => {
    setGroupId(id)
    setSelected(0)
    setMenu(false)
  }, [])

  // Su/giù: scena precedente o successiva (spec UI: scorciatoie).
  const moveGroup = useCallback(
    (dir: -1 | 1) => {
      const next = visible[Math.min(visible.length - 1, Math.max(0, gIndex + dir))]
      if (next) pickGroup(next.id)
    },
    [visible, gIndex, pickGroup],
  )

  const openViewer = useCallback((i: number) => {
    setSelected(i)
    setViewer(true)
  }, [])
  const closeViewer = useCallback(() => setViewer(false), [])

  useEffect(() => {
    if (!menu) return
    const onDown = (e: MouseEvent) => {
      if (!menuRef.current?.contains(e.target as Node)) setMenu(false)
    }
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && setMenu(false)
    document.addEventListener('mousedown', onDown)
    document.addEventListener('keydown', onKey)
    return () => {
      document.removeEventListener('mousedown', onDown)
      document.removeEventListener('keydown', onKey)
    }
  }, [menu])

  const edit = async (run: () => Promise<Group[]>, after: (next: Group[]) => number | null) => {
    setMenu(false)
    setBusy(true)
    setError(false)
    try {
      const next = await run()
      onGroups(next)
      const id = after(next)
      if (id !== null) setGroupId(id)
      setSelected(0)
    } catch {
      setError(true)
    } finally {
      setBusy(false)
    }
  }

  const nextGroup = groups[groups.findIndex((g) => g.id === group?.id) + 1]
  const merge = () => {
    if (!group || !nextGroup) return
    const keep = Math.min(group.id, nextGroup.id)
    void edit(() => api.mergeGroups(sessionId, [group.id, nextGroup.id]), () => keep)
  }
  // «Split group»: la foto selezionata e le successive diventano una nuova scena.
  const canSplit = Boolean(group) && selected > 0 && selected < groupPhotos.length
  const split = () => {
    if (!group || !canSplit) return
    const known = new Set(groups.map((g) => g.id))
    const moved = groupPhotos.slice(selected).map((p) => p.id)
    void edit(
      () => api.splitGroup(sessionId, group.id, moved),
      (res) => res.find((g) => !known.has(g.id))?.id ?? null,
    )
  }

  const selectedPhoto: Photo | undefined = groupPhotos[selected]
  const stateOf = useCallback(
    (photoId: number) => (group ? photoState(group, photoId, user) : 'drop'),
    [group, user],
  )
  const choose = useCallback(
    (choice: 'keep' | 'reject') => {
      if (group && selectedPhoto) decide(selectedPhoto.id, group.id, choice)
    },
    [group, selectedPhoto, decide],
  )

  // Un solo ascoltatore per tutta la vista (griglia e Photo Detail): vedi reviewKeys.ts.
  // Il gestore legge sempre lo stato aggiornato tramite il ref, senza ricollegarsi a ogni tasto.
  const live = useRef({ detailOpen: viewer, handlers: {} as KeyHandlers })
  useEffect(() => {
    live.current = {
      detailOpen: viewer,
      handlers: {
        prev: () => setSelected((i) => Math.max(0, i - 1)),
        next: () => setSelected((i) => Math.min(groupPhotos.length - 1, i + 1)),
        groupPrev: () => moveGroup(-1),
        groupNext: () => moveGroup(1),
        keep: () => choose('keep'),
        reject: () => choose('reject'),
        toggleDetail: () => setViewer((v) => (groupPhotos.length > 0 ? !v : false)),
        close: () => setViewer(false),
      },
    }
  })
  useEffect(() => {
    const handle = createKeyHandler(() => live.current)
    const onKey = (e: KeyboardEvent) => void handle(toKeyEvent(e))
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [])

  if (!group) return <div className="p-6 text-xs text-t3">{S.loadError}</div>

  return (
    <div className="flex h-full min-h-0">
      <SceneList
        groups={visible}
        total={groups.length}
        reviewed={reviewedCount}
        isReviewed={(g) => isReviewed(g, user)}
        filter={filter}
        onFilter={setFilter}
        selectedId={group.id}
        onSelect={pickGroup}
      />
      <section className="flex min-w-0 flex-1 flex-col">
        <div className="flex h-12 shrink-0 items-center justify-between gap-3 border-b border-bd px-4">
          <div className="flex min-w-0 items-baseline gap-3">
            <h2 className="truncate text-sm font-bold text-t1">{S.scene(group.index)}</h2>
            <span className="text-xs text-t3">
              {timeOf(group.start)} · {S.shots(group.count)}
            </span>
          </div>
          <div className="flex items-center gap-3">
            {(error || decisionError) && (
              <span className="text-xs text-red" role="alert">
                {error ? S.editError : decisionError === 'save' ? R.saveError : R.loadError}
              </span>
            )}
            <div className="relative" ref={menuRef}>
              <button
                type="button"
                onClick={() => setMenu((m) => !m)}
                disabled={busy}
                aria-label={S.actions}
                aria-haspopup="menu"
                aria-expanded={menu}
                className="rounded border border-bd p-1.5 text-t2 hover:bg-hov disabled:opacity-50"
              >
                <MoreHorizontal size={14} />
              </button>
              {menu && (
                <div role="menu" className="absolute right-0 top-full z-30 mt-1 w-56 rounded border border-bd bg-sf p-1 shadow-lg">
                  <button
                    type="button"
                    role="menuitem"
                    onClick={merge}
                    disabled={!nextGroup}
                    className="block w-full rounded px-3 py-2 text-left text-xs text-t1 hover:bg-hov disabled:text-t4 disabled:hover:bg-transparent"
                  >
                    {S.mergeNext}
                  </button>
                  <button
                    type="button"
                    role="menuitem"
                    onClick={split}
                    disabled={!canSplit}
                    title={S.splitTip}
                    className="block w-full rounded px-3 py-2 text-left text-xs text-t1 hover:bg-hov disabled:text-t4 disabled:hover:bg-transparent"
                  >
                    {S.split}
                  </button>
                </div>
              )}
            </div>
          </div>
        </div>
        <div className="relative min-h-0 flex-1">
          <PhotoGrid
            key={group.id}
            sessionId={sessionId}
            photos={groupPhotos}
            selected={selected}
            onSelect={setSelected}
            onOpen={openViewer}
            recommendedId={group.recommended_photo}
            aiPickId={group.ai_pick}
            stateOf={stateOf}
          />
          {selectedPhoto && !viewer && (
            <EvaluationCard
              photo={selectedPhoto}
              state={stateOf(selectedPhoto.id)}
              onKeep={() => choose('keep')}
              onReject={() => choose('reject')}
            />
          )}
        </div>
        <KeysBar />
      </section>
      {viewer && (
        <Viewer
          sessionId={sessionId}
          photos={groupPhotos}
          index={selected}
          onIndex={setSelected}
          onClose={closeViewer}
          aiPickId={group.ai_pick}
          stateOf={stateOf}
          onKeep={() => choose('keep')}
          onReject={() => choose('reject')}
        />
      )}
    </div>
  )
}

// Riquadro fluttuante «AI Evaluation»: motivazione dell'AI per la foto selezionata, con
// «Reject» e «Keep Shot». Senza motivazione: «No AI note for this shot».
function EvaluationCard({
  photo,
  state,
  onKeep,
  onReject,
}: {
  photo: Photo
  state: PhotoState
  onKeep: () => void
  onReject: () => void
}) {
  const ai = photo.ai
  const note = !ai ? R.notEvaluated : ai.error ? TEXTS.evaluation.photoError : ai.reason || R.noNote
  return (
    <aside
      className="absolute bottom-4 right-6 z-20 flex w-80 flex-col gap-2.5 rounded-lg border border-bd bg-sf p-3.5 shadow-lg"
      aria-label={R.panelTitle}
      data-testid="evaluation-card"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="lbl">{R.panelTitle}</span>
        <span className="flex items-center gap-2 text-[10px]">
          <StateLabel state={state} />
          {ai?.score != null && <span className="font-bold text-bluet">{ai.score} / 10</span>}
        </span>
      </div>
      <div className="truncate text-xs font-bold text-tw" title={photo.name}>
        {photo.name}
      </div>
      <p className="max-h-24 overflow-y-auto text-xs text-t1">{note}</p>
      <DecisionButtons onKeep={onKeep} onReject={onReject} />
    </aside>
  )
}

// Barra dei tasti rapidi, sempre visibile in basso.
function KeysBar() {
  return (
    <div className="flex shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-t border-bd px-4 py-2 text-[10px] text-t3" aria-label={S.keys}>
      {R.keysBar.map(([key, label]) => (
        <span key={key} className="flex items-center gap-1.5">
          <kbd className="rounded border border-bd bg-chip px-1.5 py-px font-bold text-t2">{key}</kbd>
          {label}
        </span>
      ))}
    </div>
  )
}
