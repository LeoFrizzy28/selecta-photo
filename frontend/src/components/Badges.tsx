import type { Defect, DefectKind } from '../api.ts'
import { TEXTS } from '../texts.ts'

const D = TEXTS.defects

const LABEL: Record<DefectKind, string> = {
  blurry: D.blurry,
  motion: D.motion,
  clipped: D.clipped,
  crushed: D.crushed,
  duplicate: D.duplicate,
}

// Il tooltip mostra il valore misurato e la soglia (spec UI: badge dei difetti).
function tip(d: Defect): string {
  const t = d.threshold ?? 0
  switch (d.kind) {
    case 'blurry':
      return D.blurryTip(d.value, t)
    case 'motion':
      return D.motionTip(d.value, t)
    case 'clipped':
      return D.clippedTip(d.value, t)
    case 'crushed':
      return D.crushedTip(d.value, t)
    case 'duplicate':
      return D.duplicateTip(d.value)
  }
}

// Badge dei difetti: stesso componente nella griglia e nella vista ingrandita.
export default function Badges({ defects, className = '' }: { defects: Defect[]; className?: string }) {
  if (defects.length === 0) return null
  return (
    <ul className={`flex flex-wrap gap-1 ${className}`} aria-label={D.list}>
      {defects.map((d) => (
        <li
          key={d.kind}
          title={tip(d)}
          data-testid={`badge-${d.kind}`}
          className="rounded border border-redbd bg-redbg px-1.5 py-0.5 text-[10px] font-bold uppercase leading-none tracking-wide text-red"
        >
          {LABEL[d.kind]}
        </li>
      ))}
    </ul>
  )
}
