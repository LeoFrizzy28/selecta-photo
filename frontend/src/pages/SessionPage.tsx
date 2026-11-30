import { AlertTriangle, CheckCircle2, Circle, Loader2 } from 'lucide-react'
import { useCallback, useEffect, useState } from 'react'
import { Link, Navigate, useParams } from 'react-router-dom'
import { api, ApiError } from '../api.ts'
import type { AnalysisStatus, Group, Photo, Progress, Session, Stats } from '../api.ts'
import EvaluationPanel from '../components/EvaluationPanel.tsx'
import GroupsView from '../components/GroupsView.tsx'
import { useSessionKnown } from '../components/useSessionKnown.ts'
import { useSessions } from '../components/SessionsContext.tsx'
import { formatCost } from '../format.ts'
import { TEXTS } from '../texts.ts'

const P = TEXTS.processing
// Stati in cui l'analisi locale è attesa o in corso: la pagina continua ad aggiornarsi.
const ACTIVE: AnalysisStatus[] = ['pending', 'queued', 'running']

function Phases({ done }: { done: boolean }) {
  const steps = [
    { label: P.previews, state: done ? 'done' : 'active' },
    { label: P.localAnalysis, state: 'todo' },
    { label: P.aiEvaluation, state: 'todo' },
  ]
  return (
    <ol className="flex items-center gap-6">
      {steps.map((s) => (
        <li key={s.label} className="flex items-center gap-2 text-xs">
          {s.state === 'done' ? (
            <CheckCircle2 size={14} className="text-green" />
          ) : s.state === 'active' ? (
            <Loader2 size={14} className="animate-spin text-blue" />
          ) : (
            <Circle size={14} className="text-t4" />
          )}
          <span className={s.state === 'todo' ? 'text-t4' : 'font-bold text-t1'}>{s.label}</span>
        </li>
      ))}
    </ol>
  )
}

