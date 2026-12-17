import { describe, expect, it } from 'vitest'
import type { Lead, ScoreBreakdownData } from '../api/types'
import { filterLeads, NO_FILTERS, paginate, sortLeads, UNASSIGNED } from '../lib/leads'
import { buildLeads } from '../mocks/leads'

const base = buildLeads()[0]
const score = (business_type: number, rest: number): ScoreBreakdownData => ({
  business_type,
  contact_role: rest,
  size: 0,
  pain: 0,
  timeline: 0,
  budget_fit: 0,
})
const lead = (id: string, over: Partial<Lead>): Lead => ({ ...base, id, ...over })

const leads: Lead[] = [
  lead('a', {
    company: 'Vaigai Freight Forwarders',
    type: 'Freight forwarder',
    city: 'Chennai',
    language: 'Tamil',
    stage: 'qualified',
    owner: 'Karthik',
    contact: { ...base.contact, name: 'முருகன்' },
    score: { ...score(20, 20), size: 15, pain: 15, timeline: 10 },
  }),
  lead('b', {
    company: 'Pearl Coast CHA',
    type: 'CHA',
    city: 'Tuticorin',
    language: 'English',
    stage: 'nurture',
    owner: null,
    contact: { ...base.contact, name: 'Selvi Raman' },
    score: score(20, 20),
  }),
  lead('c', {
    company: 'Harbourline NVOCC',
    type: 'NVOCC',
    city: 'Mumbai',
    language: 'English',
    stage: 'long_nurture',
    owner: 'Divya',
    contact: { ...base.contact, name: 'Arun Kumar' },
    score: score(10, 10),
  }),
  lead('d', {
    company: 'Sahyadri 3PL',
    type: '3PL',
    city: 'Nhava Sheva',
    language: 'Tamil',
    stage: 'research',
    owner: null,
    contact: { ...base.contact, name: 'Meena' },
    score: null,
  }),
]

const ids = (over: Partial<typeof NO_FILTERS>) =>
  filterLeads(leads, { ...NO_FILTERS, ...over }).map((l) => l.id)

describe('filterLeads', () => {
  it('returns everything with no filters', () => expect(ids({})).toEqual(['a', 'b', 'c', 'd']))
  it('searches company, ignoring case', () => expect(ids({ search: 'pearl' })).toEqual(['b']))
  it('searches contact name in Tamil script', () => expect(ids({ search: 'முருகன்' })).toEqual(['a']))
  it('searches city', () => expect(ids({ search: 'nhava' })).toEqual(['d']))
  it('trims the query', () => expect(ids({ search: '  arun ' })).toEqual(['c']))
  it('filters by stage', () => expect(ids({ stage: 'nurture' })).toEqual(['b']))
  it.each([
    ['qualified', ['a']],
    ['nurture', ['b']],
    ['long_nurture', ['c']],
    ['unscored', ['d']],
  ])('filters by score band %s', (band, expected) => expect(ids({ band })).toEqual(expected))
  it('filters by city', () => expect(ids({ city: 'Mumbai' })).toEqual(['c']))
  it('filters by owner', () => expect(ids({ owner: 'Karthik' })).toEqual(['a']))
  it('filters unassigned leads', () => expect(ids({ owner: UNASSIGNED })).toEqual(['b', 'd']))
  it('filters by language', () => expect(ids({ language: 'Tamil' })).toEqual(['a', 'd']))
  it('combines filters with AND', () => expect(ids({ language: 'Tamil', owner: UNASSIGNED })).toEqual(['d']))
  it('can match nothing', () => expect(ids({ city: 'Mumbai', language: 'Tamil' })).toEqual([]))
})

describe('sortLeads', () => {
  const order = (...args: Parameters<typeof sortLeads>) => sortLeads(...args).map((l) => l.id)
  it('sorts by score with unscored last, ascending', () =>
    expect(order(leads, 'score', 'asc')).toEqual(['c', 'b', 'a', 'd']))
  it('sorts by score with unscored last, descending', () =>
    expect(order(leads, 'score', 'desc')).toEqual(['a', 'b', 'c', 'd']))
  it('sorts stage in pipeline order, not alphabetically', () =>
    expect(order(leads, 'stage', 'asc')).toEqual(['d', 'a', 'b', 'c']))
  it('keeps unassigned owners last', () =>
    expect(order(leads, 'owner', 'desc').slice(0, 2)).toEqual(['a', 'c']))
  it('does not mutate the input', () => {
    sortLeads(leads, 'company', 'asc')
    expect(leads.map((l) => l.id)).toEqual(['a', 'b', 'c', 'd'])
  })
})

describe('paginate', () => {
  const items = Array.from({ length: 23 }, (_, i) => i)
  it('slices a full page', () => expect(paginate(items, 2, 10).items).toEqual(items.slice(10, 20)))
  it('returns the short last page', () => expect(paginate(items, 3, 10).items).toEqual([20, 21, 22]))
  it('clamps a page that is too high', () => expect(paginate(items, 99, 10).page).toBe(3))
  it.each([0, -4, NaN])('clamps page %s to 1', (p) => expect(paginate(items, p, 10).page).toBe(1))
  it('has one page when there is nothing', () =>
    expect(paginate([], 1, 10)).toEqual({ items: [], page: 1, pages: 1 }))
})
