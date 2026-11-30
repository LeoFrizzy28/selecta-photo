import { useEffect, useState } from 'react'
import { api } from '../api.ts'
import { useSessions } from './SessionsContext.tsx'

// Sessione ricordata dal browser (indirizzo, cronologia, segnalibro) che non esiste più:
// la dimentica e porta a «New Session», senza chiedere al server una pagina che darebbe 404.
// Si guarda l'elenco delle sessioni (che non dà mai 404): se manca anche dopo un aggiornamento
// (la sessione potrebbe essere appena nata) si torna alla schermata iniziale.
export function useSessionKnown(id: number): 'checking' | 'known' | 'gone' {
  const { sessions, loaded, refresh } = useSessions()
  const inList = sessions.some((s) => s.id === id)
  // Esito dell'ultima verifica fresca per questo id (null = non ancora fatta).
  const [fresh, setFresh] = useState<{ id: number; known: boolean } | null>(null)

  useEffect(() => {
    if (!loaded || inList || !Number.isInteger(id)) return
    let cancelled = false
    api
      .sessions()
      .then((list) => {
        if (cancelled) return
        const known = list.some((s) => s.id === id)
        setFresh({ id, known })
        if (known) refresh()
      })
      .catch(() => !cancelled && setFresh({ id, known: true })) // errore di rete: non si decide
    return () => {
      cancelled = true
    }
  }, [loaded, inList, id, refresh])

  if (!Number.isInteger(id)) return 'gone'
  if (inList) return 'known'
  if (!loaded) return 'checking'
  if (fresh?.id === id) return fresh.known ? 'known' : 'gone'
  return 'checking'
}
