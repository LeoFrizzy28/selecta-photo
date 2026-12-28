import { AlertTriangle, AppWindow, Brain, CheckCircle2, Cloud, Cpu, KeyRound, Loader2, SlidersHorizontal, XCircle } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api, ApiError } from '../api.ts'
import type {
  Catalog,
  CloudProvider,
  ConfigStatus,
  CustomProviderType,
  LauncherStatus,
  LearningStatus,
  ProviderId,
} from '../api.ts'
import { isLoopbackUrl, useConfig } from '../components/ConfigContext.tsx'
import { launcherErrorText } from '../launcher.ts'
import { TEXTS } from '../texts.ts'

const T = TEXTS.settings

// Prefissi indicativi (come il backend): servono solo a mostrare «Detected: …» e il menu di
// riserva. Decide comunque il server.
function detectProvider(key: string): CloudProvider | null {
  const k = key.trim()
  if (k.startsWith('sk-ant-')) return 'anthropic'
  if (k.startsWith('AIza')) return 'gemini'
  if (k.startsWith('sk-')) return 'openai'
  return null
}

function errorText(e: unknown): string {
  const kind = e instanceof ApiError ? e.kind : null
  return (kind && TEXTS.errors[kind]) || TEXTS.errors.unknown
}

function providerLabel(catalog: Catalog | null, id: string | null): string {
  return catalog?.providers.find((p) => p.id === id)?.label ?? id ?? ''
}

type Note = { tone: 'ok' | 'error' | 'warn'; title: string; body?: string }

function NoteBox({ note }: { note: Note }) {
  const tone =
    note.tone === 'ok'
      ? 'text-green'
      : note.tone === 'warn'
        ? 'border-amberbd bg-amberbg text-amber'
        : 'border-redbd bg-redbg text-red'
  const Icon = note.tone === 'ok' ? CheckCircle2 : note.tone === 'warn' ? AlertTriangle : XCircle
  return (
    <div
      role={note.tone === 'error' ? 'alert' : 'status'}
      className={`flex gap-2.5 rounded text-xs ${note.tone === 'ok' ? 'py-1' : 'border p-3'} ${tone}`}
    >
      <Icon size={16} className="mt-px shrink-0" />
      <div className="flex flex-col gap-0.5">
        <span className="font-bold">{note.title}</span>
        {note.body && <span className="opacity-90">{note.body}</span>}
      </div>
    </div>
  )
}

// Scheda di un provider: cliccandola diventa il provider attivo (se è configurato).
function ProviderCard({
  active,
  onActivate,
  canActivate,
  icon,
  title,
  body,
  children,
}: {
  active: boolean
  onActivate: () => void
  canActivate: boolean
  icon: ReactNode
  title: string
  body?: string
  children: ReactNode
}) {
  return (
    <section
      className={`card relative flex flex-1 flex-col gap-4 ${active ? 'border-t3' : ''} ${
        !active && canActivate ? 'cursor-pointer hover:border-bd2' : ''
      }`}
      onClick={(e) => {
        // Solo i clic sullo sfondo della scheda, non su campi e pulsanti.
        if (!active && canActivate && !(e.target as HTMLElement).closest('input,select,button,label')) onActivate()
      }}
      title={!active && canActivate ? T.makeActive : undefined}
      aria-current={active ? 'true' : undefined}
    >
      {active && (
        <span className="absolute top-0 right-0 rounded-bl bg-pbg px-2.5 py-1 text-[9px] font-bold tracking-wider text-pt uppercase">
          {T.active}
        </span>
      )}
      <div>
        <div className="flex items-center gap-2 text-sm font-bold text-tw">
          {icon} {title}
        </div>
        {body && <p className="mt-1 text-xs text-t3">{body}</p>}
      </div>
      {children}
    </section>
  )
}

