import assert from 'node:assert/strict'
import { test } from 'node:test'
import { selectionPath } from './format.ts'
import { EXPORT_DIR, TEXTS } from './texts.ts'

test('the export folder is Selecta_selection, with the separator of the session folder', () => {
  assert.equal(EXPORT_DIR, 'Selecta_selection')
  assert.equal(selectionPath('/home/me/Photos/shoot'), '/home/me/Photos/shoot/Selecta_selection')
  assert.equal(selectionPath('/home/me/Photos/shoot/'), '/home/me/Photos/shoot/Selecta_selection')
  assert.equal(selectionPath('C:\\Photos\\shoot'), 'C:\\Photos\\shoot\\Selecta_selection')
})

test('export and session texts name the new export folder only', () => {
  const all = JSON.stringify(TEXTS)
  assert.ok(TEXTS.export.destinationNote.includes('Selecta_selection'))
  assert.ok(!all.includes('selezione'))
})
