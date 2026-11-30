import { AlertTriangle, CheckCircle2, Loader2, Sparkles, Square } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import { formatCost, formatDate } from '../format.ts'
import { Link } from 'react-router-dom'
import { api, ApiError } from '../api.ts'
import type { EvalEstimate, EvalProgress } from '../api.ts'
import { TEXTS } from '../texts.ts'

const E = TEXTS.evaluation

const fmt = (n: number) => n.toLocaleString('en-US')

function errorText(kind: string | null): string {
  return (kind && E.errors[kind]) || E.errors.generic
}

// Valutazione AI della sessione (Fase 7): stima con «Continue»/«Cancel», avanzamento con
// contatori e «Stop», esito finale. `onFinished` ricarica foto e gruppi con i risultati.
export default function EvaluationPanel({ sessionId, onFinished }: { sessionId: number; onFinished: () => void }) {
  const [progress, setProgress] = useState<EvalProgress | null>(null)
  const [estimate, setEstimate] = useState<EvalEstimate | null>(null)
  const [estimating, setEstimating] = useState(false)
  // null = nessun errore; kind null = errore senza tipo dichiarato
  const [failure, setFailure] = useState<{ kind: string | null } | null>(null)
  const [busy, setBusy] = useState(false)
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const alive = useRef(true)
  const finishedRef = useRef(onFinished)
  const lastStatus = useRef<string | null>(null)
  useEffect(() => {
    finishedRef.current = onFinished
  }, [onFinished])

  const loadEstimate = useCallback(async () => {
    setEstimating(true)
    setFailure(null)
    try {
      const e = await api.evalEstimate(sessionId)
      if (alive.current) setEstimate(e)
    } catch (e) {
      if (alive.current) setFailure({ kind: e instanceof ApiError ? e.kind : null })
    } finally {
      if (alive.current) setEstimating(false)
    }
  }, [sessionId])

  // Cambia dopo «Continue» e «Stop»: l'aggiornamento periodico riparte.
  const [tick, setTick] = useState(0)

  useEffect(() => {
    alive.current = true
    let first = tick === 0
    const run = async () => {
      try {
        const p = await api.evalProgress(sessionId)
        if (!alive.current) return
        // Fine di una valutazione seguita da qui: foto e gruppi si ricaricano con i risultati.
        if (lastStatus.current === 'running' && p.status !== 'running') finishedRef.current()
        lastStatus.current = p.status
        setProgress(p)
        if (p.status === 'running') timer.current = setTimeout(run, 700)
        // Finita l'analisi locale, la prima volta compare subito il pannello della stima.
        else if (first && p.status === 'idle') void loadEstimate()
      } catch {
        // errore temporaneo di lettura: si riprova tra poco
        if (alive.current) timer.current = setTimeout(run, 2000)
      }
      first = false
    }
    void run()
    return () => {
      alive.current = false
      clearTimeout(timer.current)
    }
  }, [sessionId, tick, loadEstimate])

  const start = async () => {
    setBusy(true)
    setFailure(null)
    try {
      await api.evalStart(sessionId)
      setEstimate(null)
      setTick((t) => t + 1)
    } catch (e) {
      setFailure({ kind: e instanceof ApiError ? e.kind : null })
    } finally {
      setBusy(false)
    }
  }

  const stop = async () => {
    setBusy(true)
    try {
      await api.evalCancel(sessionId)
    } catch {
      // già finita: il prossimo aggiornamento mostra lo stato reale
    } finally {
      setBusy(false)
      setTick((t) => t + 1)
    }
  }

  if (!progress) return null
  const running = progress.status === 'running'
  const needsSettings = failure?.kind === 'no_key' || failure?.kind === 'provider_not_configured'

  return (
    <section className="mx-6 mt-4 rounded-lg border border-bd bg-sf p-4 text-xs" aria-label={E.title}>
      <div className="mb-3 flex items-center gap-2">
        <Sparkles size={14} className="text-blue" />
        <span className="lbl">{E.title}</span>
        {progress.model && <span className="text-t3">· {progress.model}</span>}
      </div>

      {running && <Running progress={progress} busy={busy} onStop={stop} />}

      {!running && estimate && (
        <EstimateView estimate={estimate} busy={busy} onContinue={start} onCancel={() => setEstimate(null)} />
      )}

      {!running && !estimate && (
        <Outcome progress={progress} estimating={estimating} onRun={() => void loadEstimate()} />
      )}

      {failure && (
        <div className="mt-3 flex items-center gap-2 text-red" role="alert">
          <AlertTriangle size={14} className="shrink-0" /> {errorText(failure.kind)}
          {needsSettings && (
            <Link to="/settings" className="font-bold underline">
              {E.openSettings}
            </Link>
          )}
        </div>
      )}
    </section>
  )
}

function Counters({ items }: { items: [string, string][] }) {
  return (
    <dl className="flex flex-wrap gap-x-8 gap-y-2">
      {items.map(([label, value]) => (
        <div key={label}>
          <dt className="lbl">{label}</dt>
          <dd className="text-lg font-bold text-t1">{value}</dd>
        </div>
      ))}
    </dl>
  )
}

