import assert from 'node:assert/strict'
import { test } from 'node:test'
import type { LauncherAction, LauncherStatus } from './api.ts'
import { codeParts, LauncherOffer } from './launcher.ts'
import { TEXTS } from './texts.ts'

const unasked: LauncherStatus = { supported: true, state: 'unasked' }

test('the prompt is shown only once, and only when supported and unasked', () => {
  const offer = new LauncherOffer()
  assert.equal(offer.shouldShow(null), false)
  assert.equal(offer.shouldShow(undefined), false)
  assert.equal(offer.shouldShow({ supported: false, state: 'unasked' }), false)
  assert.equal(offer.shouldShow({ supported: true, state: 'declined' }), false)
  assert.equal(offer.shouldShow({ supported: true, state: 'accepted' }), false)
  assert.equal(offer.shouldShow(unasked), true)
  assert.equal(offer.shouldShow(unasked), false) // second check in the same page: not again
})

test('the two buttons call the endpoint with install and decline', async () => {
  const offer = new LauncherOffer()
  const sent: LauncherAction[] = []
  const send = async (action: LauncherAction) => {
    sent.push(action)
    return { launcher: { supported: true, state: action === 'install' ? 'accepted' : 'declined' } as LauncherStatus }
  }
  assert.deepEqual(await offer.answer('add', send), { supported: true, state: 'accepted' })
  assert.deepEqual(await offer.answer('later', send), { supported: true, state: 'declined' })
  assert.deepEqual(sent, ['install', 'decline'])
})

test('a declined answer means the prompt never comes back', async () => {
  const offer = new LauncherOffer()
  const state = await offer.answer('later', async () => ({ launcher: { supported: true, state: 'declined' } }))
  assert.equal(new LauncherOffer().shouldShow(state), false)
})

test('prompt texts are in English and the command is shown as code', () => {
  const T = TEXTS.app
  assert.equal(T.launcherTitle, 'Add Selecta to your applications menu?')
  assert.equal(T.launcherAdd, 'Add to menu')
  assert.equal(T.launcherLater, 'Not now')
  const parts = codeParts(T.launcherBody)
  assert.deepEqual(
    parts.filter((p) => p.code).map((p) => p.text),
    ['selecta --uninstall-launcher'],
  )
  assert.ok(parts[0].text.startsWith('Selecta opens in your browser.'))
  assert.ok(T.launcherBody.includes('~/.local/share/applications'))
})
