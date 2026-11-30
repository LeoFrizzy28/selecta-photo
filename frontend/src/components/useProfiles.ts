import { useEffect, useState } from 'react'
import { api } from '../api.ts'
import type { ProfileInfo } from '../api.ts'
import { TEXTS } from '../texts.ts'

// Profili per genere (Fase 9): letti da GET /api/profiles una volta per caricamento della
// pagina. I profili sono file TOML: il nome viene sempre dal server, mai da una lista fissa.
let cache: Promise<ProfileInfo[]> | null = null

function load(): Promise<ProfileInfo[]> {
  if (!cache) {
    cache = api.profiles().catch((e: unknown) => {
      cache = null // al prossimo uso si riprova
      throw e
    })
  }
  return cache
}

export function useProfiles(): { profiles: ProfileInfo[] | null; failed: boolean } {
  const [profiles, setProfiles] = useState<ProfileInfo[] | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    let alive = true
    load()
      .then((p) => alive && setProfiles(p))
      .catch(() => alive && setFailed(true))
    return () => {
      alive = false
    }
  }, [])
  return { profiles, failed }
}

// Nome mostrato per un id di profilo («generic» per le sessioni create prima della Fase 9).
export function profileName(profiles: ProfileInfo[] | null, id: string): string {
  if (id === 'generic' || !id) return TEXTS.profiles.generic
  return profiles?.find((p) => p.id === id)?.name ?? id
}
