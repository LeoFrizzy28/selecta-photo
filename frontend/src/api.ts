// Client API tipizzato. Tutte le chiamate sono same-origin verso il server locale.

// Id di un profilo per genere (Fase 9): nome del file TOML, inclusi o dell'utente.
export type Genre = string
export type Rigor = 'lenient' | 'standard' | 'strict'
export type SessionStatus = 'new' | 'processing' | 'done' | 'failed' | 'interrupted'

export interface Session {
  id: number
  name: string
  folder: string
  genre: Genre
  strictness: string // valore salvato (le sessioni vecchie hanno 'normal')
  profile: ProfileRef // profilo normalizzato (sessioni vecchie: generic)
  rigor: Rigor // rigore normalizzato (sessioni vecchie: standard)
  status: SessionStatus
  total: number
  processed: number
  skipped: number
  analysis_status: AnalysisStatus
  analyzed: number
  created_at: string
  selected?: number // foto tenute (solo nell'elenco delle sessioni)
}

// queued: analisi richiesta ma il worker è ancora occupato da un altro job.
export type AnalysisStatus = 'pending' | 'queued' | 'running' | 'done' | 'failed' | 'interrupted'
export type DefectKind = 'blurry' | 'motion' | 'clipped' | 'crushed' | 'duplicate'

export interface Defect {
  kind: DefectKind
  value: number
  threshold: number | null
}

export interface Progress {
  status: SessionStatus
  total: number
  processed: number
  skipped: number
  analysis: { status: AnalysisStatus; analyzed: number; total: number }
  errors: { path: string; reason: string }[]
  notices: { path: string; reason: string }[] // Fase 11: RAW non accoppiati
  raw_supported: boolean
}

export interface Photo {
  id: number
  name: string
  taken_at: string | null
  camera: string | null
  lens: string | null
  shutter: string | null
  aperture: string | null
  iso: number | null
  // Fase 11: RAW con l'eventuale JPEG compagno (solo il nome)
  kind: 'jpeg' | 'raw'
  companion: string | null
  date_from_file: boolean
  preview_source: 'jpeg' | 'companion' | 'embedded' | 'developed'
  // null finché la foto non è stata analizzata
  metrics: { sharpness: number; exposure: number } | null
  defects: Defect[]
  // Valutazione AI corrente (Fase 7); null se la foto non è stata valutata.
  ai: AiResult | null
}

export interface AiResult {
  score: number | null // 1-10; null se la foto è in errore
  reason: string
  defects: string[]
  best: boolean // indicata dall'AI come migliore della scena
  cached: boolean
  error: string | null // es. "invalid_json", "rate_limited", "missing"
}

export type EvalStatus = 'idle' | 'running' | 'done' | 'cancelled' | 'failed' | 'interrupted'

export interface EvalEstimate {
  provider: ProviderId
  model: string
  local: boolean
  photos: number
  candidates: number
  excluded: number
  cached: number
  to_evaluate: number
  requests: number
  tokens_in: number
  tokens_out: number
  cost: number | null
  batch_size: number
  max_batch_tokens: number
  profile: ProfileRef
  profile_missing: boolean // il file del profilo della sessione non c'è più: profilo generico
  rigor: Rigor
  prices_as_of: string | null
  pricing_warning: boolean
}

export interface ProfileRef {
  id: string
  name: string
}
export interface ProfileInfo extends ProfileRef {
  description: string
}

// Soglie vere dei livelli di rigore (da config.toml, sezione [rigor]).
export interface RigorLevel {
  id: Rigor
  min_sharpness: number
  reject_motion: boolean
  reject_exposure: boolean
  clean_pick: boolean
}
export interface RigorLevels {
  default: Rigor
  levels: RigorLevel[]
  motion_ratio_threshold: number
  clipped_fraction: number
  crushed_fraction: number
}

// Stima in New Session: numero di JPEG della cartella e costo massimo dell'analisi AI.
export interface FolderEstimate {
  photos: number
  capped: boolean
  provider: ProviderId | null
  model: string | null
  local: boolean
  profile: ProfileRef
  rigor: Rigor
  requests: number
  tokens_in: number
  tokens_out: number
  cost: number | null
  prices_as_of: string | null
  pricing_warning: boolean
}

