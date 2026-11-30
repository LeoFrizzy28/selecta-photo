import { FolderOpen } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate, useParams } from 'react-router-dom'
import { api } from '../api.ts'
import type { ExportResult, Session, Stats } from '../api.ts'
import { selectionPath } from '../format.ts'
import { TEXTS } from '../texts.ts'
import { Done, Note } from './ExportPage.tsx'

const T = TEXTS.summary

// Summary: foto totali, scartate, selezionate, percorso della sottocartella e i pulsanti finali.
export default function SummaryPage() {
  const id = Number(useParams().id)
  const navigate = useNavigate()
  const result = (useLocation().state as { result?: ExportResult } | null)?.result
  const [session, setSession] = useState<Session | null>(null)
  const [stats, setStats] = useState<Stats | null>(null)
  const [failed, setFailed] = useState(false)
  const [manual, setManual] = useState<string | null>(null) // percorso da aprire a mano
  const [missing, setMissing] = useState(false)

  useEffect(() => {
    if (!Number.isInteger(id)) return
    let cancelled = false
    Promise.all([api.session(id), api.stats(id)])
      .then(([s, st]) => {
        if (cancelled) return
        setSession(s)
        setStats(st)
      })
      .catch(() => !cancelled && setFailed(true))
    return () => {
      cancelled = true
    }
  }, [id])

  const open = async () => {
    setManual(null)
    setMissing(false)
    try {
      const r = await api.exportOpen(id)
      if (!r.opened) setManual(r.path)
    } catch {
      setMissing(true) // la cartella non esiste ancora (nessuna esportazione)
    }
  }

  if (failed) return <Note tone="red">{T.loadError}</Note>
  if (!stats || !session) return null

  return (
    <div className="mx-auto flex h-full max-w-3xl flex-col gap-6 overflow-y-auto px-6 py-8">
      <h1 className="text-2xl font-bold tracking-tight text-t1">{T.title}</h1>
      <div className="grid grid-cols-3 gap-3">
        <Metric label={T.total} value={stats.total} />
        <Metric label={T.discarded} value={stats.discarded} />
        <Metric label={T.selected} value={stats.selected} accent />
      </div>
      <section className="flex flex-col gap-2">
        <span className="lbl">{T.folder}</span>
        <input
          readOnly
          value={selectionPath(session.folder)}
          aria-label={T.folder}
          className="w-full rounded border border-bd bg-inbg px-3 py-2 text-xs text-t2"
        />
      </section>
      {result && <Done result={result} />}
      {result && <span className="text-xs text-t3">{T.written(result.written, result.skipped_identical)}</span>}
      {manual && (
        <Note tone="amber">
          {T.notOpened} <span className="break-all font-bold">{manual}</span>
        </Note>
      )}
      {missing && <Note tone="amber">{T.notExported}</Note>}
      <div className="flex flex-wrap gap-3">
        <button
          type="button"
          onClick={open}
          className="flex items-center gap-2 rounded bg-pbg px-5 py-2.5 text-xs font-bold text-pt hover:opacity-90"
        >
          <FolderOpen size={13} /> {T.openFolder}
        </button>
        <Link to={`/sessions/${id}/stats`} className="rounded border border-bd px-5 py-2.5 text-xs text-t1 hover:bg-hov">
          {T.viewStats}
        </Link>
        <Link to={`/sessions/${id}/export`} className="rounded border border-bd px-5 py-2.5 text-xs text-t1 hover:bg-hov">
          {T.exportAgain}
        </Link>
        <button type="button" onClick={() => navigate('/')} className="rounded border border-bd px-5 py-2.5 text-xs text-t1 hover:bg-hov">
          {T.newSession}
        </button>
      </div>
    </div>
  )
}

function Metric({ label, value, accent = false }: { label: string; value: number; accent?: boolean }) {
  return (
    <div className="rounded-lg border border-bd bg-sf p-4">
      <div className="lbl">{label}</div>
      <div className={`text-3xl font-bold ${accent ? 'text-bluet' : 'text-t1'}`}>{value}</div>
    </div>
  )
}
