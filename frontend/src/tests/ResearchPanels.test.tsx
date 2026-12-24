/**
 * One broken panel of the Research page shows its own card and "Try again". The other panels, the tab bar and
 * the chat keep working. Each panel is made to throw here, one at a time, from inside the real page.
 */
import { cleanup, fireEvent, screen, within } from '@testing-library/react'
import type { ComponentType } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  batch,
  CHAT,
  gate,
  mount,
  ready,
  refresh,
  RUN,
  settle,
  snapshot,
  startServer,
  stopServer,
  totals,
  type Server,
} from './researchHarness'

/** The panels that are told to throw, by name. */
const crash = vi.hoisted(() => ({ on: new Set<string>() }))

/** The real panel, unless it is told to throw. It is rendered as a component, as the page renders it. */
async function wrapped(original: () => Promise<unknown>, name: string, key: string) {
  const [module, React] = await Promise.all([original() as Promise<Record<string, unknown>>, import('react')])
  const Real = module[name] as ComponentType<Record<string, unknown>>
  const Wrapper = (props: Record<string, unknown>) => {
    if (crash.on.has(key)) throw new Error(`${key} broke`)
    return React.createElement(Real, props)
  }
  return { ...module, [name]: Wrapper }
}

vi.mock('../research/RunHeader', (orig) => wrapped(orig, 'RunHeader', 'request'))
vi.mock('../research/RunSteps', (orig) => wrapped(orig, 'RunSteps', 'stages'))
vi.mock('../research/Funnel', (orig) => wrapped(orig, 'Funnel', 'funnel'))
vi.mock('../research/Batches', (orig) => wrapped(orig, 'Batches', 'batches'))
vi.mock('../research/ResearchOutput', (orig) => wrapped(orig, 'ResearchOutput', 'results'))
vi.mock('../research/ResearchChat', (orig) => wrapped(orig, 'ResearchChat', 'chat'))
vi.mock('../research/SavedSearches', (orig) => wrapped(orig, 'SavedSearches', 'history'))
vi.mock('../research/BlockedCountries', (orig) => wrapped(orig, 'BlockedCountries', 'blocked'))

let server: Server
beforeEach(() => {
  crash.on.clear()
  server = startServer()
  vi.spyOn(console, 'error').mockImplementation(() => {})
  sessionStorage.setItem(CHAT, 's1')
  const batches = [batch(1), batch(2, { state: 'collecting', rows: 3 })]
  server.snaps[7] = snapshot({
    batches,
    gate: gate({ batches }),
    funnel: {
      discovered: 12,
      dropped_discover: 2,
      dropped_verify: 5,
      dropped_review: 1,
      confirmed: 5,
      saved: 4,
      undecided: 4,
      summary: '12 found · 10 checked · 5 confirmed · 4 saved',
      drops: [],
      breakdown: [],
    },
  })
  server.history = { searches: [{ ...RUN, results: 4 }], totals: { ...totals, searches: 1 } }
})
afterEach(() => {
  cleanup()
  stopServer()
  vi.restoreAllMocks()
})

const nav = () => within(screen.getByRole('navigation', { name: 'Research Agent views' }))
const card = (label: string) => screen.queryByText(`${label} could not be shown`)

/** What each panel puts on the page, so a test can tell it is working. */
const WORKING: Record<string, () => unknown> = {
  request: () => screen.queryByRole('heading', { level: 2, name: /Hospitals in Adyar, Chennai/ }),
  stages: () => screen.queryByRole('region', { name: 'Research progress' }),
  funnel: () => screen.queryByRole('button', { name: /12 found · 10 checked/ }),
  batches: () => screen.queryByRole('region', { name: 'Batches' }),
  results: () => document.getElementById('module-dashboard'),
  chat: () => screen.queryByRole('button', { name: 'New chat' }),
}
const LABELS: Record<string, string> = {
  request: 'The request',
  stages: 'The stage cards',
  funnel: 'The funnel',
  batches: 'The batches',
  results: 'The results',
  chat: 'The chat',
}

describe('a panel on the Chat tab throws', () => {
  it.each(Object.keys(LABELS))('%s: its own card shows, every other panel and the tab bar keep working', async (name) => {
    crash.on.add(name)
    mount()
    await ready()
    expect(card(LABELS[name]!)).toBeTruthy()
    expect(screen.getAllByRole('button', { name: 'Try again' })).toHaveLength(1)
    for (const [other, working] of Object.entries(WORKING)) {
      if (other !== name) expect(working(), `${other} should still work`).toBeTruthy()
    }
    expect(nav().getByRole('button', { name: 'Search History' })).toBeTruthy()
    expect(card('This page')).toBeNull() // the last resort was not needed
  })

  it('Try again brings the panel back when the fault has gone', async () => {
    crash.on.add('batches')
    mount()
    await ready()
    expect(card('The batches')).toBeTruthy()
    crash.on.clear()
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await settle()
    expect(card('The batches')).toBeNull()
    expect(WORKING.batches!()).toBeTruthy()
  })

  it('clears by itself when another run is shown', async () => {
    crash.on.add('results')
    const { client } = mount()
    await ready()
    expect(card('The results')).toBeTruthy()
    crash.on.clear()
    server.runs.s1 = [{ ...RUN, id: 8 }]
    server.snaps[8] = snapshot({ run_id: 8 })
    await refresh(client)
    expect(card('The results')).toBeNull()
    expect(WORKING.results!()).toBeTruthy()
  })

  it('clears by itself when the tab changes and the user comes back', async () => {
    crash.on.add('results')
    mount()
    await ready()
    expect(card('The results')).toBeTruthy()
    crash.on.clear()
    fireEvent.click(nav().getByRole('button', { name: 'Dashboard' }))
    await settle()
    fireEvent.click(nav().getByRole('button', { name: 'Chat' }))
    await settle()
    expect(card('The results')).toBeNull()
    expect(WORKING.results!()).toBeTruthy()
  })

  it('clears by itself when the stage changes', async () => {
    crash.on.add('results')
    mount()
    await ready()
    expect(card('The results')).toBeTruthy()
    crash.on.clear()
    fireEvent.click(document.getElementById('tab-verify')!)
    await settle()
    expect(card('The results')).toBeNull()
  })
})

describe('a panel on another tab throws', () => {
  it('Search History: its own card, the tab bar and the chat stay', async () => {
    crash.on.add('history')
    mount('history')
    await ready()
    expect(card('Search History')).toBeTruthy()
    expect(WORKING.chat!()).toBeTruthy()
    fireEvent.click(nav().getByRole('button', { name: 'Chat' }))
    await settle()
    expect(WORKING.stages!()).toBeTruthy()
  })

  it('Dashboard: Blocked countries shows its card and the search totals still show', async () => {
    crash.on.add('blocked')
    mount('dashboard')
    await ready()
    expect(card('Blocked countries')).toBeTruthy()
    expect(screen.getByRole('region', { name: 'Dashboard' })).toBeTruthy()
    expect(WORKING.chat!()).toBeTruthy()
  })
})

describe('the last resort', () => {
  it('stays for a fault that no panel owns: the page boundary is not used for a panel', async () => {
    crash.on.add('results')
    crash.on.add('stages')
    mount()
    await ready()
    expect(card('The results')).toBeTruthy()
    expect(card('The stage cards')).toBeTruthy()
    expect(card('This page')).toBeNull()
  })
})