export interface EvalProgress {
  status: EvalStatus
  error: string | null
  provider: ProviderId | null
  model: string | null
  total: number
  done: number
  cached: number
  errors: number
  requests: number
  tokens_in: number
  tokens_out: number
  cost: number // requests, tokens_* e cost: solo l'ultima valutazione avviata
  session: { requests: number; tokens_in: number; tokens_out: number; cost: number } // tutta la sessione
  retry_in: number // secondi di attesa per un 429 (0 = nessuna attesa)
}

// Scena: foto simili raccolte in un gruppo, in ordine di orario (Fase 5).
export interface Group {
  id: number
  index: number // posizione tra le scene (da 1)
  start: string | null // primo orario EXIF del gruppo; null se nessuna foto ha EXIF
  end: string | null
  count: number
  recommended_photo: number | null // provvisoriamente la più nitida
  ai_pick: number | null // foto con il punteggio AI più alto (Fase 7)
  photo_ids: number[]
}

// Decisioni (Fase 8): `user` = correzioni dell'utente; `kept` = foto tenute (come le esporta il server).
export type DecisionChoice = 'keep' | 'reject' | 'clear' // clear = torna alla scelta dell'AI
export interface DecisionsState {
  user: { photo_id: number; choice: 'keep' | 'reject' }[]
  kept: number[]
  reviewed_groups: number
  total_groups: number
}

export type ExportMode = 'copy' | 'hardlink'
export type ExportStructure = 'single' | 'scenes'
export interface ExportOptions {
  mode: ExportMode
  structure: ExportStructure
  text_list: boolean
  csv: boolean
  raw_only: boolean // Fase 11: coppie RAW+JPEG, solo il RAW
}
export interface ExportPreview {
  files: number
  bytes: number
  bytes_written: number
  destination_exists: boolean
  hardlink_cross_device: number
  unsafe_names: number
  pairs: number // Fase 11: foto tenute che sono coppie RAW+JPEG
  raw_only: boolean
}
export interface ExportResult {
  ok: boolean
  mode: ExportMode
  structure: ExportStructure
  approved: number
  companions: number
  raw_only: boolean
  written: number
  linked: number
  copied: number
  skipped_identical: number
  renamed: number
  fallback_copy: boolean
  fallback_copy_files: number
  failed: { photo_id: number | null; reason: string }[]
  rejected: { photo_id: number; reason: string }[]
  lists: string[]
}

// File XMP accanto alle foto (Fase 10). Mai percorsi nelle risposte.
export interface XmpPreview {
  naming: 'adobe' | 'full'
  originals: number
  copies: number
  total: number
  created: number // dei `total`: file nuovi
  updated: number // dei `total`: nostri XMP riscritti
  unchanged: number
  skipped: number
  skipped_foreign: number // XMP di un altro programma
  skipped_other: number // collegamenti, nomi in conflitto, file mancanti
  errors: number
  destination_exists: boolean
}
export interface XmpResult extends XmpPreview {
  ok: boolean
  skipped_items: { photo_id: number | null; where: 'original' | 'copy'; reason: string }[]
}

// Apprendimento dei gusti (Fase 10).
export interface LearningStatus {
  enabled: boolean
  corrections: number
  max_examples: number
  max_chars: number
}

export interface Stats {
  version: string
  session_id: number
  folder_name: string
  genre: Genre
  strictness: string
  profile: string // id del profilo (il nome viene da /api/profiles)
  rigor: Rigor
  total: number
  selected: number
  discarded: number
  discard_reasons: { user: number; blur: number; clipped: number; duplicate: number; ai: number }
  reviewed_groups: number
  total_groups: number
  elapsed_seconds: number
  ai: {
    evaluated: number
    provider: ProviderId | null
    model: string | null
    requests: number
    tokens_in: number
    tokens_out: number
    cost: number
    local: boolean
  }
}

export interface FolderEntry {
  name: string
  path: string
}
export interface Browse {
  path: string
  parent: string | null
  entries: FolderEntry[]
}

export interface SessionCreate {
  name: string
  folder: string
  genre: Genre
  strictness: Rigor
  recursive: boolean
}

// Configurazione dei provider (Fase 6). La chiave non arriva mai dal server: solo se c'è.
export type CloudProvider = 'gemini' | 'openai' | 'anthropic'
export type CustomProviderType = 'openai' | 'anthropic' | 'ollama'
export type ProviderId = CloudProvider | 'ollama' | 'custom'

