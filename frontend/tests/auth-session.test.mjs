import test from 'node:test'
import assert from 'node:assert/strict'

import { clearTokens, getAccessToken, setAccessToken } from '../src/lib/tokens.js'

test('clearing tokens removes stale browser credentials', (t) => {
  const previousLocalStorage = globalThis.localStorage
  const previousDocument = globalThis.document
  const removedKeys = []
  let cookieWrite = ''
  globalThis.localStorage = { removeItem: (key) => removedKeys.push(key) }
  globalThis.document = {
    set cookie(value) {
      cookieWrite = value
    },
  }
  t.after(() => {
    if (previousLocalStorage === undefined) delete globalThis.localStorage
    else globalThis.localStorage = previousLocalStorage
    if (previousDocument === undefined) delete globalThis.document
    else globalThis.document = previousDocument
  })

  setAccessToken('expired-access-token')
  clearTokens()

  assert.equal(getAccessToken(), null)
  assert.deepEqual(removedKeys, ['hertex.auth', 'hertex.access', 'hertex.refresh'])
  assert.match(cookieWrite, /^hertex_csrf=; Max-Age=0;/)
})
