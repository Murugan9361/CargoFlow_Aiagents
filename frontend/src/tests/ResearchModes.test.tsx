import { describe, expect, it } from 'vitest'
import { safeLink } from '../components/Verification'

describe('source links', () => {
  it.each(['javascript:alert(1)', 'data:text/html,x', 'file:///etc/passwd', '', null, 'not a url'])(
    'never links %s',
    (address) => {
      expect(safeLink(address)).toBeNull()
    },
  )

  it('links an ordinary web address', () => {
    expect(safeLink('https://kaveri.example/a')).toBe('https://kaveri.example/a')
  })
})
