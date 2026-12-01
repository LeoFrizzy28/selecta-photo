import { AppWindow } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api, ApiError } from '../api.ts'
import { codeParts, launcherErrorText, launcherOffer } from '../launcher.ts'
import type { LauncherChoice } from '../launcher.ts'
import { TEXTS } from '../texts.ts'
import { useConfig } from './ConfigContext.tsx'

const T = TEXTS.app

// «Add Selecta to your applications menu?» (solo Linux): una volta, finché l'utente non sceglie.
// Aspetta che la finestra di benvenuto sia chiusa, per non sovrapporsi.
export default function LauncherPrompt() {
  const { status, welcomeOpen } = useConfig()
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const later = useRef<HTMLButtonElement>(null)
  const loaded = status !== null

  useEffect(() => {
    if (!loaded || welcomeOpen) return
    let alive = true
    api
      .appStatus()
      .then((s) => {
        if (alive && launcherOffer.shouldShow(s.launcher)) setOpen(true)
      })
      .catch(() => {})
    return () => {
      alive = false
    }
  }, [loaded, welcomeOpen])

  useEffect(() => {
    if (open) later.current?.focus()
  }, [open])

  if (!open) return null

  const choose = async (choice: LauncherChoice) => {
    setBusy(true)
    setError(null)
    try {
      await launcherOffer.answer(choice, api.launcher)
      setOpen(false)
    } catch (e) {
      if (choice === 'later') setOpen(false) // la domanda tornerà al prossimo avvio
      else setError(launcherErrorText(e instanceof ApiError ? e.kind : undefined, T.launcherError))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-4" role="presentation">
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="launcher-title"
        className="flex w-full max-w-md flex-col gap-4 rounded-lg border border-bd bg-sf p-6"
      >
        <div className="flex items-center gap-2.5">
          <AppWindow size={16} className="text-t2" />
          <h2 id="launcher-title" className="text-sm font-bold text-tw">
            {T.launcherTitle}
          </h2>
        </div>
        <p className="text-xs text-t2">
          {codeParts(T.launcherBody).map((p, i) =>
            p.code ? (
              <code key={i} className="rounded bg-hov px-1 text-t1">
                {p.text}
              </code>
            ) : (
              <span key={i}>{p.text}</span>
            ),
          )}
        </p>
        {error && (
          <p className="text-xs text-red" role="alert">
            {error}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <button
            ref={later}
            type="button"
            onClick={() => void choose('later')}
            disabled={busy}
            className="rounded border border-bd px-4 py-2 text-xs text-t1 hover:bg-hov disabled:opacity-50"
          >
            {T.launcherLater}
          </button>
          <button type="button" onClick={() => void choose('add')} disabled={busy} className="btn btn-p disabled:opacity-50">
            {busy ? T.launcherAdding : T.launcherAdd}
          </button>
        </div>
      </div>
    </div>
  )
}