export interface CustomConfigStatus {
  endpoint: string
  type: CustomProviderType
  model: string | null
  input_price: number
  output_price: number
  configured: boolean
  api_key_saved: boolean
  local: boolean
  url_invalid: boolean
}

export interface ConfigStatus {
  configured: boolean // false: si mostra la finestra di benvenuto
  active_provider: ProviderId
  key_saved: boolean
  key_provider: CloudProvider | null
  anthropic_workspace_id: string | null // Fase 12: facoltativo, solo Anthropic
  model: string | null
  // url_invalid: l'indirizzo in config.toml non è valido (non viene mai restituito)
  ollama: { url: string; local: boolean; url_invalid: boolean; model: string | null; configured: boolean }
  custom: CustomConfigStatus
  batch_size: number
  max_batch_size: number
  cache_dir: string
}

export interface ModelInfo {
  id: string
  label: string
  input_price: number | null // null: modello senza prezzo in pricing.toml
  output_price: number | null
}
export interface Catalog {
  prices_as_of: string | null
  pricing_warning: boolean
  providers: { id: CloudProvider; label: string; default_model: string; models: ModelInfo[] }[]
}

export interface KeyTestResult {
  ok: true
  provider: CloudProvider
  model: string
}
export interface OllamaTestResult {
  ok: true
  url: string
  model: string
  local: boolean
  vision: boolean | null
}
export interface CustomTestResult {
  ok: true
  endpoint: string
  type: CustomProviderType
  models: string[]
  local: boolean
}
export interface CustomSaveResult extends ConfigStatus {
  ok: true
  endpoint: string
  type: CustomProviderType
  models: string[]
  local: boolean
}
export interface CustomRequest {
  endpoint: string
  type: CustomProviderType
  api_key?: string
  allow_remote: boolean
}

// Fase 12: stato del server per il pulsante Quit e la chiusura automatica.
export interface AppStatus {
  auto_quit: boolean
  heartbeat_seconds: number
  busy: string[] // 'import' | 'evaluation' | 'export'
  launcher?: LauncherStatus // solo in /api/app/status
}

// Voce nel menu delle applicazioni (solo Linux, fuori da Docker).
export type LauncherState = 'unasked' | 'accepted' | 'declined'
export type LauncherAction = 'install' | 'decline' | 'remove'
export interface LauncherStatus {
  supported: boolean
  state: LauncherState
}

export class ApiError extends Error {
  status: number
  kind: string | null // tipo d'errore dichiarato dal server (es. "invalid_key")
  constructor(status: number, kind: string | null = null) {
    super(`HTTP ${status}`)
    this.status = status
    this.kind = kind
  }
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, init)
  if (!res.ok) {
    let kind: string | null = null
    try {
      const body = (await res.json()) as { detail?: { error?: unknown } }
      if (typeof body.detail?.error === 'string') kind = body.detail.error
    } catch {
      // corpo non JSON: resta solo il codice
    }
    throw new ApiError(res.status, kind)
  }
  return (await res.json()) as T
}

const json = (method: string, body: unknown): RequestInit => ({
  method,
  headers: { 'Content-Type': 'application/json' },
  body: JSON.stringify(body),
})

