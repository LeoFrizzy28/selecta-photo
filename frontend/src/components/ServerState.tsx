import { PowerOff } from 'lucide-react'
import { useEffect, useState } from 'react'
import { startHeartbeat, type ServerState as State } from '../lifecycle.ts'
import { TEXTS } from '../texts.ts'

const T = TEXTS.app

// Fase 12: battito verso il server e schermata finale quando il server non c'è più.
export default function ServerState() {
  const [state, setState] = useState<State>('ok')

  useEffect(() => startHeartbeat(setState), [])

  if (state === 'ok') return null
  const stopped = state === 'stopped'
  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-bg p-6" role="presentation">
      <div
        role="alertdialog"
        aria-modal="true"
        aria-labelledby="server-state-title"
        aria-describedby="server-state-body"
        className="flex w-full max-w-md flex-col items-center gap-3 rounded-lg border border-bd bg-sf p-8 text-center"
      >
        <PowerOff size={20} className="text-t3" />
        <h2 id="server-state-title" className="text-sm font-bold text-tw">
          {stopped ? T.stoppedTitle : T.lostTitle}
        </h2>
        <p id="server-state-body" className="text-xs text-t2">
          {stopped ? T.stoppedBody : T.lostBody}
        </p>
        {!stopped && (
          <button
            type="button"
            onClick={() => window.location.reload()}
            className="mt-2 rounded border border-bd px-4 py-2 text-xs text-t1 hover:bg-hov"
          >
            {T.reload}
          </button>
        )}
      </div>
    </div>
  )
}
