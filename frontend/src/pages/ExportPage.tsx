import { AlertTriangle, ArrowLeft, CheckCircle2, FileCode2, Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, ApiError } from '../api.ts'
import type {
  ExportMode,
  ExportOptions,
  ExportPreview,
  ExportResult,
  ExportStructure,
  Session,
  XmpPreview,
  XmpResult,
} from '../api.ts'
import { formatMb, selectionPath } from '../format.ts'
import { TEXTS } from '../texts.ts'
import { canWriteXmp, xmpPlanDetails, xmpPlanLine, xmpResultLines } from '../xmpStatus.ts'

const X = TEXTS.export

function errorText(e: unknown): string {
  return (e instanceof ApiError && e.kind && X.errors[e.kind]) || X.errors.generic
}

function Radio({
  checked,
  onChange,
  title,
  body,
  disabled = false,
  tag,
}: {
  checked: boolean
  onChange: () => void
  title: string
  body?: string
  disabled?: boolean
  tag?: string
}) {
  return (
    <label
      className={`flex cursor-pointer items-start gap-3 rounded border p-3 text-xs ${
        checked ? 'border-blue bg-bluebg' : 'border-bd bg-sf hover:bg-hov'
      } ${disabled ? 'cursor-not-allowed opacity-50' : ''}`}
    >
      <input type="radio" checked={checked} onChange={onChange} disabled={disabled} className="mt-0.5" />
      <span className="flex flex-col gap-0.5">
        <span className="font-bold text-t1">
          {title} {tag && <span className="ml-1 rounded border border-bd bg-chip px-1.5 py-px text-[10px] text-t3">{tag}</span>}
        </span>
        {body && <span className="text-t3">{body}</span>}
      </span>
    </label>
  )
}

