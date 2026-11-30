import { AlertTriangle, CheckCircle2, Folder, Settings } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { api, ApiError } from '../api.ts'
import type { FolderEstimate, Genre, Rigor, RigorLevel, RigorLevels } from '../api.ts'
import { useConfig } from '../components/ConfigContext.tsx'
import FolderPicker from '../components/FolderPicker.tsx'
import { useSessions } from '../components/SessionsContext.tsx'
import { useProfiles } from '../components/useProfiles.ts'
import { formatCost, formatDate } from '../format.ts'
import { TEXTS } from '../texts.ts'

const T = TEXTS.newSession
const RIGORS: Rigor[] = ['lenient', 'standard', 'strict']
const ESTIMATE_DELAY_MS = 500 // attesa dopo l'ultima modifica del percorso prima di contare

// Descrizione di un livello costruita dalle soglie vere di config.toml (non testo fisso).
function rigorHint(level: RigorLevel | undefined, r: Rigor): string {
  if (!level) return ''
  const P = T.rigorParts
  const parts = [T.rigors[r].lead, P.sharpness(level.min_sharpness)]
  parts.push(level.reject_motion ? P.rejectsMotion : P.toleratesMotion)
  if (level.reject_exposure) parts.push(P.rejectsExposure)
  if (level.clean_pick) parts.push(P.cleanPick)
  return parts.filter(Boolean).join(', ')
}

function estimateText(e: FolderEstimate | null, loading: boolean): string {
  if (loading) return T.estimating
  if (!e) return T.estCostValue
  if (e.local) return TEXTS.evaluation.localCost
  if (e.provider === null) return T.estNoProvider
  if (e.cost === null) return T.estUnknown
  return `≈ ${formatCost(e.cost)} (${T.estPhotos(e.photos, e.capped)})`
}

