// Tasti rapidi della revisione (spec UI, «Tasti rapidi»). Un solo ascoltatore sulla finestra
// per tutta la vista (griglia e Photo Detail): così non c'è il rischio che due ascoltatori
// reagiscano allo stesso tasto (per esempio Spazio che chiude e subito riapre il dettaglio).
// La logica è pura e non dipende dal DOM: si prova con `npm test`.

export type KeyAction =
  | 'prev' // ← foto precedente nel gruppo
  | 'next' // → foto successiva nel gruppo
  | 'groupPrev' // ↑ gruppo precedente
  | 'groupNext' // ↓ gruppo successivo
  | 'keep' // Invio: Keep Shot
  | 'reject' // X: Reject
  | 'toggleDetail' // Spazio: apre o chiude Photo Detail
  | 'close' // Esc: chiude Photo Detail

export interface KeyLike {
  key: string
  ctrlKey: boolean
  altKey: boolean
  metaKey: boolean
  // Dove è finito il tasto: un campo di testo lo tiene per sé; un pulsante fuori dalla
  // griglia tiene per sé Invio e Spazio (altrimenti «Reject» attivato con Invio terrebbe la foto).
  inTextField: boolean
  onOtherControl: boolean
  // Un'altra finestra modale (benvenuto, conferma, selettore) è aperta sopra la revisione.
  inOtherModal: boolean
}

export function actionFor(k: KeyLike, detailOpen: boolean): KeyAction | null {
  if (k.ctrlKey || k.altKey || k.metaKey || k.inTextField || k.inOtherModal) return null
  switch (k.key) {
    case 'ArrowLeft':
      return 'prev'
    case 'ArrowRight':
      return 'next'
    case 'ArrowUp':
      return 'groupPrev'
    case 'ArrowDown':
      return 'groupNext'
    case 'x':
    case 'X':
      return 'reject'
    case 'Enter':
      return k.onOtherControl ? null : 'keep'
    case ' ':
      return k.onOtherControl ? null : 'toggleDetail'
    case 'Escape':
      return detailOpen ? 'close' : null
    default:
      return null
  }
}

export interface KeyEventLike extends KeyLike {
  repeat?: boolean
  preventDefault: () => void
  stopPropagation: () => void
}

export type KeyHandlers = Record<KeyAction, () => void>

// Crea il gestore da collegare a `window`. `current` restituisce lo stato aggiornato a ogni
// tasto (nessun ascoltatore da ricreare). I tasti riconosciuti non arrivano ad altri
// ascoltatori né ai pulsanti della pagina; quelli ignorati passano intatti.
export function createKeyHandler(current: () => { detailOpen: boolean; handlers: KeyHandlers }) {
  return (e: KeyEventLike): KeyAction | null => {
    const { detailOpen, handlers } = current()
    const action = actionFor(e, detailOpen)
    if (action === null) return null
    e.preventDefault()
    e.stopPropagation()
    // Tenere premuto Invio o X non deve ripetere la decisione (né aprire e chiudere il dettaglio).
    if (e.repeat && (action === 'keep' || action === 'reject' || action === 'toggleDetail')) return action
    handlers[action]()
    return action
  }
}

// Adattatore per un vero KeyboardEvent.
export function toKeyEvent(e: KeyboardEvent): KeyEventLike {
  const el = e.target instanceof Element ? e.target : null
  const tag = el?.tagName
  return {
    key: e.key,
    ctrlKey: e.ctrlKey,
    altKey: e.altKey,
    metaKey: e.metaKey,
    repeat: e.repeat,
    inTextField: tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || Boolean(el?.closest('[contenteditable="true"]')),
    onOtherControl: Boolean(el?.closest('button, a, [role="menuitem"]') && !el?.closest('[data-review-item]')),
    inOtherModal: Boolean(el?.closest('[aria-modal="true"]:not([data-review-detail])')),
    preventDefault: () => e.preventDefault(),
    stopPropagation: () => e.stopPropagation(),
  }
}
