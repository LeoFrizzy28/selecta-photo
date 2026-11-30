import { ChevronRight, Folder, FolderUp, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { api } from '../api.ts'
import type { Browse } from '../api.ts'
import { TEXTS } from '../texts.ts'

interface Crumb {
  label: string
  path: string
}

// Briciole del percorso, per Windows (C:\a\b) e POSIX (/a/b).
function crumbs(path: string): Crumb[] {
  if (!path) return []
  const win = /^[A-Za-z]:[\\/]/.test(path)
  const parts = path.split(/[\\/]/).filter(Boolean)
  const out: Crumb[] = []
  if (win) {
    let acc = ''
    parts.forEach((p, i) => {
      acc = i === 0 ? `${p}\\` : acc.endsWith('\\') ? acc + p : `${acc}\\${p}`
      out.push({ label: i === 0 ? `${p}\\` : p, path: acc })
    })
  } else {
    out.push({ label: '/', path: '/' })
    let acc = ''
    for (const p of parts) {
      acc += `/${p}`
      out.push({ label: p, path: acc })
    }
  }
  return out
}

export default function FolderPicker({
  initial,
  onSelect,
  onClose,
}: {
  initial: string
  onSelect: (path: string) => void
  onClose: () => void
}) {
  const [data, setData] = useState<Browse | null>(null)
  const [error, setError] = useState(false)
  const [loading, setLoading] = useState(true)
  const target = useRef(initial)

  const load = (path: string) => {
    setLoading(true)
    setError(false)
    api
      .browse(path)
      .then((d) => setData(d))
      .catch(() => {
        // percorso iniziale non valido: si riparte dalla radice
        if (path !== '' && data === null) load('')
        else setError(true)
      })
      .finally(() => setLoading(false))
  }

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => load(target.current), [])

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose()
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const isWindowsRoot = data !== null && data.path === '' // elenco delle unità: non selezionabile
  const isWin = data !== null && /^[A-Za-z]:/.test(data.path)

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-overlay p-6" role="dialog" aria-modal="true" aria-label={TEXTS.picker.title}>
      <div className="flex max-h-full w-full max-w-xl flex-col rounded-lg border border-bd bg-sf shadow-2xl">
        <div className="flex items-center justify-between border-b border-bd px-5 py-4">
          <span className="text-sm font-bold text-tw">{TEXTS.picker.title}</span>
          <button type="button" onClick={onClose} aria-label={TEXTS.picker.cancel} className="text-t3 hover:text-t1">
            <X size={16} />
          </button>
        </div>

        <div className="flex flex-wrap items-center gap-1 border-b border-bd px-5 py-2.5 text-xs">
          {(isWin || isWindowsRoot) && (
            <>
              <button type="button" onClick={() => load('')} className="text-bluet hover:underline">
                {TEXTS.picker.thisPc}
              </button>
              {data && data.path !== '' && <ChevronRight size={12} className="text-t4" />}
            </>
          )}
          {data &&
            crumbs(data.path).map((c, i, arr) => (
              <span key={c.path} className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => load(c.path)}
                  className={i === arr.length - 1 ? 'font-bold text-t1' : 'text-bluet hover:underline'}
                >
                  {c.label}
                </button>
                {i < arr.length - 1 && <ChevronRight size={12} className="text-t4" />}
              </span>
            ))}
        </div>

        <div className="min-h-64 flex-1 overflow-y-auto p-2" style={{ maxHeight: '50vh' }}>
          {data?.parent && (
            <button
              type="button"
              onClick={() => load(data.parent!)}
              className="flex h-9 w-full items-center gap-3 rounded px-3 text-left text-xs text-t2 hover:bg-hov"
            >
              <FolderUp size={14} /> {TEXTS.picker.up}
            </button>
          )}
          {loading && <div className="px-3 py-4 text-xs text-t3">{TEXTS.picker.loading}</div>}
          {error && <div className="px-3 py-4 text-xs text-red">{TEXTS.picker.error}</div>}
          {!loading && !error && data && data.entries.length === 0 && (
            <div className="px-3 py-4 text-xs text-t3">{TEXTS.picker.empty}</div>
          )}
          {!loading &&
            data?.entries.map((e) => (
              <button
                key={e.path}
                type="button"
                onClick={() => load(e.path)}
                className="flex h-9 w-full items-center gap-3 rounded px-3 text-left text-xs text-t1 hover:bg-hov"
              >
                <Folder size={14} className="shrink-0 text-t3" />
                <span className="truncate">{e.name}</span>
              </button>
            ))}
        </div>

        <div className="flex items-center justify-between gap-3 border-t border-bd px-5 py-4">
          <span className="text-[10px] text-t3">{TEXTS.picker.onlyFolders}</span>
          <div className="flex gap-2">
            <button type="button" className="btn btn-s" onClick={onClose}>
              {TEXTS.picker.cancel}
            </button>
            <button
              type="button"
              className="btn btn-p"
              disabled={!data || isWindowsRoot}
              onClick={() => data && onSelect(data.path)}
            >
              {TEXTS.picker.select}
            </button>
          </div>
        </div>
      </div>
    </div>
  )
}