// Export: destinazione (sempre EXPORT_DIR, Selecta_selection, nella cartella della sessione), metodo, struttura,
// elenco e CSV, anteprima dell'operazione e regole di sicurezza.
export default function ExportPage() {
  const id = Number(useParams().id)
  const navigate = useNavigate()
  const [session, setSession] = useState<Session | null>(null)
  const [mode, setMode] = useState<ExportMode>('copy')
  const [structure, setStructure] = useState<ExportStructure>('single')
  const [textList, setTextList] = useState(false)
  const [csv, setCsv] = useState(false)
  // Fase 11: coppie RAW+JPEG (predefinito: entrambi i file)
  const [rawOnly, setRawOnly] = useState(false)
  const [preview, setPreview] = useState<ExportPreview | null>(null)
  const [running, setRunning] = useState(false)
  const [result, setResult] = useState<ExportResult | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!Number.isInteger(id)) return
    let cancelled = false
    api
      .session(id)
      .then((s) => !cancelled && setSession(s))
      .catch((e) => !cancelled && setError(errorText(e)))
    return () => {
      cancelled = true
    }
  }, [id])

  useEffect(() => {
    if (!Number.isInteger(id)) return
    let cancelled = false
    api
      .exportPreview(id, mode, rawOnly)
      .then((p) => {
        if (cancelled) return
        setPreview(p)
        setError(null)
      })
      .catch((e) => !cancelled && setError(errorText(e)))
    return () => {
      cancelled = true
    }
  }, [id, mode, rawOnly, result])

  const run = async () => {
    setRunning(true)
    setError(null)
    setResult(null)
    const options: ExportOptions = { mode, structure, text_list: textList, csv, raw_only: rawOnly }
    try {
      setResult(await api.exportRun(id, options))
    } catch (e) {
      setError(errorText(e))
    } finally {
      setRunning(false)
    }
  }

  const nothing = preview !== null && preview.files === 0 && preview.unsafe_names === 0
  const cross = mode === 'hardlink' && (preview?.hardlink_cross_device ?? 0) > 0

  return (
    <div className="mx-auto flex h-full max-w-3xl flex-col gap-6 overflow-y-auto px-6 py-8">
      <div>
        <Link to={`/sessions/${id}`} className="mb-3 flex items-center gap-1.5 text-xs text-t3 hover:text-t1">
          <ArrowLeft size={12} /> {X.back}
        </Link>
        <h1 className="text-2xl font-bold tracking-tight text-t1">{X.title}</h1>
        <p className="text-xs text-t3">{X.subtitle}</p>
      </div>

      <section className="flex flex-col gap-2">
        <span className="lbl">{X.destination}</span>
        <input
          readOnly
          value={session ? selectionPath(session.folder) : ''}
          aria-label={X.destination}
          className="w-full rounded border border-bd bg-inbg px-3 py-2 text-xs text-t2"
        />
        <span className="text-[10px] text-t3">{X.destinationNote}</span>
      </section>

      <section className="flex flex-col gap-2">
        <span className="lbl">{X.method}</span>
        <div className="grid gap-2 sm:grid-cols-2">
          <Radio checked={mode === 'copy'} onChange={() => setMode('copy')} title={X.copy} body={X.copyBody} />
          <Radio checked={mode === 'hardlink'} onChange={() => setMode('hardlink')} title={X.hardLink} body={X.hardLinkBody} />
        </div>
        {cross && <Note tone="amber">{X.hardLinkWarn}</Note>}
      </section>

      <section className="flex flex-col gap-2">
        <span className="lbl">{X.structure}</span>
        <div className="grid gap-2 sm:grid-cols-2">
          <Radio checked={structure === 'single'} onChange={() => setStructure('single')} title={X.single} />
          <Radio checked={structure === 'scenes'} onChange={() => setStructure('scenes')} title={X.scenes} />
        </div>
      </section>

      {(preview?.pairs ?? 0) > 0 && (
        <section className="flex flex-col gap-2" data-testid="raw-pairs">
          <span className="lbl">{X.rawFiles}</span>
          <div className="grid gap-2 sm:grid-cols-2">
            <Radio checked={!rawOnly} onChange={() => setRawOnly(false)} title={X.rawBoth} body={X.rawBothBody(preview?.pairs ?? 0)} />
            <Radio checked={rawOnly} onChange={() => setRawOnly(true)} title={X.rawOnly} body={X.rawOnlyBody} />
          </div>
        </section>
      )}

      <section className="flex flex-col gap-2">
        <span className="lbl">{X.extras}</span>
        <div className="flex flex-wrap gap-5 text-xs text-t1">
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={textList} onChange={(e) => setTextList(e.target.checked)} /> {X.textList}
          </label>
          <label className="flex items-center gap-2">
            <input type="checkbox" checked={csv} onChange={(e) => setCsv(e.target.checked)} /> {X.csv}
          </label>
        </div>
      </section>

      {preview && (
        <section className="flex flex-col gap-2 rounded-lg border border-bd bg-sf p-4 text-xs" aria-live="polite">
          <span className="font-bold text-t1" data-testid="export-plan">
            {nothing ? X.nothing : X.plan(preview.files, formatMb(preview.bytes), formatMb(0))}
          </span>
          {preview.destination_exists && <span className="text-t3">{X.folderExists}</span>}
          <ul className="mt-1 list-inside list-disc text-t3">
            {X.rules.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        </section>
      )}

      {error && <Note tone="red">{error}</Note>}
      {result && <Done result={result} />}

      <div className="flex items-center gap-3">
        <button
          type="button"
          onClick={run}
          disabled={running || nothing || !preview}
          className="flex items-center gap-2 rounded bg-pbg px-5 py-2.5 text-xs font-bold text-pt hover:opacity-90 disabled:opacity-40"
        >
          {running && <Loader2 size={12} className="animate-spin" />} {running ? X.running : X.run}
        </button>
        {result && (
          <button
            type="button"
            onClick={() => navigate(`/sessions/${id}/summary`, { state: { result } })}
            className="rounded border border-bd px-5 py-2.5 text-xs text-t1 hover:bg-hov"
          >
            {X.summary}
          </button>
        )}
      </div>

      <XmpSection id={id} refresh={result} />
    </div>
  )
}

function xmpError(e: unknown): string {
  return (e instanceof ApiError && e.kind && X.xmp.errors[e.kind]) || X.xmp.errors.generic
}

