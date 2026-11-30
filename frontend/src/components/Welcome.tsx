import { Cpu, KeyRound, Settings, ShieldCheck, X } from 'lucide-react'
import { useEffect } from 'react'
import { useNavigate } from 'react-router-dom'
import { TEXTS } from '../texts.ts'
import { useConfig } from './ConfigContext.tsx'
import Logo from './Logo.tsx'

const T = TEXTS.welcome

// Finestra di benvenuto: solo istruzioni. Nessun campo della chiave (si inserisce in Settings).
export default function Welcome() {
  const { welcomeOpen, closeWelcome } = useConfig()
  const navigate = useNavigate()

  useEffect(() => {
    if (!welcomeOpen) return
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && closeWelcome()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [welcomeOpen, closeWelcome])

  if (!welcomeOpen) return null

  const go = (to: string) => {
    closeWelcome()
    navigate(to)
  }

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-6"
      role="dialog"
      aria-modal="true"
      aria-labelledby="welcome-title"
    >
      <div className="flex max-h-full w-full max-w-xl flex-col overflow-y-auto rounded-lg border border-bd bg-sf shadow-2xl">
        <div className="flex items-start justify-between gap-4 border-b border-bd px-6 py-5">
          <div className="flex items-center gap-4">
            <Logo />
            <div>
              <h2 id="welcome-title" className="text-lg font-bold text-tw">
                {T.title}
              </h2>
              <p className="text-[10px] uppercase tracking-widest text-t3">{T.tagline}</p>
            </div>
          </div>
          <button type="button" onClick={closeWelcome} aria-label={T.close} className="text-t3 hover:text-t1">
            <X size={16} />
          </button>
        </div>

        <div className="flex flex-col gap-5 px-6 py-5 text-xs">
          <p className="text-t2">{T.intro}</p>

          <div className="flex gap-3 rounded border border-bluebd bg-bluebg p-3 text-bluet">
            <ShieldCheck size={16} className="mt-0.5 shrink-0" />
            <div>
              <div className="font-bold">{T.privacyTitle}</div>
              <div className="mt-1">{T.privacy}</div>
            </div>
          </div>

          <div>
            <div className="cardh mb-3">
              <KeyRound size={14} /> {T.stepsTitle}
            </div>
            <ol className="flex flex-col gap-2">
              {T.steps.map((s, i) => (
                <li key={s.name} className="flex items-center gap-3">
                  <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded border border-bd2 text-[10px] font-bold text-t2">
                    {i + 1}
                  </span>
                  <span className="font-bold text-t1">{s.name}</span>
                  <span className="text-t3">{s.where}</span>
                </li>
              ))}
            </ol>
            <p className="mt-3 text-t3">{T.then}</p>
          </div>

          <div className="flex flex-wrap gap-x-5 gap-y-2">
            <button type="button" className="text-bluet hover:underline" onClick={() => go('/guide')}>
              {T.whereKey}
            </button>
            <button
              type="button"
              className="inline-flex items-center gap-1.5 text-bluet hover:underline"
              onClick={() => go('/settings?tab=ollama')}
            >
              <Cpu size={12} /> {T.useOllama}
            </button>
          </div>
        </div>

        <div className="flex justify-end gap-2 border-t border-bd px-6 py-4">
          <button type="button" className="btn btn-s" onClick={closeWelcome}>
            {T.later}
          </button>
          <button type="button" className="btn btn-p" onClick={() => go('/settings')}>
            <Settings size={14} /> {T.openSettings}
          </button>
        </div>
      </div>
    </div>
  )
}
