// Prove dei messaggi del riquadro «XMP sidecars» (S7, S8). `npm test` (node --test).
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { TEXTS } from './texts.ts'
import { canWriteXmp, xmpPlanDetails, xmpPlanLine, xmpResultLines } from './xmpStatus.ts'

const zero = { total: 0, originals: 0, copies: 0, unchanged: 0, skipped_foreign: 0, skipped_other: 0 }

test('S8: con file di un altro programma non dice mai «all up to date»', () => {
  const line = xmpPlanLine({ ...zero, skipped_foreign: 48 })
  assert.equal(line, 'Nothing to write: 48 skipped because they belong to another program.')
  assert.doesNotMatch(line, /all .*up to date/i)
  const mixed = xmpPlanLine({ ...zero, unchanged: 3, skipped_foreign: 46, skipped_other: 1 })
  assert.equal(
    mixed,
    'Nothing to write: 3 already up to date, 46 skipped because they belong to another program, 1 skipped for safety (link, name clash or missing file).',
  )
  assert.doesNotMatch(mixed, /all .*up to date/i)
})

test('S8: i casi si distinguono', () => {
  assert.equal(xmpPlanLine({ ...zero, unchanged: 49 }), 'Nothing to write: all 49 XMP files are already up to date.')
  assert.equal(xmpPlanLine(zero), TEXTS.export.xmp.nothingYet)
  assert.match(xmpPlanLine({ ...zero, total: 5, originals: 3, copies: 2, skipped_foreign: 4 }), /^5 XMP files will be written/)
  const d = xmpPlanDetails({ ...zero, total: 5, originals: 3, copies: 2, unchanged: 1, skipped_foreign: 4 })
  assert.equal(d.unchanged, '1 already up to date.')
  assert.match(d.foreign ?? '', /^4 XMP files were written by another program/)
  assert.equal(d.other, undefined)
  // niente da scrivere: la riga principale dice già tutto, nessun dettaglio ripetuto
  assert.deepEqual(xmpPlanDetails({ ...zero, skipped_foreign: 48 }), {})
})

test('S7: il pulsante si disattiva quando non c’è niente da scrivere', () => {
  assert.equal(canWriteXmp(null), false)
  assert.equal(canWriteXmp({ ...zero, skipped_foreign: 48 }), false)
  assert.equal(canWriteXmp({ ...zero, unchanged: 10 }), false)
  assert.equal(canWriteXmp({ ...zero, total: 1, originals: 1 }), true)
})

test('S7: dopo ogni scrittura c’è sempre un esito', () => {
  const none = xmpResultLines({ created: 0, updated: 0, unchanged: 0, skipped_foreign: 0, skipped_other: 0, errors: 0 })
  assert.equal(none.summary, 'XMP files: 0 written, 0 updated, 0 already up to date, 0 skipped, 0 errors.')
  assert.equal(none.errors, undefined)
  const r = xmpResultLines({ created: 3, updated: 2, unchanged: 1, skipped_foreign: 48, skipped_other: 1, errors: 1 })
  assert.equal(r.summary, 'XMP files: 3 written, 2 updated, 1 already up to date, 49 skipped, 1 error.')
  assert.match(r.foreign ?? '', /^48 XMP files were written by another program/)
  assert.match(r.other ?? '', /^1 skipped for safety/)
  assert.match(r.errors ?? '', /^1 XMP file could not be written/)
})

test('S5: testo dedicato per la cartella occupata da un’altra sessione', () => {
  const msg = 'Another session is working on this folder. Try again in a moment.'
  assert.equal(TEXTS.export.xmp.errors.folder_busy, msg)
  assert.equal(TEXTS.export.errors.folder_busy, msg)
  assert.doesNotMatch(TEXTS.export.xmp.errors.folder_busy, /\//) // nessun percorso
})
