import { afterEach, describe, expect, it, vi } from 'vitest'
import { uid } from '../lib/id'

afterEach(() => vi.unstubAllGlobals())

describe('uid', () => {
  it('still gives an id when the page is not a secure context (no crypto.randomUUID)', () => {
    vi.stubGlobal('crypto', { getRandomValues: (a: Uint8Array) => a.fill(7) })
    expect(uid()).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/)
  })
  it('works with no crypto at all', () => {
    vi.stubGlobal('crypto', undefined)
    expect(uid()).toHaveLength(36)
  })
  it('gives different ids', () => {
    expect(uid()).not.toBe(uid())
  })
})
