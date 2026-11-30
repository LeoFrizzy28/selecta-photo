// Prove dei tasti rapidi e delle decisioni. Si eseguono con `npm test` (node --test, nessuna dipendenza).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { Group } from './api.ts'
import { isKept, keptIds, matchesFilter, photoState } from './decisions.ts'
import type { UserChoice } from './decisions.ts'
import { actionFor, createKeyHandler } from './reviewKeys.ts'
import type { KeyAction, KeyEventLike, KeyHandlers } from './reviewKeys.ts'

const base = { ctrlKey: false, altKey: false, metaKey: false, inTextField: false, onOtherControl: false, inOtherModal: false }

function press(key: string, extra: Partial<KeyEventLike> = {}) {
  const calls = { prevented: 0, stopped: 0 }
  const ev: KeyEventLike = {
    key,
    ...base,
    ...extra,
    preventDefault: () => void calls.prevented++,
    stopPropagation: () => void calls.stopped++,
  }
  return { ev, calls }
}

function setup(detailOpen = false) {
  const fired: KeyAction[] = []
  const names: KeyAction[] = ['prev', 'next', 'groupPrev', 'groupNext', 'keep', 'reject', 'toggleDetail', 'close']
  const handlers = Object.fromEntries(names.map((n) => [n, () => void fired.push(n)])) as KeyHandlers
  const state = { detailOpen }
  const handle = createKeyHandler(() => ({ detailOpen: state.detailOpen, handlers }))
  return { fired, handle, state }
}

test('mappa dei tasti: frecce, Invio, X, Spazio, Esc', () => {
  const k = (key: string) => actionFor({ key, ...base }, false)
  assert.equal(k('ArrowLeft'), 'prev')
  assert.equal(k('ArrowRight'), 'next')
  assert.equal(k('ArrowUp'), 'groupPrev')
  assert.equal(k('ArrowDown'), 'groupNext')
  assert.equal(k('Enter'), 'keep')
  assert.equal(k('x'), 'reject')
  assert.equal(k('X'), 'reject')
  assert.equal(k(' '), 'toggleDetail')
  assert.equal(k('Escape'), null) // senza dettaglio aperto Esc non fa nulla
  assert.equal(actionFor({ key: 'Escape', ...base }, true), 'close')
  assert.equal(k('a'), null)
})

test('un tasto riconosciuto agisce una sola volta e non arriva ad altri ascoltatori', () => {
  const { fired, handle } = setup()
  const { ev, calls } = press(' ')
  assert.equal(handle(ev), 'toggleDetail')
  assert.deepEqual(fired, ['toggleDetail']) // una sola azione: niente apri-e-richiudi
  assert.equal(calls.prevented, 1)
  assert.equal(calls.stopped, 1)
})

test('con il dettaglio aperto le frecce e Spazio vanno al dettaglio, una volta sola', () => {
  const { fired, handle } = setup(true)
  handle(press('ArrowRight').ev)
  handle(press(' ').ev)
  handle(press('Escape').ev)
  handle(press('ArrowDown').ev) // su/giù cambiano scena anche dal dettaglio
  assert.deepEqual(fired, ['next', 'toggleDetail', 'close', 'groupNext'])
})

test('Invio e X non si ripetono tenendo premuto il tasto', () => {
  const { fired, handle } = setup()
  handle(press('Enter').ev)
  handle(press('Enter', { repeat: true }).ev)
  handle(press('x', { repeat: true }).ev)
  assert.deepEqual(fired, ['keep'])
})

test('i campi di testo, le altre finestre e le combinazioni con Ctrl/Alt/Meta passano intatti', () => {
  const { fired, handle } = setup()
  for (const extra of [{ inTextField: true }, { inOtherModal: true }, { ctrlKey: true }, { altKey: true }, { metaKey: true }]) {
    const { ev, calls } = press('Enter', extra)
    assert.equal(handle(ev), null)
    assert.equal(calls.prevented + calls.stopped, 0)
  }
  assert.deepEqual(fired, [])
})

test('un pulsante fuori dalla griglia tiene per sé Invio e Spazio, ma non X né le frecce', () => {
  const { fired, handle } = setup()
  assert.equal(handle(press('Enter', { onOtherControl: true }).ev), null)
  assert.equal(handle(press(' ', { onOtherControl: true }).ev), null)
  assert.equal(handle(press('ArrowRight', { onOtherControl: true }).ev), 'next')
  assert.deepEqual(fired, ['next'])
})

test('il gestore legge sempre lo stato aggiornato (dettaglio aperto o chiuso)', () => {
  const { fired, handle, state } = setup(false)
  handle(press('Escape').ev)
  state.detailOpen = true
  handle(press('Escape').ev)
  assert.deepEqual(fired, ['close'])
})

// ---------- decisioni ----------

const group = (over: Partial<Group> = {}): Group => ({
  id: 1,
  index: 1,
  start: null,
  end: null,
  count: 3,
  recommended_photo: 10,
  ai_pick: 11,
  photo_ids: [10, 11, 12],
  ...over,
})
const choices = (entries: [number, UserChoice][]) => new Map(entries)

test('senza correzioni vale la scelta dell\'AI; senza AI la foto consigliata', () => {
  const user = choices([])
  assert.deepEqual(keptIds([group()], user), [11])
  assert.deepEqual(keptIds([group({ ai_pick: null })], user), [10])
})

test('la correzione dell\'utente vince: Your pick sostituisce l\'AI, Dropped, più foto tenute', () => {
  const g = group()
  assert.equal(photoState(g, 12, choices([[12, 'keep']])), 'yourPick')
  assert.equal(photoState(g, 11, choices([[12, 'keep']])), 'drop') // sostituita da Your pick
  assert.deepEqual(keptIds([g], choices([[12, 'keep']])), [12])
  assert.deepEqual(keptIds([g], choices([[11, 'keep'], [12, 'keep']])), [11, 12]) // entrambe a mano
  assert.equal(photoState(g, 11, choices([[10, 'reject']])), 'keep') // uno scarto non sostituisce
  assert.equal(photoState(g, 11, choices([[11, 'reject']])), 'drop')
  assert.equal(photoState(g, 11, choices([[11, 'keep']])), 'keep') // conferma: non è «Your pick»
  assert.deepEqual(keptIds([g], choices([[11, 'reject'], [12, 'keep']])), [12])
  assert.equal(isKept(g, 10, choices([[10, 'keep']])), true)
})

test('filtri: tutte, scelte dell\'AI, scartate, da rivedere', () => {
  const g = group()
  const none = choices([])
  const done = choices([[12, 'reject']])
  assert.equal(matchesFilter(g, none, 'all'), true)
  assert.equal(matchesFilter(g, none, 'ai'), true)
  assert.equal(matchesFilter(group({ ai_pick: null }), none, 'ai'), false)
  assert.equal(matchesFilter(g, none, 'rejected'), false)
  assert.equal(matchesFilter(g, done, 'rejected'), true)
  assert.equal(matchesFilter(g, none, 'notReviewed'), true)
  assert.equal(matchesFilter(g, done, 'notReviewed'), false)
})
