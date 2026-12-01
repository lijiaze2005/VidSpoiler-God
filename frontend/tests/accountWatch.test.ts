import assert from 'node:assert/strict'
import test from 'node:test'

import { shouldWatchAccount } from '../src/lib/account.ts'

test('does not poll account availability on the login screen', () => {
  assert.equal(
    shouldWatchAccount({
      logged_in: false,
      phone: '',
      expires_at: null,
      server_base_url: 'https://example.supabase.co',
      server_reachable: false,
    }),
    false,
  )
})

test('keeps checking after login so a ban is detected', () => {
  assert.equal(
    shouldWatchAccount({
      logged_in: true,
      phone: '13800000000',
      expires_at: null,
      server_base_url: 'https://example.supabase.co',
      server_reachable: true,
    }),
    true,
  )
})