function CloudCard({ status, catalog, onStatus }: { status: ConfigStatus; catalog: Catalog | null; onStatus: () => Promise<void> }) {
  const { setStatus } = useConfig()
  const [replacing, setReplacing] = useState(false)
  const [key, setKey] = useState('')
  const [fallback, setFallback] = useState<CloudProvider | ''>('')
  const [needChoice, setNeedChoice] = useState(false)
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<Note | null>(null)
  // Fase 12: ID del workspace Anthropic (facoltativo), solo per le chiavi non legate a un workspace.
  const [workspace, setWorkspace] = useState(status.anthropic_workspace_id ?? '')
  // Modello scelto nel menu: quello salvato, altrimenti il predefinito del primo provider.
  const saved = status.key_provider && status.model ? `${status.key_provider}:${status.model}` : ''
  // Scelta locale nel menu (null = quella salvata): conta finché non si salva qualcosa.
  const [picked, setPicked] = useState<string | null>(null)
  const choice = picked ?? saved

  const choiceProvider = (choice.split(':')[0] || null) as CloudProvider | null
  const choiceModel = choice.split(':').slice(1).join(':') || null
  const editing = !status.key_saved || replacing
  const detected = detectProvider(key)
  const target = detected ?? (fallback || null)

  const resetField = () => {
    setKey('')
    setFallback('')
    setNeedChoice(false)
  }

  const saveAndTest = async () => {
    if (!key.trim()) return
    if (!target) {
      setNeedChoice(true)
      setNote({ tone: 'error', title: TEXTS.errors.unknown_provider })
      return
    }
    setBusy(true)
    setNote(null)
    try {
      await api.testKey({
        key,
        provider: detected ? undefined : target,
        model: choiceProvider === target && choiceModel ? choiceModel : undefined,
        workspace_id: target === 'anthropic' ? workspace.trim() : undefined,
      })
      resetField()
      setReplacing(false)
      setPicked(null)
      setNote({ tone: 'ok', title: T.keyValid })
      await onStatus()
    } catch (e) {
      if (e instanceof ApiError && e.kind === 'unknown_provider') setNeedChoice(true)
      setNote({ tone: 'error', title: errorText(e) })
    } finally {
      setBusy(false)
    }
  }

  const testSaved = async () => {
    setBusy(true)
    setNote(null)
    try {
      await api.testKey({})
      setNote({ tone: 'ok', title: T.keyValid })
    } catch (e) {
      setNote({ tone: 'error', title: errorText(e) })
    } finally {
      setBusy(false)
    }
  }

  const remove = async () => {
    setBusy(true)
    setNote(null)
    try {
      setStatus(await api.removeKey())
      resetField()
      setReplacing(false)
      setNote({ tone: 'ok', title: T.keyRemoved })
    } catch (e) {
      setNote({ tone: 'error', title: errorText(e) })
    } finally {
      setBusy(false)
    }
  }

  const saveWorkspace = async () => {
    setBusy(true)
    setNote(null)
    try {
      setStatus(await api.updateSettings({ anthropic_workspace_id: workspace.trim() }))
      setNote({ tone: 'ok', title: T.workspaceSaved })
    } catch (e) {
      setNote({ tone: 'error', title: errorText(e) })
    } finally {
      setBusy(false)
    }
  }

  const showWorkspace = editing ? target === 'anthropic' : status.key_provider === 'anthropic'

  const changeModel = async (value: string) => {
    setPicked(value)
    setNote(null)
    const [prov, ...rest] = value.split(':')
    if (status.key_saved && prov === status.key_provider) {
      try {
        setStatus(await api.updateSettings({ model: rest.join(':') }))
        setPicked(null)
      } catch (e) {
        setNote({ tone: 'error', title: errorText(e) })
      }
    }
  }

  return (
    <>
      <label>
        <span className="flabel">{T.modelLabel}</span>
        <select className="input" value={choice} onChange={(e) => void changeModel(e.target.value)} disabled={busy}>
          {!choice && <option value="">—</option>}
          {catalog?.providers.map((p) => (
            <optgroup key={p.id} label={p.label}>
              {p.models.map((m) => (
                <option key={m.id} value={`${p.id}:${m.id}`}>
                  {T.modelOption(p.label, m.label, m.input_price, m.output_price)}
                </option>
              ))}
            </optgroup>
          ))}
        </select>
      </label>
      {status.key_saved && !replacing && choiceProvider && choiceProvider !== status.key_provider && (
        <p className="-mt-2 text-[10px] text-amber">{T.otherProviderModel(providerLabel(catalog, choiceProvider))}</p>
      )}

      <div>
        <span className="flabel flex items-center gap-1.5">
          <KeyRound size={12} /> {T.keyLabel}
        </span>
        {editing ? (
          <form
            className="flex flex-col gap-2"
            onSubmit={(e) => {
              e.preventDefault()
              void saveAndTest()
            }}
          >
            <div className="flex gap-2">
              {/* Campo mai precompilato, senza pulsante mostra/nascondi. */}
              <input
                type="password"
                className="input"
                value={key}
                placeholder={T.keyPlaceholder}
                aria-label={T.keyLabel}
                autoComplete="off"
                spellCheck={false}
                disabled={busy}
                onChange={(e) => {
                  setKey(e.target.value)
                  setNote(null)
                }}
              />
              <button type="submit" className="btn btn-p" disabled={busy || !key.trim()}>
                {busy ? <Loader2 size={14} className="animate-spin" /> : null}
                {busy ? T.testing : T.saveAndTest}
              </button>
              {replacing && (
                <button
                  type="button"
                  className="btn btn-s"
                  disabled={busy}
                  onClick={() => {
                    resetField()
                    setReplacing(false)
                    setNote(null)
                  }}
                >
                  {TEXTS.common.cancel}
                </button>
              )}
            </div>
            {(needChoice || (key.trim().length > 6 && !detected)) && (
              <label className="flex items-center gap-2 text-[10px] text-t3">
                {T.chooseProvider}
                <select
                  className="input h-7 w-auto"
                  value={fallback}
                  onChange={(e) => setFallback(e.target.value as CloudProvider | '')}
                >
                  <option value="">{T.providerPlaceholder}</option>
                  {catalog?.providers.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.label}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <p className="text-[10px] text-t3">
              {detected ? T.detected(providerLabel(catalog, detected)) : replacing ? T.replaceHint : T.detectHint}
            </p>
          </form>
        ) : (
          <div className="flex flex-col gap-2">
            <div className="flex h-9 items-center gap-3 rounded border border-bd bg-inbg px-2.5 text-xs">
              <CheckCircle2 size={14} className="text-green" />
              <span className="font-bold text-t1">{T.keySaved}</span>
              <span className="tracking-widest text-t4" aria-hidden="true">
                {T.keyDots}
              </span>
              <span className="ml-auto rounded bg-chip px-2 py-0.5 text-[10px] text-t2">
                {providerLabel(catalog, status.key_provider)}
              </span>
            </div>
            <div className="flex flex-wrap gap-2">
              <button
                type="button"
                className="btn btn-s"
                disabled={busy}
                onClick={() => {
                  resetField()
                  setReplacing(true)
                  setNote(null)
                }}
              >
                {T.replaceKey}
              </button>
              <button type="button" className="btn btn-s" disabled={busy} onClick={() => void testSaved()}>
                {busy ? T.testing : T.testKey}
              </button>
              <button type="button" className="btn btn-s text-red" disabled={busy} onClick={() => void remove()}>
                {T.removeKey}
              </button>
            </div>
          </div>
        )}
      </div>
      {showWorkspace && (
        <label>
          <span className="flabel">{T.workspaceLabel}</span>
          <div className="flex gap-2">
            <input
              className="input"
              value={workspace}
              placeholder={T.workspacePlaceholder}
              aria-label={T.workspaceLabel}
              autoComplete="off"
              spellCheck={false}
              maxLength={128}
              disabled={busy}
              onChange={(e) => {
                setWorkspace(e.target.value)
                setNote(null)
              }}
            />
            {!editing && (
              <button
                type="button"
                className="btn btn-s"
                disabled={busy || workspace.trim() === (status.anthropic_workspace_id ?? '')}
                onClick={() => void saveWorkspace()}
              >
                {T.workspaceSave}
              </button>
            )}
          </div>
          <p className="mt-1 text-[10px] text-t3">{T.workspaceHint}</p>
        </label>
      )}
      {note && <NoteBox note={note} />}
    </>
  )
}

function validEndpointShape(value: string): boolean {
  try {
    const parsed = new URL(value.trim())
    return (
      (parsed.protocol === 'http:' || parsed.protocol === 'https:') &&
      Boolean(parsed.hostname) &&
      parsed.pathname === '/' &&
      !parsed.username &&
      !parsed.password &&
      !parsed.search &&
      !parsed.hash
    )
  } catch {
    return false
  }
}

function optionalPrice(value: string): number | null {
  const text = value.trim()
  if (!text) return 0
  const number = Number(text)
  return Number.isFinite(number) && number >= 0 ? number : null
}

function priceText(value: number): string {
  return value === 0 ? '' : String(value)
}

function CustomCard({ status, onStatus }: { status: ConfigStatus; onStatus: () => Promise<void> }) {
  const saved = status.custom
  const [endpoint, setEndpoint] = useState(saved.endpoint)
  const [apiKey, setApiKey] = useState('')
  const [keyEdited, setKeyEdited] = useState(false)
  const [type, setType] = useState<CustomProviderType>(saved.type)
  const [model, setModel] = useState(saved.model ?? '')
  const [models, setModels] = useState<string[]>([])
  const [inputPrice, setInputPrice] = useState(priceText(saved.input_price))
  const [outputPrice, setOutputPrice] = useState(priceText(saved.output_price))
  const [busy, setBusy] = useState(false)
  const [note, setNote] = useState<Note | null>(null)
  const [confirmedFor, setConfirmedFor] = useState<string | null>(null)
  const requestSerial = useRef(0)
  const autoDone = useRef('')
  const autoKey = `${saved.configured}|${saved.endpoint}|${saved.type}|${saved.model ?? ''}`
  const remote = !isLoopbackUrl(endpoint)
  const endpointValid = validEndpointShape(endpoint)
  const confirmationKey = `${endpoint.trim()}|${type}`
  const confirmed = !remote || confirmedFor === confirmationKey
  // Omesso finché il campo non è stato toccato: il backend riusa la chiave salvata. Se l'utente
  // tocca il campo e lo lascia vuoto, invia una stringa vuota per rimuoverla esplicitamente.
  const keyForRequest = !keyEdited && saved.api_key_saved ? undefined : apiKey

  // Alla pagina carica una configurazione custom locale già salvata viene richiesti i modelli in
  // modo asincrono. Per un endpoint remoto serve prima la conferma esplicita dell'utente.
  useEffect(() => {
    if (!saved.configured || autoDone.current === autoKey) return
    const savedRemote = !isLoopbackUrl(saved.endpoint)
    // Non valide una modifica non salvata e non contatto un endpoint remoto prima della conferma.
    if (endpoint.trim() !== saved.endpoint || type !== saved.type) return
    if (savedRemote && confirmedFor !== confirmationKey) return
    autoDone.current = autoKey
    const serial = ++requestSerial.current
    let cancelled = false
    queueMicrotask(() => {
      if (!cancelled && serial === requestSerial.current) setBusy(true)
    })
    api
      .testCustom({ endpoint: saved.endpoint, type: saved.type, allow_remote: savedRemote })
      .then((r) => {
        if (cancelled || serial !== requestSerial.current) return
        setEndpoint(r.endpoint)
        setModels(r.models)
        setModel(saved.model && r.models.includes(saved.model) ? saved.model : (r.models[0] ?? ''))
      })
      .catch((e) => {
        if (!cancelled && serial === requestSerial.current)
          setNote({ tone: 'error', title: errorText(e) })
      })
      .finally(() => {
        if (!cancelled && serial === requestSerial.current) setBusy(false)
      })
    return () => {
      cancelled = true
    }
  }, [
    autoKey,
    saved.configured,
    saved.endpoint,
    saved.type,
    saved.model,
    endpoint,
    type,
    confirmedFor,
    confirmationKey,
  ])

  const invalidate = () => {
    requestSerial.current += 1
    setModels([])
    setModel('')
    setNote(null)
  }

  const testConnection = async () => {
    if (!endpointValid) {
      setNote({ tone: 'error', title: T.customEndpointInvalid })
      return
    }
    if (!endpoint.trim() || (remote && !confirmed)) return
    setBusy(true)
    setNote(null)
    const serial = ++requestSerial.current
    autoDone.current = autoKey
    try {
      const tested = await api.testCustom({
        endpoint: endpoint.trim(),
        type,
        api_key: keyForRequest,
        allow_remote: confirmed,
      })
      if (serial !== requestSerial.current) return
      setEndpoint(tested.endpoint)
      setModels(tested.models)
      const selected = model && tested.models.includes(model) ? model : (tested.models[0] ?? '')
      setModel(selected)
      if (!selected) {
        setNote({ tone: 'error', title: T.noModels })
        return
      }
      setNote({ tone: 'ok', title: T.customTested, body: T.customModels(tested.models.length) })
    } catch (e) {
      if (serial === requestSerial.current) setNote({ tone: 'error', title: errorText(e) })
    } finally {
      if (serial === requestSerial.current) setBusy(false)
    }
  }

  const saveSettings = async () => {
    if (!endpointValid) {
      setNote({ tone: 'error', title: T.customEndpointInvalid })
      return
    }
    if (!endpoint.trim() || (remote && !confirmed)) return
    if (!model || !models.includes(model)) {
      setNote({ tone: 'error', title: T.noModels })
      return
    }
    const input = optionalPrice(inputPrice)
    const output = optionalPrice(outputPrice)
    if (input === null || output === null) {
      setNote({ tone: 'error', title: T.invalidPrice })
      return
    }
    setBusy(true)
    setNote(null)
    const serial = ++requestSerial.current
    try {
      const result = await api.saveCustom({
        endpoint: endpoint.trim(),
        type,
        api_key: keyForRequest,
        allow_remote: confirmed,
        model,
        input_price: input,
        output_price: output,
      })
      if (serial !== requestSerial.current) return
      setEndpoint(result.endpoint)
      setModels(result.models)
      setModel(result.custom.model ?? model)
      setApiKey('')
      setKeyEdited(false)
      // Evita una seconda validazione automatica quando refresh aggiorna lo stato salvato.
      autoDone.current = `true|${result.endpoint}|${type}|${result.custom.model ?? model}`
      setNote({ tone: 'ok', title: T.customSaved, body: T.customModels(result.models.length) })
      await onStatus()
    } catch (e) {
      if (serial === requestSerial.current) setNote({ tone: 'error', title: errorText(e) })
    } finally {
      if (serial === requestSerial.current) setBusy(false)
    }
  }

  return (
    <form
      className="flex flex-col gap-4"
      onSubmit={(e) => {
        e.preventDefault()
        void saveSettings()
      }}
    >
      <label>
        <span className="flabel">{T.customEndpoint}</span>
        <input
          className="input"
          value={endpoint}
          spellCheck={false}
          autoComplete="off"
          disabled={busy}
          onChange={(e) => {
            setEndpoint(e.target.value)
            setConfirmedFor(null)
            invalidate()
          }}
        />
      </label>
      {remote && (
        <div className="flex flex-col gap-2">
          <NoteBox note={{ tone: 'warn', title: T.remoteWarning }} />
          <label className="flex cursor-pointer items-start gap-2 text-xs text-t1">
            <input
              type="checkbox"
              className="mt-0.5 accent-blue"
              disabled={busy}
              checked={confirmedFor === confirmationKey}
              onChange={(e) => setConfirmedFor(e.target.checked ? confirmationKey : null)}
            />
            {T.remoteConfirm}
          </label>
        </div>
      )}
      <p className="text-xs text-t3">{T.customBody}</p>
      {endpoint.trim() && !endpointValid && (
        <p className="text-xs text-red">{T.customEndpointInvalid}</p>
      )}
      {saved.url_invalid && <NoteBox note={{ tone: 'error', title: T.customUrlInvalid }} />}
      <label>
        <span className="flabel flex items-center gap-1.5">
          <KeyRound size={12} /> {T.customKeyLabel}
        </span>
        <input
          type="password"
          className="input"
          value={apiKey}
          placeholder={saved.api_key_saved ? T.customKeySavedPlaceholder : T.customKeyPlaceholder}
          aria-label={T.customKeyLabel}
          autoComplete="off"
          spellCheck={false}
          disabled={busy}
          onChange={(e) => {
            setApiKey(e.target.value)
            setKeyEdited(true)
            invalidate()
          }}
        />
        <span className="mt-1 text-[10px] text-t3">{T.customKeyHint}</span>
      </label>
      <div className="flex items-end gap-2">
        <label className="flex-1">
          <span className="flabel">{T.customType}</span>
          <select
            className="input"
            value={type}
            disabled={busy}
            onChange={(e) => {
              setType(e.target.value as CustomProviderType)
              setConfirmedFor(null)
              invalidate()
            }}
          >
            <option value="openai">OpenAI compatible</option>
            <option value="anthropic">Anthropic compatible</option>
            <option value="ollama">Ollama compatible</option>
          </select>
        </label>
        <button
          type="button"
          className="btn btn-s shrink-0"
          disabled={busy || !endpointValid || (remote && !confirmed)}
          onClick={() => void testConnection()}
        >
          {busy ? <Loader2 size={14} className="animate-spin" /> : null}
          {busy ? T.testing : T.test}
        </button>
      </div>
      <label>
        <span className="flabel">{T.customModel}</span>
        <select
          className="input"
          value={models.includes(model) ? model : ''}
          disabled={busy || models.length === 0}
          onChange={(e) => setModel(e.target.value)}
        >
          {models.length === 0 && <option value="">—</option>}
          {models.map((name) => (
            <option key={name} value={name}>
              {name}
            </option>
          ))}
        </select>
      </label>
      <div className="grid gap-3 sm:grid-cols-2">
        <label>
          <span className="flabel">{T.customInputPrice}</span>
          <input
            type="number"
            min={0}
            step="any"
            className="input"
            value={inputPrice}
            placeholder={T.priceOptional}
            disabled={busy}
            onChange={(e) => {
              setInputPrice(e.target.value)
              setNote(null)
            }}
          />
        </label>
        <label>
          <span className="flabel">{T.customOutputPrice}</span>
          <input
            type="number"
            min={0}
            step="any"
            className="input"
            value={outputPrice}
            placeholder={T.priceOptional}
            disabled={busy}
            onChange={(e) => {
              setOutputPrice(e.target.value)
              setNote(null)
            }}
          />
        </label>
      </div>
      <div>
        <button
          type="submit"
          className="btn btn-s"
          disabled={busy || !endpointValid || (remote && !confirmed) || !model || !models.includes(model)}
        >
          {busy ? <Loader2 size={14} className="animate-spin" /> : null}
          {busy ? T.saving : T.save}
        </button>
      </div>
      {note && <NoteBox note={note} />}
    </form>
  )
}

function GeneralCard({ status }: { status: ConfigStatus }) {
  const { setStatus } = useConfig()
  const [batch, setBatch] = useState(String(status.batch_size))
  const [error, setError] = useState<string | null>(null)

  const save = async () => {
    const n = Number(batch)
    if (!Number.isInteger(n) || n < 1 || n > status.max_batch_size) {
      setBatch(String(status.batch_size))
      return
    }
    if (n === status.batch_size) return
    try {
      setStatus(await api.updateSettings({ batch_size: n }))
      setError(null)
    } catch {
      setError(T.saveError)
      setBatch(String(status.batch_size))
    }
  }

  return (
    <section className="card">
      <div className="cardh">
        <SlidersHorizontal size={14} /> {T.general}
      </div>
      <div className="grid gap-4 md:grid-cols-2">
        <label>
          <span className="flabel">{T.batchSize}</span>
          <div className="flex items-center gap-2">
            <input
              type="number"
              className="input w-24"
              min={1}
              max={status.max_batch_size}
              value={batch}
              onChange={(e) => setBatch(e.target.value)}
              onBlur={() => void save()}
              onKeyDown={(e) => e.key === 'Enter' && void save()}
            />
            <span className="text-xs text-t3">{T.batchUnit}</span>
          </div>
        </label>
        <div>
          <span className="flabel">{T.cacheFolder}</span>
          <div className="input flex items-center truncate select-all" title={status.cache_dir}>
            {status.cache_dir}
          </div>
        </div>
      </div>
      {error && <p className="mt-3 text-xs text-red">{error}</p>}
      <LauncherRow />
    </section>
  )
}

// «Applications menu» (solo Linux, fuori da Docker): aggiunge o toglie la voce del menu.
function LauncherRow() {
  const [launcher, setLauncher] = useState<LauncherStatus | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    api
      .appStatus()
      .then((s) => setLauncher(s.launcher ?? null))
      .catch(() => {})
  }, [])

  if (!launcher?.supported) return null
  const added = launcher.state === 'accepted'

  const change = async () => {
    setBusy(true)
    setError(null)
    try {
      setLauncher((await api.launcher(added ? 'remove' : 'install')).launcher)
    } catch (e) {
      setError(launcherErrorText(e instanceof ApiError ? e.kind : undefined, T.launcher.error))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="mt-4 border-t border-bd pt-4" data-testid="launcher-row">
      <span className="flabel">
        <AppWindow size={12} className="mr-1 inline" />
        {T.launcher.label}
      </span>
      <div className="flex items-center justify-between gap-4">
        <p className="text-xs text-t2">{added ? T.launcher.added : T.launcher.notAdded}</p>
        <button type="button" className="btn btn-s shrink-0" disabled={busy} onClick={() => void change()}>
          {added ? T.launcher.remove : T.launcher.add}
        </button>
      </div>
      {error && <p className="mt-2 text-xs text-red">{error}</p>}
    </div>
  )
}

// Apprendimento dei gusti (Fase 10): attivo per impostazione predefinita. Disattivare riporta il
// prompt allo stato base e cancella lo storico, quindi chiede prima conferma.
function LearningCard() {
  const L = T.learning
  const [state, setState] = useState<LearningStatus | null>(null)
  const [confirm, setConfirm] = useState<'off' | 'clear' | null>(null)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    api
      .learning()
      .then((s) => !cancelled && setState(s))
      .catch(() => !cancelled && setError(L.error))
    return () => {
      cancelled = true
    }
  }, [L.error])

  const apply = async (call: () => Promise<LearningStatus>) => {
    setBusy(true)
    setError(null)
    try {
      setState(await call())
      setConfirm(null)
    } catch {
      setError(L.error)
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className="card" data-testid="learning-card">
      <div className="cardh">
        <Brain size={14} /> {L.title}
        {state && (
          <span className={`ml-auto text-[10px] font-bold ${state.enabled ? 'text-green' : 'text-t3'}`}>
            {state.enabled ? L.on : L.off}
          </span>
        )}
      </div>
      {state && (
        <div className="flex flex-col gap-3 text-xs">
          <p className="text-t2">{L.body(state.max_examples, state.max_chars)}</p>
          <p className="font-bold text-t1">{L.privacy}</p>
          <p className="text-t2">{L.providers}</p>
          <p className="text-t3">{L.count(state.corrections)}</p>
          {confirm ? (
            <div role="alertdialog" className="flex flex-col gap-2 rounded border border-amberbd bg-amberbg p-3 text-amber">
              <span>{confirm === 'off' ? L.confirmOff : L.confirmClear}</span>
              <div className="flex gap-2">
                <button
                  type="button"
                  className="btn btn-p"
                  disabled={busy}
                  onClick={() => void apply(() => (confirm === 'off' ? api.setLearning(false, true) : api.clearLearning()))}
                >
                  {busy && <Loader2 size={12} className="animate-spin" />} {confirm === 'off' ? L.turnOff : L.clear}
                </button>
                <button type="button" className="btn btn-s" disabled={busy} onClick={() => setConfirm(null)}>
                  {TEXTS.common.cancel}
                </button>
              </div>
            </div>
          ) : (
            <div className="flex gap-2">
              {state.enabled ? (
                <button type="button" className="btn btn-s" onClick={() => setConfirm('off')}>
                  {L.turnOff}
                </button>
              ) : (
                <button type="button" className="btn btn-s" disabled={busy} onClick={() => void apply(() => api.setLearning(true))}>
                  {L.turnOn}
                </button>
              )}
              {state.corrections > 0 && (
                <button type="button" className="btn btn-s" onClick={() => setConfirm('clear')}>
                  {L.clear}
                </button>
              )}
            </div>
          )}
        </div>
      )}
      {error && <p className="mt-3 text-xs text-red">{error}</p>}
    </section>
  )
}