export default function SessionPage() {
  const id = Number(useParams().id)
  const { refresh } = useSessions()
  const known = useSessionKnown(id) // una sessione che non esiste più si dimentica senza chiederla al server
  const [cost, setCost] = useState<Stats['ai'] | null>(null)
  const [session, setSession] = useState<Session | null>(null)
  const [progress, setProgress] = useState<Progress | null>(null)
  const [photos, setPhotos] = useState<Photo[] | null>(null)
  const [groups, setGroups] = useState<Group[] | null>(null)
  const [missing, setMissing] = useState(false)
  const [failed, setFailed] = useState(false)
  const [reloadKey, setReloadKey] = useState(0) // cambia quando si rilancia l'analisi

  // Cambio di sessione: azzera lo stato (pattern "reset during render").
  const [prevId, setPrevId] = useState(id)
  if (prevId !== id) {
    setPrevId(id)
    setSession(null)
    setProgress(null)
    setPhotos(null)
    setGroups(null)
    setMissing(false)
    setFailed(false)
    setCost(null)
  }

  useEffect(() => {
    if (!Number.isInteger(id) || known !== 'known') return
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    let loaded = false
    let wasAnalyzing = false

    const poll = async () => {
      try {
        const p = await api.progress(id)
        if (cancelled) return
        setProgress(p)
        if (p.status === 'processing' || p.status === 'new') {
          timer = setTimeout(poll, 500)
          return
        }
        refresh()
        const analyzing = p.status === 'done' && ACTIVE.includes(p.analysis.status)
        // Le foto si ricaricano alla prima volta e quando l'analisi finisce (arrivano badge e punteggi).
        if (!loaded || (wasAnalyzing && !analyzing)) {
          const done = p.status === 'done'
          const [s, ph, gr] = await Promise.all([
            api.session(id),
            done ? api.photos(id) : Promise.resolve([]),
            done ? api.groups(id) : Promise.resolve([]),
          ])
          if (cancelled) return
          setSession(s)
          setPhotos(ph)
          setGroups(gr)
          loaded = true
        }
        wasAnalyzing = analyzing
        if (analyzing) timer = setTimeout(poll, 700)
      } catch (e) {
        if (cancelled) return
        if (e instanceof ApiError && e.status === 404) setMissing(true)
        else setFailed(true)
      }
    }
    api
      .session(id)
      .then((s) => !cancelled && setSession(s))
      .catch(() => {})
    poll()
    return () => {
      cancelled = true
      if (timer) clearTimeout(timer)
    }
  }, [id, known, refresh, reloadKey])

  // Costo reale delle richieste AI per l'intestazione («API Cost»).
  const photosReady = photos !== null
  useEffect(() => {
    if (!photosReady) return
    let cancelled = false
    api
      .stats(id)
      .then((st) => !cancelled && setCost(st.ai))
      .catch(() => {})
    return () => {
      cancelled = true
    }
  }, [id, photosReady, reloadKey])

  // Fine della valutazione AI: si ricaricano foto e gruppi (punteggi, motivazioni, scelta AI).
  const reload = useCallback(() => setReloadKey((k) => k + 1), [])

  if (known === 'gone' || missing || !Number.isInteger(id)) {
    if (missing) refresh()
    return <Navigate to="/" replace />
  }
  if (failed) return <Message tone="error">{P.loadError}</Message>
  if (!progress) return null

  const running = progress.status === 'processing' || progress.status === 'new'
  const pct = progress.total > 0 ? Math.round(((progress.processed + progress.skipped) / progress.total) * 100) : running ? 0 : 100
  const title = session?.name || session?.folder || ''

  return (
    <div className="flex h-full flex-col">
      <header className="flex flex-wrap items-end justify-between gap-2 border-b border-bd px-6 py-4">
        <div className="min-w-0">
          <h1 className="truncate text-2xl font-bold tracking-tight text-t1">{title}</h1>
          <p className="truncate text-xs text-t3" title={session?.folder}>
            {session?.folder}
          </p>
        </div>
        {!running && photos && (
          <div className="flex items-center gap-5 text-xs">
            {session && (
              <span className="text-t3">
                {TEXTS.review.profile}:{' '}
                <span className="font-bold text-t1">
                  {session.profile.name} · {TEXTS.newSession.rigors[session.rigor].name}
                </span>
              </span>
            )}
            {cost && (
              <span className="text-t3" data-testid="api-cost">
                {TEXTS.review.apiCost}:{' '}
                <span className="font-bold text-t1">{cost.local ? TEXTS.stats.spendLocal : formatCost(cost.cost)}</span>
              </span>
            )}
            <span className="lbl">{TEXTS.grid.photos(photos.length)}</span>
            {photos.length > 0 && (
              <Link to={`/sessions/${id}/export`} className="rounded bg-pbg px-4 py-2 font-bold text-pt hover:opacity-90">
                {TEXTS.review.exportButton}
              </Link>
            )}
          </div>
        )}
        {running && <span className="text-xl font-bold text-t1">{pct}%</span>}
      </header>

      {running && (
        <div className="mx-auto flex w-full max-w-3xl flex-col gap-6 px-6 py-10">
          <Phases done={false} />
          <div
            className="h-2 overflow-hidden rounded bg-chip"
            role="progressbar"
            aria-valuenow={pct}
            aria-valuemin={0}
            aria-valuemax={100}
          >
            <div className="h-full bg-blue transition-all" style={{ width: `${pct}%` }} />
          </div>
          <div className="flex gap-8 text-xs">
            <Counter label={P.photos} value={`${progress.processed} / ${progress.total}`} />
            <Counter label={P.skippedLabel} value={String(progress.skipped)} />
          </div>
        </div>
      )}

      {!running && (progress.status === 'failed' || progress.status === 'interrupted') && (
        <div className="p-6">
          <Alert>{progress.status === 'failed' ? P.failed : P.interrupted}</Alert>
        </div>
      )}

      {!running && progress.status === 'done' && (
        <AnalysisBanner
          analysis={progress.analysis}
          onRun={() =>
            api
              .analyze(id)
              .then(() => setReloadKey((k) => k + 1))
              .catch(() => setFailed(true))
          }
        />
      )}

      {!running && progress.status === 'done' && progress.analysis.status === 'done' && photos && photos.length > 0 && (
        <EvaluationPanel key={id} sessionId={id} onFinished={reload} />
      )}

      {!running && progress.skipped > 0 && (
        <details className="mx-6 mt-4 rounded border border-amberbd bg-amberbg p-3 text-xs text-amber">
          <summary className="cursor-pointer font-bold">{P.skipped(progress.skipped)}</summary>
          <ul className="mt-2 max-h-40 overflow-y-auto text-t2">
            {progress.errors.map((e) => (
              <li key={e.path} className="truncate">
                {e.path} — {P.reasons[e.reason] ?? e.reason}
              </li>
            ))}
          </ul>
        </details>
      )}

      {!running && (progress.notices?.length ?? 0) > 0 && (
        <details className="mx-6 mt-4 rounded border border-bd bg-sf p-3 text-xs text-t2" data-testid="import-notices">
          <summary className="cursor-pointer font-bold">{P.noticesTitle(progress.notices.length)}</summary>
          <ul className="mt-2 max-h-40 overflow-y-auto text-t3">
            {progress.notices.map((e) => (
              <li key={e.path} className="truncate">
                {e.path} — {P.notices[e.reason] ?? e.reason}
              </li>
            ))}
          </ul>
        </details>
      )}

      {!running && progress.status === 'done' && photos && photos.length === 0 && (
        <div className="p-6 text-xs text-t3">{P.noPhotos}</div>
      )}

      {!running && photos && groups && photos.length > 0 && (
        <div className="min-h-0 flex-1">
          <GroupsView key={id} sessionId={id} photos={photos} groups={groups} onGroups={setGroups} />
        </div>
      )}
    </div>
  )
}

function AnalysisBanner({ analysis, onRun }: { analysis: Progress['analysis']; onRun: () => void }) {
  const A = TEXTS.analysis
  if (analysis.status === 'done') return null
  if (ACTIVE.includes(analysis.status)) {
    return (
      <div className="mx-6 mt-4 flex items-center gap-2 text-xs text-t2" role="status">
        <Loader2 size={14} className="animate-spin text-blue" />{' '}
        {analysis.status === 'queued' ? A.queued : A.running(analysis.analyzed, analysis.total)}
      </div>
    )
  }
  return (
    <div className="mx-6 mt-4 flex items-center gap-3 rounded border border-amberbd bg-amberbg p-3 text-xs text-amber">
      <span>{analysis.status === 'failed' ? A.failed : A.interrupted}</span>
      <button type="button" onClick={onRun} className="font-bold underline">
        {A.run}
      </button>
    </div>
  )
}

function Counter({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <div className="lbl">{label}</div>
      <div className="text-lg font-bold text-t1">{value}</div>
    </div>
  )
}

function Alert({ children }: { children: string }) {
  return (
    <div className="flex items-start gap-2.5 rounded border border-redbd bg-redbg p-3 text-xs text-red">
      <AlertTriangle size={14} className="mt-0.5 shrink-0" /> {children}
    </div>
  )
}

function Message({ children }: { children: string; tone: 'error' }) {
  return (
    <div className="p-6">
      <Alert>{children}</Alert>
    </div>
  )
}
