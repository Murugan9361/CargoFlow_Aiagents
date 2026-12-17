import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { ResearchFilters } from '../api/research'
import { istDay, shiftDay } from '../lib/time'
import { mockResearch } from '../mocks/research'
import { ResearchFilterBar, ResearchStats } from '../pages/Research'

afterEach(cleanup)

describe('Research stat cards', () => {
  const stats = { companies_found: 428, leads_enriched: 311, verified_contacts: 339, duplicates_removed: 57 }

  it.each([
    ['Companies found', '428'],
    ['Leads enriched', '311'],
    ['Verified contacts', '339'],
    ['Duplicates removed', '57'],
  ])('shows %s', (label, value) => {
    render(<ResearchStats stats={stats} />)
    expect(screen.getByText(label).parentElement?.querySelector('b')?.textContent).toBe(value)
  })

  it('shows the enriched share', () => {
    render(<ResearchStats stats={stats} />)
    expect(screen.getByText('73% of companies found')).toBeTruthy()
  })

  it('does not divide by zero when nothing was found', () => {
    render(<ResearchStats stats={{ ...stats, companies_found: 0, leads_enriched: 0 }} />)
    expect(screen.getByText('0% of companies found')).toBeTruthy()
  })
})

describe('Research filters', () => {
  const value: ResearchFilters = { from: '2026-12-11', to: '2026-12-17', city: '' }

  it('offers all cities and the four ports', () => {
    render(<ResearchFilterBar value={value} onChange={() => {}} />)
    expect(screen.getAllByRole('option').map((o) => o.textContent)).toEqual([
      'All cities',
      'Chennai',
      'Tuticorin',
      'Mumbai',
      'Nhava Sheva',
    ])
  })

  it.each([
    ['City', 'Tuticorin', { city: 'Tuticorin' }],
    ['From', '2026-12-14', { from: '2026-12-14' }],
    ['To', '2026-12-15', { to: '2026-12-15' }],
  ])('changing %s reports only that change', (label, input, patch) => {
    const onChange = vi.fn()
    render(<ResearchFilterBar value={value} onChange={onChange} />)
    fireEvent.change(screen.getByLabelText(label), { target: { value: input } })
    expect(onChange).toHaveBeenCalledWith({ ...value, ...patch })
  })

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
