import { Download } from 'lucide-react'
import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'
import { api } from '../api.ts'
import type { Stats } from '../api.ts'
import { useProfiles, profileName } from '../components/useProfiles.ts'
import { formatCost, formatDuration } from '../format.ts'
import { TEXTS } from '../texts.ts'
import { Note } from './ExportPage.tsx'

const T = TEXTS.stats
const REASONS = ['blur', 'duplicate', 'clipped', 'ai', 'user'] as const

// Statistics: metriche, motivi di scarto con barre, efficienza della pipeline e report JSON.
export default function StatsPage() {
  const id = Number(useParams().id)
  const [stats, setStats] = useState<Stats | null>(null)
  const { profiles } = useProfiles()
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    if (!Number.isInteger(id)) return
    let cancelled = false
    api
      .stats(id)
      .then((s) => !cancelled && setStats(s))
      .catch(() => !cancelled && setFailed(true))
    return () => {
      cancelled = true
    }
  }, [id])

  if (failed) return <div className="p-6"><Note tone="red">{T.loadError}</Note></div>
  if (!stats) return null

  // Il report è la risposta del server così com'è: nessuna chiave né percorso assoluto.
  const download = () => {
    const blob = new Blob([JSON.stringify(stats, null, 2)], { type: 'application/json' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `selecta-report-${stats.session_id}.json`
    a.click()
    URL.revokeObjectURL(url)
  }

  const max = Math.max(1, ...REASONS.map((r) => stats.discard_reasons[r]))
  const spend = stats.ai.local ? T.spendLocal : formatCost(stats.ai.cost)

  return (
    <div className="mx-auto flex h-full max-w-4xl flex-col gap-6 overflow-y-auto px-6 py-8">
      <div className="flex items-end justify-between gap-3">
        <div className="min-w-0">
          <h1 className="text-2xl font-bold tracking-tight text-t1">{T.title}</h1>
          <p className="truncate text-xs text-t3">{stats.folder_name}</p>
        </div>
        <button
          type="button"
          onClick={download}
          className="flex items-center gap-2 rounded border border-bd px-4 py-2 text-xs text-t1 hover:bg-hov"
        >
          <Download size={13} /> {T.exportJson}
        </button>
      </div>

      <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
        <Metric label={T.totalScanned} value={String(stats.total)} />
        <Metric label={T.selected} value={String(stats.selected)} accent />
        <Metric label={T.elapsed} value={formatDuration(stats.elapsed_seconds)} />
        <Metric label={T.spend} value={spend} />
      </div>

      <section className="flex flex-col gap-3 rounded-lg border border-bd bg-sf p-4">
        <span className="lbl">{T.reasons}</span>
        {stats.ai.requests === 0 && <span className="text-[10px] text-t3">{T.noAi}</span>}
        {REASONS.map((r) => {
          const n = stats.discard_reasons[r]
          return (
            <div key={r} className="flex items-center gap-3 text-xs" data-testid={`reason-${r}`}>
              <span className="w-44 shrink-0 text-t2">{T.reasonLabels[r]}</span>
              <div className="h-2 flex-1 overflow-hidden rounded bg-chip">
                <div className="h-full bg-blue" style={{ width: `${(n / max) * 100}%` }} />
              </div>
              <span className="w-10 text-right font-bold text-t1">{n}</span>
            </div>
          )
        })}
      </section>

      <section className="flex flex-col gap-2 rounded-lg border border-bd bg-sf p-4 text-xs">
        <span className="lbl">{T.efficiency}</span>
        <dl className="grid grid-cols-2 gap-x-6 gap-y-1.5 md:grid-cols-4">
          <Fact k={T.profile} v={profileName(profiles, stats.profile)} />
          <Fact k={T.rigor} v={TEXTS.newSession.rigors[stats.rigor].name} />
          <Fact k={T.requests} v={String(stats.ai.requests)} />
          <Fact k={T.tokens} v={(stats.ai.tokens_in + stats.ai.tokens_out).toLocaleString('en-US')} />
          {stats.ai.model && <Fact k={T.model} v={stats.ai.model} />}
        </dl>
      </section>
    </div>
  )
}

function Metric({ label, value, accent = false }: { label: string; value: string; accent?: boolean }) {
  return (
    <div className="rounded-lg border border-bd bg-sf p-4">
      <div className="lbl">{label}</div>
      <div className={`text-2xl font-bold ${accent ? 'text-bluet' : 'text-t1'}`}>{value}</div>
    </div>
  )
}

function Fact({ k, v }: { k: string; v: string }) {
  return (
    <div>
      <dt className="text-t3">{k}</dt>
      <dd className="font-bold text-t1">{v}</dd>
    </div>
  )
}