export default function Settings() {
  const { status, catalog, failed, refresh, setStatus, openWelcome } = useConfig()
  const [params] = useSearchParams()
  const [activeError, setActiveError] = useState<string | null>(null)

  useEffect(() => {
    if (params.get('tab') === 'custom' || params.get('tab') === 'ollama')
      document.getElementById('custom-card')?.scrollIntoView()
  }, [params, status])

  if (!status) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-t3">
        {failed ? TEXTS.settings.loadError : TEXTS.picker.loading}
      </div>
    )
  }

  const activate = async (p: ProviderId) => {
    setActiveError(null)
    try {
      setStatus(await api.updateSettings({ active_provider: p }))
    } catch (e) {
      setActiveError(errorText(e))
    }
  }
  const cloudActive = status.key_provider === status.active_provider && status.configured
  const legacyOllamaActive = status.active_provider === 'ollama' && status.ollama.configured
  const customActive =
    (status.active_provider === 'custom' && status.configured) || legacyOllamaActive
  const customAvailable = status.custom.configured || status.ollama.configured

  return (
    <div className="h-full overflow-y-auto px-6 py-8 lg:px-12">
      <div className="mx-auto flex w-full max-w-5xl flex-col gap-6">
        <div className="flex items-end justify-between gap-4 border-b border-bd pb-4">
          <div>
            <h1 className="text-2xl font-bold tracking-tight text-t1">{T.title}</h1>
            <p className="text-xs text-t3">{T.subtitle}</p>
          </div>
          <button type="button" className="btn btn-s" onClick={openWelcome}>
            {T.setupGuide}
          </button>
        </div>

        {activeError && <NoteBox note={{ tone: 'error', title: activeError }} />}

        <div className="flex flex-col gap-6 lg:flex-row">
          <ProviderCard
            active={cloudActive}
            canActivate={status.key_saved && status.key_provider !== null}
            onActivate={() => status.key_provider && void activate(status.key_provider)}
            icon={<Cloud size={16} />}
            title={T.cloudTitle}
            body={T.cloudBody}
          >
            <CloudCard status={status} catalog={catalog} onStatus={refresh} />
          </ProviderCard>
          <div id="custom-card" className="flex flex-1" data-testid="custom-card">
            <ProviderCard
              active={customActive}
              canActivate={customAvailable}
              onActivate={() => void activate(status.custom.configured ? 'custom' : 'ollama')}
              icon={<Cpu size={16} />}
              title={T.customTitle}
            >
              <CustomCard status={status} onStatus={refresh} />
            </ProviderCard>
          </div>
        </div>

        <GeneralCard status={status} />
        <LearningCard />
      </div>
    </div>
  )
}
