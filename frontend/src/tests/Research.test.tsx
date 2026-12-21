import { describe, expect, it } from 'vitest'
import { istDay, shiftDay } from '../lib/time'
import { mockResearch } from '../mocks/research'

describe('Research sample data', () => {
  const to = istDay(new Date())
  const week = { from: shiftDay(to, -6), to, city: '' }

  it('a week of mock data matches the reference screen', async () => {
    const data = await mockResearch.data(week)
    expect(data.stats).toMatchObject({ companies_found: 428, leads_enriched: 311, duplicates_removed: 57 })
    expect(data.byType.map((t) => t.business_type)).toContain('Courier')
  })

  it('the city filter narrows the stats and the table', async () => {
    const data = await mockResearch.data({ ...week, city: 'Tuticorin' })
    expect(data.stats.companies_found).toBeGreaterThan(0)
    expect(data.stats.companies_found).toBeLessThan(428)
    expect(data.recent.every((r) => r.city === 'Tuticorin')).toBe(true)
  })

  it('the date range narrows the chart', async () => {
    const data = await mockResearch.data({ ...week, from: shiftDay(to, -2) })
    expect(data.perDay.map((d) => d.date)).toEqual([shiftDay(to, -2), shiftDay(to, -1), to])
  })

  it('every result status appears', async () => {
    const all = new Set<string>()
    for (let back = 0; back < 7; back++) {
      const day = shiftDay(to, -back)
      ;(await mockResearch.data({ from: day, to: day, city: '' })).recent.forEach((r) => all.add(r.result))
    }
    expect([...all].sort()).toEqual(
      ['Duplicate', 'Enriched', 'No decision maker', 'No phone found', 'Out of profile'].sort(),
    )
  })
})