export const api = {
  appStatus: () => request<AppStatus>('/api/app/status'),
  launcher: (action: LauncherAction) =>
    request<{ launcher: LauncherStatus }>('/api/app/launcher', json('POST', { action })),
  quit: (force: boolean) => request<{ status: string }>('/api/app/quit', json('POST', { force })),
  sessions: () => request<Session[]>('/api/sessions'),
  session: (id: number) => request<Session>(`/api/sessions/${id}`),
  createSession: (body: SessionCreate) =>
    request<Session>('/api/sessions', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  progress: (id: number) => request<Progress>(`/api/sessions/${id}/progress`),
  analyze: (id: number) =>
    request<{ analysis_status: AnalysisStatus }>(`/api/sessions/${id}/analyze`, { method: 'POST' }),
  evalEstimate: (id: number) => request<EvalEstimate>(`/api/sessions/${id}/evaluate/estimate`, { method: 'POST' }),
  evalStart: (id: number) => request<{ status: EvalStatus }>(`/api/sessions/${id}/evaluate`, { method: 'POST' }),
  evalProgress: (id: number) => request<EvalProgress>(`/api/sessions/${id}/evaluate/progress`),
  evalCancel: (id: number) => request<{ status: string }>(`/api/sessions/${id}/evaluate/cancel`, { method: 'POST' }),
  photos: (id: number) => request<Photo[]>(`/api/sessions/${id}/photos`),
  groups: (id: number) => request<Group[]>(`/api/sessions/${id}/groups`),
  mergeGroups: (id: number, groupIds: number[]) =>
    request<Group[]>(`/api/sessions/${id}/groups/merge`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ group_ids: groupIds }),
    }),
  splitGroup: (id: number, groupId: number, photoIds: number[]) =>
    request<Group[]>(`/api/sessions/${id}/groups/${groupId}/split`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ photo_ids: photoIds }),
    }),
  deleteSession: (id: number) => request<{ deleted: number }>(`/api/sessions/${id}`, { method: 'DELETE' }),
  decisions: (id: number) => request<DecisionsState>(`/api/sessions/${id}/decisions`),
  putDecisions: (sessionId: number, decisions: { photo_id: number; group_id: number | null; choice: DecisionChoice }[]) =>
    request<{ saved: number }>('/api/decisions', json('PUT', { session_id: sessionId, decisions })),
  exportPreview: (id: number, mode: ExportMode, rawOnly = false) =>
    request<ExportPreview>(`/api/sessions/${id}/export/preview?mode=${mode}&raw_only=${rawOnly}`),
  exportRun: (id: number, options: ExportOptions) =>
    request<ExportResult>(`/api/sessions/${id}/export`, json('POST', options)),
  exportOpen: (id: number) => request<{ opened: boolean; path: string }>(`/api/sessions/${id}/export/open`, { method: 'POST' }),
  xmpPreview: (id: number) => request<XmpPreview>(`/api/sessions/${id}/xmp/preview`),
  xmpWrite: (id: number) => request<XmpResult>(`/api/sessions/${id}/xmp`, { method: 'POST' }),
  learning: () => request<LearningStatus>('/api/learning'),
  // disattivare cancella lo storico: `confirm` arriva solo dopo la conferma dell'utente
  setLearning: (enabled: boolean, confirm = false) =>
    request<LearningStatus>('/api/learning', json('PUT', { enabled, confirm })),
  clearLearning: () => request<LearningStatus>('/api/learning/history', { method: 'DELETE' }),
  stats: (id: number) => request<Stats>(`/api/sessions/${id}/stats`),
  previewUrl: (sessionId: number, photoId: number) =>
    `/api/sessions/${sessionId}/photos/${photoId}/preview`,
  browse: (path: string) => request<Browse>(`/api/fs/browse?path=${encodeURIComponent(path)}`),
  profiles: () => request<ProfileInfo[]>('/api/profiles'),
  rigor: () => request<RigorLevels>('/api/rigor'),
  folderEstimate: (path: string, recursive: boolean, profile: string, rigor: Rigor) =>
    request<FolderEstimate>(
      `/api/estimate/folder?${new URLSearchParams({ path, recursive: String(recursive), profile, rigor })}`,
    ),
  configStatus: () => request<ConfigStatus>('/api/config/status'),
  catalog: () => request<Catalog>('/api/providers'),
  // key assente: prova la chiave già salvata («Test key»)
  testKey: (body: { key?: string; provider?: CloudProvider; model?: string; workspace_id?: string }) =>
    request<KeyTestResult>('/api/key/test', json('POST', body)),
  removeKey: () => request<ConfigStatus>('/api/key', { method: 'DELETE' }),
  // allow_remote: conferma esplicita per un indirizzo fuori dal PC
  testOllama: (url: string, model: string, allowRemote: boolean) =>
    request<OllamaTestResult>('/api/ollama/test', json('POST', { url, model, allow_remote: allowRemote })),
  testCustom: (body: CustomRequest) => request<CustomTestResult>('/api/custom/test', json('POST', body)),
  saveCustom: (
    body: CustomRequest & { model: string; input_price: number; output_price: number },
  ) => request<CustomSaveResult>('/api/custom/save', json('POST', body)),
  updateSettings: (body: {
    active_provider?: ProviderId
    model?: string
    batch_size?: number
    anthropic_workspace_id?: string
  }) =>
    request<ConfigStatus>('/api/settings', json('PUT', body)),
}
