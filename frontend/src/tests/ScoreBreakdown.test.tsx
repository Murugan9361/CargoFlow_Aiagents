import { cleanup, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it } from 'vitest'
import { FACTORS, type ScoreBreakdownData } from '../api/types'
import { ScoreBreakdown } from '../components/ScoreBreakdown'
import { bandFor, totalScore } from '../lib/score'

afterEach(cleanup)

const make = (values: number[]) =>
  Object.fromEntries(FACTORS.map((f, i) => [f.id, values[i]])) as unknown as ScoreBreakdownData

describe('score bands', () => {
  it.each([
    [[0, 0, 0, 0, 0, 0], 0, 'long_nurture'],
    [[20, 19, 0, 0, 0, 0], 39, 'long_nurture'],
    [[20, 20, 0, 0, 0, 0], 40, 'nurture'],
    [[20, 20, 15, 14, 0, 0], 69, 'nurture'],
    [[20, 20, 15, 15, 0, 0], 70, 'qualified'],
    [[20, 20, 15, 15, 15, 15], 100, 'qualified'],
  ])('%j totals %i and is %s', (values, total, band) => {
    expect(totalScore(make(values))).toBe(total)
    expect(bandFor(make(values))).toBe(band)
  })

  it('treats a missing score as unscored', () => {
    expect(bandFor(null)).toBe('unscored')
  })

  it('has six factors that add up to 100', () => {
    expect(FACTORS).toHaveLength(6)
    expect(FACTORS.reduce((sum, f) => sum + f.max, 0)).toBe(100)
  })
})

describe('<ScoreBreakdown>', () => {
  it('shows the total, the band and one bar per factor', () => {
    render(<ScoreBreakdown score={make([18, 16, 12, 11, 9, 8])} />)
    expect(screen.getByTestId('score-total').textContent).toBe('74')
    expect(screen.getByText('Qualified (70+)')).toBeTruthy()
    const bars = screen.getAllByRole('progressbar')
    expect(bars.map((b) => b.getAttribute('aria-valuenow'))).toEqual(['18', '16', '12', '11', '9', '8'])
    expect(bars.map((b) => b.getAttribute('aria-valuemax'))).toEqual(['20', '20', '15', '15', '15', '15'])
  })

  it('sizes each bar against that factor’s own maximum', () => {
    render(<ScoreBreakdown score={make([10, 20, 15, 0, 3, 15])} />)
    const widths = screen.getAllByRole('progressbar').map((b) => b.querySelector('i')!.style.width)
    expect(widths).toEqual(['50%', '100%', '100%', '0%', '20%', '100%'])
  })

  it('shows an empty state for an unscored lead', () => {
    render(<ScoreBreakdown score={null} />)
    expect(screen.getByText(/has not been scored yet/)).toBeTruthy()
    expect(screen.queryByRole('progressbar')).toBeNull()
  })
})
