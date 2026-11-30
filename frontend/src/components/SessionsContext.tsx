import { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react'
import type { ReactNode } from 'react'
import { api } from '../api.ts'
import type { Session } from '../api.ts'

interface Ctx {
  sessions: Session[]
  loaded: boolean
  failed: boolean
  refresh: () => void
}

const SessionsCtx = createContext<Ctx>({ sessions: [], loaded: false, failed: false, refresh: () => {} })

export function SessionsProvider({ children }: { children: ReactNode }) {
  const [sessions, setSessions] = useState<Session[]>([])
  const [loaded, setLoaded] = useState(false)
  const [failed, setFailed] = useState(false)

  const refresh = useCallback(() => {
    api
      .sessions()
      .then((s) => {
        setSessions(s)
        setFailed(false)
      })
      .catch(() => setFailed(true))
      .finally(() => setLoaded(true))
  }, [])

  useEffect(refresh, [refresh])

  const value = useMemo(() => ({ sessions, loaded, failed, refresh }), [sessions, loaded, failed, refresh])
  return <SessionsCtx.Provider value={value}>{children}</SessionsCtx.Provider>
}

// eslint-disable-next-line react-refresh/only-export-components
export function useSessions() {
  return useContext(SessionsCtx)
}
