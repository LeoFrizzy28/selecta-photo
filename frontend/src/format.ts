import { EXPORT_DIR, TEXTS } from './texts.ts'

// "2024-05-01T10:20:30" -> "10:20:30"
export function timeOf(iso: string | null): string {
  return iso && iso.length >= 19 ? iso.slice(11, 19) : TEXTS.scenes.noTime
}


// Costo in dollari: 4 decimali sotto un centesimo, altrimenti 2. null = prezzo sconosciuto.
export function formatCost(cost: number | null): string {
  if (cost === null) return '—'
  return `$${cost < 0.01 ? cost.toFixed(4) : cost.toFixed(2)}`
}

// «2026-11-13» -> «13/11/2026» (data dei prezzi di pricing.toml).
export function formatDate(iso: string | null): string {
  const m = iso ? /^(\d{4})-(\d{2})-(\d{2})$/.exec(iso) : null
  return m ? `${m[3]}/${m[2]}/${m[1]}` : '—'
}

// Megabyte con una cifra decimale («0.0» per zero).
export function formatMb(bytes: number): string {
  return (bytes / (1024 * 1024)).toFixed(1)
}

// «1h 05m», «4m 12s», «37s»
export function formatDuration(seconds: number): string {
  const s = Math.max(0, Math.round(seconds))
  const h = Math.floor(s / 3600)
  const m = Math.floor((s % 3600) / 60)
  if (h > 0) return `${h}h ${String(m).padStart(2, '0')}m`
  if (m > 0) return `${m}m ${String(s % 60).padStart(2, '0')}s`
  return `${s}s`
}

// Percorso della sottocartella della selezione, con il separatore della cartella della sessione.
export function selectionPath(folder: string): string {
  const sep = folder.includes('\\') && !folder.includes('/') ? '\\' : '/'
  return `${folder.replace(/[\\/]+$/, '')}${sep}${EXPORT_DIR}`
}