// XMP accanto alle foto (Fase 10): mai in automatico. Prima l'anteprima del conteggio
// (originali / copie), poi la scrittura solo con il pulsante.
function XmpSection({ id, refresh }: { id: number; refresh: unknown }) {
  const M = X.xmp
  const [plan, setPlan] = useState<XmpPreview | null>(null)
  const [running, setRunning] = useState(false)
  const [done, setDone] = useState<XmpResult | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    if (!Number.isInteger(id)) return
    let cancelled = false
    api
      .xmpPreview(id)
      .then((p) => {
        if (cancelled) return
        setPlan(p)
        setError(null)
      })
      .catch((e) => !cancelled && setError(xmpError(e)))
    return () => {
      cancelled = true
    }
  }, [id, refresh, done])

  const details = plan ? xmpPlanDetails(plan) : null
  const outcome = done ? xmpResultLines(done) : null

  const write = async () => {
    setRunning(true)
    setError(null)
    setDone(null)
    try {
      setDone(await api.xmpWrite(id))
    } catch (e) {
      setError(xmpError(e))
    } finally {
      setRunning(false)
    }
  }

  return (
    <section className="flex flex-col gap-3 rounded-lg border border-bd bg-sf p-4 text-xs" data-testid="xmp-section">
      <span className="lbl flex items-center gap-1.5">
        <FileCode2 size={12} /> {M.title}
      </span>
      <p className="text-t3">{M.body}</p>
      <ul className="list-inside list-disc text-t3">
        {M.mapping.map((m) => (
          <li key={m}>{m}</li>
        ))}
      </ul>
      {plan && (
        <div className="flex flex-col gap-1" aria-live="polite">
          <span className="font-bold text-t1" data-testid="xmp-plan" id="xmp-plan-line">
            {xmpPlanLine(plan)}
          </span>
          <span className="text-t3">{M.naming(plan.naming)}</span>
          {details?.unchanged && <span className="text-t3">{details.unchanged}</span>}
          {details?.foreign && <Note tone="amber">{details.foreign}</Note>}
          {details?.other && <Note tone="amber">{details.other}</Note>}
        </div>
      )}
      {error && <Note tone="red">{error}</Note>}
      {done && outcome && (
        <div className="flex flex-col gap-2" data-testid="xmp-result" aria-live="polite">
          <div className={`flex items-center gap-2 font-bold ${done.errors > 0 ? 'text-amber' : 'text-green'}`}>
            <CheckCircle2 size={14} /> {outcome.summary}
          </div>
          {outcome.foreign && <Note tone="amber">{outcome.foreign}</Note>}
          {outcome.other && <Note tone="amber">{outcome.other}</Note>}
          {outcome.errors && <Note tone="red">{outcome.errors}</Note>}
        </div>
      )}
      <div>
        <button
          type="button"
          onClick={() => void write()}
          disabled={running || !canWriteXmp(plan)}
          aria-describedby="xmp-plan-line"
          className="flex items-center gap-2 rounded border border-bd px-5 py-2.5 text-xs font-bold text-t1 hover:bg-hov disabled:cursor-not-allowed disabled:opacity-40"
        >
          {running && <Loader2 size={12} className="animate-spin" />} {running ? M.running : M.run}
        </button>
      </div>
    </section>
  )
}

export function Note({ tone, children }: { tone: 'amber' | 'red'; children: React.ReactNode }) {
  const cls = tone === 'red' ? 'border-redbd bg-redbg text-red' : 'border-amberbd bg-amberbg text-amber'
  return (
    <div className={`flex items-start gap-2.5 rounded border p-3 text-xs ${cls}`} role={tone === 'red' ? 'alert' : 'status'}>
      <AlertTriangle size={14} className="mt-0.5 shrink-0" /> <span>{children}</span>
    </div>
  )
}

// Esito dell'esportazione: file scritti e, se serve, avvisi (ripiego sulla copia, errori, file saltati).
export function Done({ result }: { result: ExportResult }) {
  return (
    <div className="flex flex-col gap-2" data-testid="export-result">
      <div className="flex items-center gap-2 text-xs font-bold text-green">
        <CheckCircle2 size={14} /> {X.done(result.written)}
      </div>
      {result.fallback_copy && <Note tone="amber">{X.fallback(result.fallback_copy_files)}</Note>}
      {result.failed.length > 0 && <Note tone="red">{X.failedFiles(result.failed.length)}</Note>}
      {result.rejected.length > 0 && <Note tone="amber">{X.rejectedFiles(result.rejected.length)}</Note>}
    </div>
  )
}