export default function NewSession() {
  const navigate = useNavigate()
  const { refresh } = useSessions()
  const [folder, setFolder] = useState('')
  const [name, setName] = useState('')
  const { profiles, failed: profilesFailed } = useProfiles()
  const { status } = useConfig()
  const [chosenGenre, setGenre] = useState<Genre | null>(null)
  const genre = chosenGenre ?? profiles?.[0]?.id ?? ''
  const [rigor, setRigor] = useState<Rigor>('standard')
  const [levels, setLevels] = useState<RigorLevels | null>(null)
  const [estimate, setEstimate] = useState<FolderEstimate | null>(null)
  const [estimating, setEstimating] = useState(false)
  const [recursive, setRecursive] = useState(true)
  const [picker, setPicker] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  useEffect(() => {
    api
      .rigor()
      .then(setLevels)
      .catch(() => setLevels(null))
  }, [])

  // Stima dal numero di foto della cartella: dopo una breve pausa, solo per l'ultima richiesta.
  const path = folder.trim()
  useEffect(() => {
    let alive = true
    const timer = window.setTimeout(() => {
      if (!path || !genre) {
        setEstimate(null)
        return
      }
      setEstimating(true)
      api
        .folderEstimate(path, recursive, genre, rigor)
        .then((e) => alive && setEstimate(e))
        .catch(() => alive && setEstimate(null))
        .finally(() => alive && setEstimating(false))
    }, ESTIMATE_DELAY_MS)
    return () => {
      alive = false
      window.clearTimeout(timer)
    }
  }, [path, recursive, genre, rigor, status?.active_provider, status?.model, status?.batch_size])

  const providerLine = (() => {
    if (!status || !status.configured) return null
    if (status.active_provider === 'ollama') return `Ollama · ${status.ollama.model ?? ''}`
    return `${status.active_provider} · ${status.model ?? ''}`
  })()

  const start = async () => {
    if (!folder.trim()) {
      setError(T.needFolder)
      return
    }
    if (!genre) {
      setError(T.profilesError)
      return
    }
    setBusy(true)
    setError(null)
    try {
      const s = await api.createSession({ name, folder: folder.trim(), genre, strictness: rigor, recursive })
      refresh()
      navigate(`/sessions/${s.id}`)
    } catch (e) {
      setError(e instanceof ApiError && e.status === 400 ? T.invalidFolder : TEXTS.sessions.loadError)
      setBusy(false)
    }
  }

  return (
    <div className="h-full overflow-y-auto px-6 py-8 lg:px-12">
      <div className="mx-auto flex w-full max-w-4xl flex-col gap-6">
        <div className="flex items-end justify-between border-b border-bd pb-4">
          <div>
            <h1 className="text-2xl font-bold tracking-tight text-t1">{T.title}</h1>
            <p className="text-xs text-t3">{T.subtitle}</p>
          </div>
          <span className="lbl hidden sm:block">{T.cache}</span>
        </div>

        <div className="card flex flex-col gap-3.5 px-6 py-5">
          <div className="cardh mb-0">
            <Folder size={14} /> {T.photoFolder}
          </div>
          <div className="flex gap-2.5">
            <input
              className={`input ${error ? 'border-red' : ''}`}
              value={folder}
              placeholder={T.folderPlaceholder}
              onChange={(e) => {
                setFolder(e.target.value)
                setError(null)
              }}
              aria-label={T.photoFolder}
              spellCheck={false}
            />
            <button type="button" className="btn btn-s" onClick={() => setPicker(true)}>
              <Folder size={14} /> {T.browse}
            </button>
          </div>
          {error && <div className="text-xs font-bold text-red">{error}</div>}
          <div className="text-[10px] font-medium uppercase tracking-widest text-t4">{T.privacy}</div>
        </div>

        <div className="flex flex-col gap-6 md:flex-row">
          <div className="card flex flex-1 flex-col">
            <div className="cardh">
              <Settings size={14} /> {T.parameters}
            </div>
            <div className="flex flex-col gap-4">
              <label>
                <span className="flabel">{T.sessionLabel}</span>
                <input
                  className="input"
                  value={name}
                  maxLength={120}
                  placeholder={T.sessionLabelPlaceholder}
                  onChange={(e) => setName(e.target.value)}
                />
              </label>
              <label>
                <span className="flabel">{T.genreProfile}</span>
                <select
                  className="input"
                  value={genre}
                  onChange={(e) => setGenre(e.target.value)}
                  disabled={!profiles}
                >
                  {(profiles ?? []).map((p) => (
                    <option key={p.id} value={p.id} title={p.description}>
                      {p.name}
                    </option>
                  ))}
                </select>
                {profilesFailed && <span className="text-[10px] text-red">{T.profilesError}</span>}
              </label>
              <fieldset>
                <legend className="flabel">{T.rigor}</legend>
                <div className="flex flex-col gap-2">
                  {RIGORS.map((r) => (
                    <label
                      key={r}
                      className={`flex cursor-pointer items-start gap-3 rounded border p-3 ${
                        rigor === r ? 'border-bluebd bg-bluebg' : 'border-bd hover:bg-hov'
                      }`}
                    >
                      <input
                        type="radio"
                        name="rigor"
                        className="mt-0.5 accent-blue"
                        checked={rigor === r}
                        onChange={() => setRigor(r)}
                      />
                      <span className="text-xs">
                        <span className="font-bold text-t1">{T.rigors[r].name}</span>
                        {levels && (
                          <span className="text-t3" data-testid={`rigor-${r}`}>
                            {' '}
                            ({rigorHint(
                              levels.levels.find((l) => l.id === r),
                              r,
                            )})
                          </span>
                        )}
                      </span>
                    </label>
                  ))}
                </div>
              </fieldset>
              <label className="flex cursor-pointer items-center gap-3 text-xs text-t1">
                <input
                  type="checkbox"
                  className="accent-blue"
                  checked={recursive}
                  onChange={(e) => setRecursive(e.target.checked)}
                />
                {T.includeSubfolders}
              </label>
            </div>
          </div>

          <div className="card flex flex-1 flex-col">
            <div className="cardh">
              <CheckCircle2 size={14} /> {T.inference}
            </div>
            <div className="rounded border border-bluebd bg-bluebg p-3 text-xs text-bluet">
              <div className="font-bold">{T.activeProvider}</div>
              {providerLine ? (
                <div className="mt-1">{providerLine}</div>
              ) : (
                <div className="mt-1">
                  {T.noProvider}{' '}
                  <Link to="/settings" className="font-bold underline">
                    {T.openSettings}
                  </Link>
                </div>
              )}
            </div>
            <dl className="mt-4 flex flex-col gap-2 text-xs">
              <div className="flex justify-between">
                <dt className="text-t3">{T.proxyResolution}</dt>
                <dd className="font-bold text-t1">{T.proxyValue}</dd>
              </div>
              {status && (
                <div className="flex justify-between">
                  <dt className="text-t3">{T.batchSize}</dt>
                  <dd className="font-bold text-t1">{status.batch_size}</dd>
                </div>
              )}
              <div className="flex justify-between gap-3">
                <dt className="shrink-0 text-t3">{T.estCost}</dt>
                <dd className="text-right font-bold text-t1" data-testid="est-cost">
                  {estimateText(estimate, estimating)}
                </dd>
              </div>
            </dl>
            {estimate && !estimate.local && estimate.provider !== null && (
              <p className="mt-2 text-[10px] text-t3">{T.estNote(formatDate(estimate.prices_as_of))}</p>
            )}
            {estimate?.pricing_warning && (
              <p className="mt-1 flex items-center gap-1 text-[10px] text-amber">
                <AlertTriangle size={11} /> {T.pricingWarning}
              </p>
            )}
            <div className="mt-auto pt-6">
              <button type="button" className="btn btn-p w-full" disabled={busy} onClick={start}>
                {busy ? T.starting : T.start}
              </button>
            </div>
          </div>
        </div>
      </div>

      {picker && (
        <FolderPicker
          initial={folder}
          onClose={() => setPicker(false)}
          onSelect={(p) => {
            setFolder(p)
            setError(null)
            setPicker(false)
          }}
        />
      )}
    </div>
  )
}