function Running({ progress, busy, onStop }: { progress: EvalProgress; busy: boolean; onStop: () => void }) {
  const pct = progress.total > 0 ? Math.round(((progress.done + progress.errors) / progress.total) * 100) : 0
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-2 text-t2" role="status">
        <Loader2 size={14} className="animate-spin text-blue" /> {E.progress(progress.done, progress.total)}
      </div>
      <div className="h-2 overflow-hidden rounded bg-chip" role="progressbar" aria-valuenow={pct} aria-valuemin={0} aria-valuemax={100}>
        <div className="h-full bg-blue transition-all" style={{ width: `${pct}%` }} />
      </div>
      <Counters
        items={[
          [E.photos, `${progress.done} / ${progress.total}`],
          [E.requests, fmt(progress.requests)],
          [E.tokens, fmt(progress.tokens_in + progress.tokens_out)],
          [E.realCost, formatCost(progress.cost)],
        ]}
      />
      {progress.retry_in > 0 && <div className="text-amber">{E.rateLimit(progress.retry_in)}</div>}
      <div>
        <button type="button" className="btn btn-s" onClick={onStop} disabled={busy}>
          <Square size={12} /> {E.stop}
        </button>
      </div>
    </div>
  )
}

function EstimateView({
  estimate,
  busy,
  onContinue,
  onCancel,
}: {
  estimate: EvalEstimate
  busy: boolean
  onContinue: () => void
  onCancel: () => void
}) {
  const cost = estimate.local ? E.localCost : estimate.cost === null ? E.unknownCost : formatCost(estimate.cost)
  return (
    <div className="flex flex-col gap-3">
      <div className="font-bold text-t1">{E.estimateTitle}</div>
      <div className="text-t3" data-testid="estimate-profile">
        {E.profileRigor(estimate.profile.name, TEXTS.newSession.rigors[estimate.rigor].name)}
      </div>
      {estimate.profile_missing && (
        <div className="flex items-center gap-1.5 text-amber" role="status" data-testid="profile-missing">
          <AlertTriangle size={12} /> {E.profileMissing}
        </div>
      )}
      <Counters
        items={[
          [E.photos, fmt(estimate.photos)],
          [E.candidates, fmt(estimate.candidates)],
          [E.requests, fmt(estimate.requests)],
          [E.tokens, fmt(estimate.tokens_in + estimate.tokens_out)],
          [E.estCost, cost],
        ]}
      />
      <ul className="text-t3">
        {estimate.excluded > 0 && <li>{E.excluded(estimate.excluded)}</li>}
        {estimate.cached > 0 && <li>{E.cached(estimate.cached)}</li>}
        {estimate.candidates === 0 && <li>{E.noCandidates}</li>}
        {estimate.candidates > 0 && estimate.requests === 0 && <li>{E.nothingToSend}</li>}
        {!estimate.local && <li>{E.pricesAsOf(formatDate(estimate.prices_as_of))}</li>}
        {estimate.pricing_warning && <li className="text-amber">{E.pricingWarning}</li>}
      </ul>
      <div className="flex gap-2">
        <button type="button" className="btn btn-p" onClick={onContinue} disabled={busy}>
          {E.continue}
        </button>
        <button type="button" className="btn btn-s" onClick={onCancel} disabled={busy}>
          {E.cancel}
        </button>
      </div>
    </div>
  )
}

function Outcome({ progress, estimating, onRun }: { progress: EvalProgress; estimating: boolean; onRun: () => void }) {
  const s = progress.status
  const label = s === 'idle' ? E.run : s === 'done' ? E.runAgain : E.resume
  let message: string | null = null
  if (s === 'done') message = E.done(progress.done)
  else if (s === 'cancelled') message = E.cancelled
  else if (s === 'interrupted') message = E.interrupted
  else if (s === 'failed') message = `${E.failed} ${errorText(progress.error)}`
  const tone = s === 'failed' ? 'text-red' : s === 'done' ? 'text-t2' : 'text-amber'
  return (
    <div className="flex flex-col gap-3">
      {message && (
        <div className={`flex items-center gap-2 ${tone}`} role="status">
          {s === 'done' ? <CheckCircle2 size={14} className="text-green" /> : <AlertTriangle size={14} />} {message}
        </div>
      )}
      {progress.errors > 0 && <div className="text-amber">{E.photoErrors(progress.errors)}</div>}
      {s !== 'idle' && (
        <Counters
          items={[
            [E.requests, fmt(progress.requests)],
            [E.tokens, fmt(progress.tokens_in + progress.tokens_out)],
            [E.realCost, formatCost(progress.cost)],
          ]}
        />
      )}
      {progress.session.requests > progress.requests && (
        <div className="text-t3">{E.sessionTotal(progress.session.requests, formatCost(progress.session.cost))}</div>
      )}
      <div>
        <button type="button" className="btn btn-s" onClick={onRun} disabled={estimating}>
          {estimating ? <Loader2 size={12} className="animate-spin" /> : <Sparkles size={12} />}{' '}
          {estimating ? E.estimating : label}
        </button>
      </div>
    </div>
  )
}
