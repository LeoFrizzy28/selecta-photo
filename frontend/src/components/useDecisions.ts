import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../api.ts'
import type { DecisionChoice } from '../api.ts'
import type { UserChoice, UserChoices } from '../decisions.ts'

// Correzioni dell'utente di una sessione (Fase 8): si caricano dal server, si aggiornano subito
// a schermo e si salvano con PUT /api/decisions; se il salvataggio fallisce si torna al valore
// precedente (e si avvisa). Persistono al riavvio perché stanno nel database.
export function useDecisions(sessionId: number) {
  const [user, setUser] = useState<UserChoices>(new Map())
  const [ready, setReady] = useState(false)
  const [error, setError] = useState<'load' | 'save' | null>(null)
  const current = useRef<Map<number, UserChoice>>(new Map())
  // Le richieste partono una dopo l'altra: l'ordine dei tasti è l'ordine in cui il server le salva.
  const queue = useRef<Promise<unknown>>(Promise.resolve())

  useEffect(() => {
    let cancelled = false
    api
      .decisions(sessionId)
      .then((d) => {
        if (cancelled) return
        current.current = new Map(d.user.map((u) => [u.photo_id, u.choice]))
        setUser(new Map(current.current))
      })
      .catch(() => !cancelled && setError('load'))
      .finally(() => !cancelled && setReady(true))
    return () => {
      cancelled = true
    }
  }, [sessionId])

  const set = useCallback((photoId: number, choice: UserChoice | undefined) => {
    const next = new Map(current.current)
    if (choice === undefined) next.delete(photoId)
    else next.set(photoId, choice)
    current.current = next
    setUser(next)
  }, [])

  const decide = useCallback(
    (photoId: number, groupId: number | null, choice: DecisionChoice) => {
      const before = current.current.get(photoId)
      set(photoId, choice === 'clear' ? undefined : choice)
      setError(null)
      queue.current = queue.current.then(() =>
        api.putDecisions(sessionId, [{ photo_id: photoId, group_id: groupId, choice }]).catch(() => {
          set(photoId, before)
          setError('save')
        }),
      )
    },
    [sessionId, set],
  )

  return { user, ready, error, decide }
}
