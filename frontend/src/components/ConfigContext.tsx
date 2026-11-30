import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { api } from '../api.ts'
import type { Catalog, ConfigStatus } from '../api.ts'

// Stato della configurazione dei provider e della finestra di benvenuto (Fase 6).
interface Ctx {
  status: ConfigStatus | null
  catalog: Catalog | null
  failed: boolean
  refresh: () => Promise<void>
  setStatus: (s: ConfigStatus) => void
  welcomeOpen: boolean
  openWelcome: () => void
  closeWelcome: () => void
}

const ConfigCtx = createContext<Ctx>({
  status: null,
  catalog: null,
  failed: false,
  refresh: async () => {},
  setStatus: () => {},
  welcomeOpen: false,
  openWelcome: () => {},
  closeWelcome: () => {},
})

export function ConfigProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<ConfigStatus | null>(null)
  const [catalog, setCatalog] = useState<Catalog | null>(null)
  const [failed, setFailed] = useState(false)
  // null: decide lo stato (aperta se non è configurato nulla); true/false: scelta dell'utente.
  const [welcome, setWelcome] = useState<boolean | null>(null)

  const refresh = useCallback(async () => {
    try {
      setStatus(await api.configStatus())
      setFailed(false)
    } catch {
      setFailed(true)
    }
  }, [])

  useEffect(() => {
    api
      .configStatus()
      .then(setStatus)
      .catch(() => setFailed(true))
    api
      .catalog()
      .then(setCatalog)
      .catch(() => setFailed(true))
  }, [])

  const configured = status?.configured ?? true
  // «Later» chiude la finestra fino al prossimo avvio; una volta configurato non ricompare.
  const welcomeOpen = welcome ?? (status !== null && !configured)

  const value = useMemo(
    () => ({
      status,
      catalog,
      failed,
      refresh,
      setStatus,
      welcomeOpen,
      openWelcome: () => setWelcome(true),
      closeWelcome: () => setWelcome(false),
    }),
    [status, catalog, failed, refresh, welcomeOpen],
  )
  return <ConfigCtx.Provider value={value}>{children}</ConfigCtx.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export function useConfig() {
  return useContext(ConfigCtx)
}

// Indirizzo sul PC stesso (loopback)? Stesso criterio del server (`providers/ollama.py`), che
// ricontrolla comunque: si legge il testo scritto dall'utente, senza il parser URL che
// normalizzerebbe forme come «127.1» in 127.0.0.1 (il server le considera non locali).
// eslint-disable-next-line react-refresh/only-export-components
export function isLoopbackUrl(value: string): boolean {
  const m = /^https?:\/\/(\[[^\]]*\]|[^/:?#@]*)/i.exec(value.trim())
  if (!m || !m[1]) return true // indirizzo incompleto mentre si scrive: nessun avviso
  const host = m[1].toLowerCase().replace(/\.$/, '')
  return (
    host === 'localhost' ||
    host.endsWith('.localhost') ||
    host === '[::1]' ||
    /^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(host)
  )
}
