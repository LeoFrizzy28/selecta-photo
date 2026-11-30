import { Trash2 } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, ApiError } from '../api.ts'
import { TEXTS } from '../texts.ts'

const T = TEXTS.removeDialog

// Conferma «Remove session from Selecta?»: spiega che i file dell'utente non si toccano.
export default function RemoveSessionDialog({
  sessionId,
  onClose,
  onRemoved,
}: {
  sessionId: number
  onClose: () => void
  onRemoved: () => void
}) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const cancel = useRef<HTMLButtonElement>(null)

  useEffect(() => {
    cancel.current?.focus() // il pulsante sicuro è quello già selezionato
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape' && !busy) onClose()
    }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [busy, onClose])

  const remove = async () => {
    setBusy(true)
    setError(null)
    try {
      await api.deleteSession(sessionId)
      onRemoved()
    } catch (e) {
      // 404: la sessione non esiste più, il risultato voluto è comunque raggiunto
      if (e instanceof ApiError && e.status === 404) {
        onRemoved()
        return
      }
      setError((e instanceof ApiError && e.kind && T.errors[e.kind]) || T.errors.generic)
      setBusy(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-4" role="presentation">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="remove-title"
        className="flex w-full max-w-md flex-col gap-4 rounded-lg border border-bd bg-sf p-6"
      >
        <div className="flex items-center gap-2.5">
          <Trash2 size={16} className="text-red" />
          <h2 id="remove-title" className="text-sm font-bold text-tw">
            {T.title}
          </h2>
        </div>
        <p className="text-xs text-t2">{T.body}</p>
        {error && (
          <p className="text-xs text-red" role="alert">
            {error}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <button
            ref={cancel}
            type="button"
            onClick={onClose}
            disabled={busy}
            className="rounded border border-bd px-4 py-2 text-xs text-t1 hover:bg-hov disabled:opacity-50"
          >
            {T.cancel}
          </button>
          <button
            type="button"
            onClick={remove}
            disabled={busy}
            className="rounded bg-redsolid px-4 py-2 text-xs font-bold text-white hover:opacity-90 disabled:opacity-50"
          >
            {busy ? T.removing : T.remove}
          </button>
        </div>
      </div>
    </div>
  )
}
