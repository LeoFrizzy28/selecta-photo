// Messaggi del riquadro «XMP sidecars» (Fase 10, ultimo giro: S7 e S8). Funzioni pure, provate
// in xmpStatus.test.ts; i testi stanno solo in texts.ts.
import type { XmpPreview, XmpResult } from './api.ts'
import { TEXTS } from './texts.ts'

const M = TEXTS.export.xmp

type Counts = Pick<XmpPreview, 'total' | 'originals' | 'copies' | 'unchanged' | 'skipped_foreign' | 'skipped_other'>

/** Si può scrivere solo se c'è almeno un file da creare o aggiornare. */
export function canWriteXmp(plan: Counts | null): boolean {
  return plan !== null && plan.total > 0
}

/** Riga principale dell'anteprima: da scrivere, oppure perché non c'è niente da scrivere. */
export function xmpPlanLine(p: Counts): string {
  if (p.total > 0) return M.plan(p.total, p.originals, p.copies)
  if (p.skipped_foreign === 0 && p.skipped_other === 0) {
    return p.unchanged > 0 ? M.allUpToDate(p.unchanged) : M.nothingYet
  }
  return M.nothingToWrite(p.unchanged, p.skipped_foreign, p.skipped_other)
}

/** Righe di dettaglio sotto l'anteprima, solo quando c'è qualcosa da scrivere (altrimenti
 *  la riga principale dice già tutto). */
export function xmpPlanDetails(p: Counts): { unchanged?: string; foreign?: string; other?: string } {
  if (p.total === 0) return {}
  return {
    unchanged: p.unchanged > 0 ? M.unchanged(p.unchanged) : undefined,
    foreign: p.skipped_foreign > 0 ? M.foreign(p.skipped_foreign) : undefined,
    other: p.skipped_other > 0 ? M.other(p.skipped_other) : undefined,
  }
}

/** Esito di una scrittura: sempre una riga di riepilogo, più gli avvisi che servono. */
export function xmpResultLines(r: Pick<XmpResult, 'created' | 'updated' | 'unchanged' | 'skipped_foreign' | 'skipped_other' | 'errors'>): {
  summary: string
  foreign?: string
  other?: string
  errors?: string
} {
  return {
    summary: M.result(r.created, r.updated, r.unchanged, r.skipped_foreign + r.skipped_other, r.errors),
    foreign: r.skipped_foreign > 0 ? M.foreign(r.skipped_foreign) : undefined,
    other: r.skipped_other > 0 ? M.other(r.skipped_other) : undefined,
    errors: r.errors > 0 ? M.resultErrors(r.errors) : undefined,
  }
}
