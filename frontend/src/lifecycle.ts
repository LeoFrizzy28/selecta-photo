// Fase 12: la pagina tiene vivo il server con un battito e lo saluta quando si chiude.
// Il server si chiude da solo quando non resta nessuna pagina (backend/selecta/lifecycle.py).
// Nessuna dipendenza da React: si prova con node --test (lifecycle.test.ts).

import { api, ApiError } from './api.ts'
import { TEXTS } from './texts.ts'

export const HEARTBEAT_MS = 10_000
// Stesso formato accettato dal server (app_api.PAGE_ID).
export const PAGE_ID = /^[A-Za-z0-9-]{8,64}$/

export function newPageId(): string {
  try {
    return crypto.randomUUID()
  } catch {
    // contesto non sicuro (non succede su 127.0.0.1): basta un valore casuale
    return `p-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 12)}`
  }
}

// Elenco leggibile dei lavori in corso (risposta 409 di /api/app/quit o /api/app/status).
export function describeBusy(busy: string[]): string {
  const names = busy.map((b) => TEXTS.app.busyNames[b] ?? TEXTS.app.busyOther)
  return [...new Set(names)].join(', ')
}

export type ServerState = 'ok' | 'lost' | 'stopped'

const STOPPED_EVENT = 'selecta:stopped'

// Il pulsante Quit avvisa così il resto della pagina (che smette di battere).
export function markStopped(): void {
  window.dispatchEvent(new Event(STOPPED_EVENT))
}

const post = (url: string, page: string, keepalive = false) =>
  fetch(url, {
    method: 'POST',
    keepalive,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ page }),
  })

// Avvia il battito; restituisce la funzione che lo ferma (e saluta il server).
export function startHeartbeat(onState: (state: ServerState) => void): () => void {
  const page = newPageId()
  let failures = 0
  let stopped = false
  const beat = async () => {
    if (stopped) return
    try {
      await post('/api/app/heartbeat', page)
      failures = 0
      if (!stopped) onState('ok')
    } catch {
      // errore di rete: il server non c'è più (dopo due tentativi, per un ricaricamento lento)
      failures += 1
      if (failures >= 2 && !stopped) onState('lost')
    }
  }
  const bye = () => {
    post('/api/app/bye', page, true).catch(() => {})
  }
  const onPageShow = (e: PageTransitionEvent) => {
    if (e.persisted) void beat() // pagina tornata dalla cache «indietro/avanti»
  }
  const onVisible = () => {
    if (document.visibilityState === 'visible') void beat()
  }
  const onStopped = () => {
    stopped = true
    window.clearInterval(timer)
    onState('stopped')
  }
  void beat()
  const timer = window.setInterval(() => void beat(), HEARTBEAT_MS)
  window.addEventListener('pagehide', bye)
  window.addEventListener('pageshow', onPageShow)
  document.addEventListener('visibilitychange', onVisible)
  window.addEventListener(STOPPED_EVENT, onStopped)
  return () => {
    window.clearInterval(timer)
    window.removeEventListener('pagehide', bye)
    window.removeEventListener('pageshow', onPageShow)
    document.removeEventListener('visibilitychange', onVisible)
    window.removeEventListener(STOPPED_EVENT, onStopped)
    if (!stopped) bye()
    stopped = true
  }
}

// Clic su «Quit Selecta»: chiude subito se nulla è in corso, altrimenti chiede conferma.
export async function requestQuit(): Promise<{ busy: string[] } | 'stopped' | 'error'> {
  try {
    await api.quit(false)
    markStopped()
    return 'stopped'
  } catch (e) {
    if (e instanceof ApiError && e.status === 409) {
      try {
        return { busy: (await api.appStatus()).busy }
      } catch {
        return 'error'
      }
    }
    return 'error'
  }
}
