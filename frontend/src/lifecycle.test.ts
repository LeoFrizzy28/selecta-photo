import assert from 'node:assert/strict'
import { test } from 'node:test'
import { describeBusy, newPageId, PAGE_ID } from './lifecycle.ts'

test('page id matches the format accepted by the server', () => {
  for (let i = 0; i < 20; i++) assert.match(newPageId(), PAGE_ID)
  assert.notEqual(newPageId(), newPageId())
})

test('busy activities are described in English, without duplicates', () => {
  assert.equal(describeBusy(['import']), 'import and analysis')
  assert.equal(describeBusy(['evaluation', 'export']), 'AI evaluation, export')
  assert.equal(describeBusy(['unknown', 'other']), 'a background task')
})
