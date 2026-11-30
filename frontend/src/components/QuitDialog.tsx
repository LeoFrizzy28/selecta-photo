import { Power } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from '../api.ts'
import { describeBusy, markStopped } from '../lifecycle.ts'
import { TEXTS } from '../texts.ts'

const T = TEXTS.app

// Fase 12: «Quit Selecta?», mostrata solo se un lavoro è in corso (altrimenti si chiude subito).
// Se la prima richiesta è fallita (`failed`) mostra l'errore e permette di riprovare.
export default function QuitDialog({
  busy,
  failed = false,
  onClose,
}: {
  busy: string[]
  failed?: boolean
  onClose: () => void
}) {
  const [quitting, setQuitting] = useState(false)
  const [error, setError] = useState(failed)
  const cancel = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    cancel.current?.focus() // il pulsante sicuro è quello già selezionato
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !quitting) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [quitting, onClose])

  const quit = async () => {
    setQuitting(true)
    setError(false)
    try {
      await api.quit(true)
      markStopped()
    } catch {
      setError(true)
      setQuitting(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-4" role="presentation">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="quit-title"
        className="flex w-full max-w-md flex-col gap-4 rounded-lg border border-bd bg-sf p-6"
      >
        <div className="flex items-center gap-2.5">
          <Power size={16} className="text-red" />
          <h2 id="quit-title" className="text-sm font-bold text-tw">
            {T.quitTitle}
          </h2>
        </div>
        {busy.length > 0 && <p className="text-xs text-t2">{T.quitBusy(describeBusy(busy))}</p>}
        {error && (
          <p className="text-xs text-red" role="alert">
            {T.quitError}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <button
            ref={cancel}
            type="button"
            onClick={onClose}
            disabled={quitting}
            className="rounded border border-bd px-4 py-2 text-xs text-t1 hover:bg-hov disabled:opacity-50"
          >
            {T.cancel}
          </button>
          <button
            type="button"
            onClick={quit}
            disabled={quitting}
            className="rounded bg-redsolid px-4 py-2 text-xs font-bold text-white hover:opacity-90 disabled:opacity-50"
          >
            {quitting ? T.quitting : busy.length > 0 ? T.quitAnyway : T.quit}
          </button>
        </div>
      </div>
    </div>
  )
}
