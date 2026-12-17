/// <reference types="vite/client" />
import { describe, expect, it } from 'vitest'
import { formatIST, istGreeting } from '../lib/time'
import { buildLeads } from '../mocks/leads'

describe('IST timestamps', () => {
  it('converts UTC to Asia/Kolkata', () => {
    expect(formatIST('2026-12-16T11:30:00Z')).toMatch(/^16 Dec 2026.*5:00\s?pm IST$/i)
  })
  it('rolls the date over at IST midnight', () => {
    expect(formatIST('2026-12-31T18:45:00Z')).toMatch(/^1 Jan 2027.*12:15\s?am IST$/i)
  })
  it('greets by the hour in India', () => {
    expect(istGreeting(new Date('2026-12-16T03:00:00Z'))).toBe('Good morning')
    expect(istGreeting(new Date('2026-12-16T14:00:00Z'))).toBe('Good evening')
  })
})

describe('project rules', () => {
  const files = import.meta.glob('../**/*.{ts,tsx,css}', {
    query: '?raw',
    import: 'default',
    eager: true,
  }) as Record<string, string>
  const checked = Object.entries(files).filter(([path]) => !/\/(design|tests)\/|schema\.d\.ts$/.test(path))

  it('finds the source files', () => expect(checked.length).toBeGreaterThan(20))

  it.each(checked)('%s has no hard-coded colours', (_path, source) => {
    expect(source.match(/#[0-9a-f]{3,8}\b|\b(rgba?|hsla?)\(/gi)).toBeNull()
  })

  it.each(checked)('%s has no hard-coded pixel sizes', (_path, source) => {
    // Media queries cannot read CSS variables, so their breakpoints are exempt.
    expect(source.replace(/@media[^{]*/g, '').match(/\b\d+(\.\d+)?px\b/g)).toBeNull()
  })

  it('mock conversations never contain a price', () => {
    const text = buildLeads()
      .flatMap((l) => Object.values(l.conversations).flat())
      .map((m) => m.text)
      .join('\n')
    expect(text).not.toMatch(/₹|\bRs\.?\s?\d|\bINR\b/)
  })
})
