import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { applyEvent, type RunSnapshot, type StageView } from '../api/research'
import { clearSession, setSession } from '../auth/session'
import { Research } from '../pages/Research'

const NAMES = ['User query', 'Discover', 'Verify', 'Review', 'Outreach']
const stage = (key: StageView['key'], name: string, state: StageView['state'], counts: Record<string, number>, extra: Partial<StageView> = {}): StageView => ({ key, name, state, counts, ...extra })
const snapshot = (over: Partial<RunSnapshot> = {}): RunSnapshot => ({
  run_id: 7,
  session_id: 's1',
  status: 'running',
  stage: 'discover',
  alert: null,
  query: { organisation_type: 'colleges', place: 'Adyar', city: 'Chennai', count: 10 },
  started_at: '2026-12-22T05:00:00Z',
  stages: [
    stage('query', 'User query', 'done', { requested: 10 }),
    stage('discover', 'Discover', 'running', { found: 3 }),
    stage('verify', 'Verify', 'pending', { with_contact: 0, verified: 0 }),
    stage('review', 'Review', 'pending', { duplicates_removed: 0, ready: 0 }),
    stage('outreach', 'Outreach', 'pending', { approved: 0, sent: 0 }),
  ],
  counts: { organisations: 3, with_contact: 0, verified: 0, duplicates_removed: 0, approved: 0, sent: 0 },
  rows: [],
  finished: false,
  summary: null,
  ...over,
})
const run = {
  id: 7,
  status: 'running',
  alert: null,
  stage: 'discover',
  query: { what: 'colleges', city: 'Chennai', area: 'Adyar', limit: 10 },
  started_at: '2026-12-22T05:00:00Z',
  finished_at: null,
}

let runs: Record<string, unknown[]>
let snap: RunSnapshot

beforeEach(() => {
  runs = { s1: [run] }
  snap = snapshot()
  vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
    const url = new URL(input, 'http://localhost')
    const path = url.pathname.replace('/api/research', '')
    if (init?.method === 'POST') return Response.json({ id: 's1' }, { status: 201 })
    if (path.startsWith('/chat/sessions/')) return Response.json({ id: 's1', messages: [] })
    if (path === '/history') return Response.json({ searches: [], totals: {} })
    if (path === '/mode') return Response.json({ mode: 'web', missing: [] })
    if (path === '/runs') return Response.json(runs[url.searchParams.get('session') ?? ''] ?? [])
    if (path === '/runs/7') return Response.json(snap)
    if (path === '/results') return Response.json({ items: [], total: 0, page: 1, page_size: 100, approved_unsent: [] })
    if (path === '/runs/7/report') return Response.json({ recorded: true, found: [], known: [] })
    return Response.json([])
  })
  setSession({ mode: 'gateway', token: 'test', email: 'test@example.test' })
})
afterEach(() => {
  cleanup()
  clearSession()
  sessionStorage.clear()
  vi.unstubAllGlobals()
})

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Research initialView="chat" />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
const cards = async () => {
  const panel = await screen.findByRole('region', { name: 'Research progress' })
  return [...panel.querySelectorAll('[role=tab]')].map((tab) => ({
    name: tab.querySelector('b')!.textContent,
    state: tab.querySelector('small')!.textContent,
  }))
}

describe('the five stages on the left', () => {
  it('are exactly User query, Discover, Verify, Review, Outreach, all pending before any chat', async () => {
    show()
    await waitFor(async () => expect((await cards()).map((c) => c.name)).toEqual(NAMES))
    expect((await cards()).every((c) => c.state.startsWith('Pending'))).toBe(true)
    expect(screen.getAllByText(/Ask in the chat/).length).toBeGreaterThan(0)
  })

  it('show the query in the header, with stage 1 done, once the chat has started a run', async () => {
    sessionStorage.setItem('cargoflow.chat.research', 's1')
    show()
    expect(await screen.findByRole('heading', { level: 2, name: /Colleges in Adyar, Chennai/ })).toBeTruthy()
    await waitFor(async () => expect((await cards()).map((c) => c.state)).toEqual([
      expect.stringContaining('Done'), expect.stringContaining('Running'), expect.stringContaining('Pending'),
      expect.stringContaining('Pending'), expect.stringContaining('Pending'),
    ]))
    expect((await screen.findAllByText(/10 requested/)).length).toBeGreaterThan(0)
    expect(await screen.findByText(/3 candidates/)).toBeTruthy()
  })

  it('follow the chat session: another session shows no run', async () => {
    runs = { s1: [run], s2: [] }
    sessionStorage.setItem('cargoflow.chat.research', 's2')
    show()
    await waitFor(async () => expect((await cards()).every((c) => c.state.startsWith('Pending'))).toBe(true))
    expect(screen.queryByRole('heading', { level: 2, name: /Colleges/ })).toBeNull()
  })

  it('go back to pending when New chat is pressed', async () => {
    sessionStorage.setItem('cargoflow.chat.research', 's1')
    show()
    await screen.findByRole('heading', { level: 2, name: /Colleges in Adyar/ })
    fireEvent.click(await screen.findByRole('button', { name: 'New chat' }))
    await waitFor(async () => expect((await cards()).every((c) => c.state.startsWith('Pending'))).toBe(true))
    expect(screen.queryByRole('heading', { level: 2, name: /Colleges/ })).toBeNull()
    expect(sessionStorage.getItem('cargoflow.chat.research')).toBeNull()
  })

  it('restore the same state after a reload, from the server', async () => {
    snap = snapshot({
      status: 'completed',
      finished: true,
      stages: snapshot().stages.map((s) => (['query', 'discover', 'verify', 'review'].includes(s.key) ? { ...s, state: 'done' as const } : s)),
    })
    runs = { s1: [{ ...run, status: 'completed', stage: 'prepare' }] }
    sessionStorage.setItem('cargoflow.chat.research', 's1')
    show()
    await waitFor(async () =>
      expect((await cards()).map((c) => c.state.split(' ')[0])).toEqual(['Done', 'Done', 'Done', 'Done', 'Pending']),
    )
    const panel = screen.getByRole('region', { name: 'Research progress' })
    expect(within(panel).getAllByRole('tab')).toHaveLength(5)
  })
})

describe('events move the stages with no refresh', () => {
  it('applies each typed event to the snapshot', () => {
    let s = snapshot({ stages: snapshot().stages.map((x) => ({ ...x, state: 'pending' as const })), rows: [] })
    s = applyEvent(s, 'stage.started', { run_id: 7, stage: 'discover' })
    expect(s.stages[1]!.state).toBe('running')
    s = applyEvent(s, 'stage.progress', { run_id: 7, stage: 'discover', counts: { found: 4 } })
    expect(s.stages[1]!.counts).toEqual({ found: 4 })
    const row = { id: 1, name: 'A College', city: 'Chennai', verified: false, review_status: null }
    s = applyEvent(s, 'row.added', { run_id: 7, row })
    s = applyEvent(s, 'row.added', { run_id: 7, row }) // a replay after reconnecting changes nothing
    expect(s.rows).toEqual([row])
    s = applyEvent(s, 'row.updated', { run_id: 7, row: { ...row, verified: true } })
    expect(s.rows[0]!.verified).toBe(true)
    s = applyEvent(s, 'stage.done', { run_id: 7, stage: 'discover', counts: { found: 4 } })
    expect(s.stages[1]!.state).toBe('done')
    s = applyEvent(s, 'stage.failed', { run_id: 7, stage: 'verify', reason: 'Site down.' })
    expect(s.stages[2]!.state).toBe('failed')
    expect(s.alert).toBe('Site down.')
    s = applyEvent(s, 'run.finished', { run_id: 7, status: 'failed', summary: 'x', counts: s.counts })
    expect(s.finished && s.status === 'failed').toBe(true)
  })

  it('ignores an event for another run', () => {
    const s = snapshot()
    expect(applyEvent(s, 'stage.done', { run_id: 99, stage: 'discover' })).toBe(s)
  })

  it('moves to waiting for approval when the server says so', () => {
    const waiting = {
      state: 'awaiting_approval' as const, label: 'Waiting for your approval', note: null, ready: 4, ready_ids: [1, 2, 3, 4],
      emails: 3, phones: 4, sent: 0, queued_unpublished: 0, approved_by: null, approved_at: null, sent_at: null, open: true,
    }
    const s = applyEvent(snapshot(), 'gate.updated', { run_id: 7, gate: waiting })
    expect(s.gate?.state).toBe('awaiting_approval')
    expect(s.gate?.ready).toBe(4)
  })
})

describe('honest stages and the funnel', () => {
  const empty = () =>
    snapshot({
      status: 'completed',
      finished: true,
      alert: null,
      stages: [
        stage('query', 'User query', 'done', { requested: 10 }),
        stage('discover', 'Discover', 'done', { found: 20, checked: 11, seconds: 22, sources_ok: 3, sources_total: 6 }),
        stage('verify', 'Verify', 'done', { checked: 11, passed: 0, with_contact: 0, verified: 0 }, { tone: 'amber', note: 'Done · 0 passed. 8 its website never mentions IT companies.' }),
        stage('review', 'Review', 'skipped', { duplicates_removed: 0, ready: 0, in: 0 }, { tone: 'grey', note: 'Skipped: nothing received from Verify.' }),
        stage('outreach', 'Outreach', 'pending', { approved: 0, sent: 0 }),
      ],
      funnel: {
        discovered: 20, dropped_discover: 9, dropped_verify: 11, dropped_review: 0, confirmed: 0, saved: 0, undecided: 0,
        drops: [
          { stage: 'discover', reason: "not an organisation's own website (directory, news, social or article)", n: 9 },
          { stage: 'verify', reason: "its website never mentions IT companies", n: 8 },
          { stage: 'verify', reason: 'website could not be opened (website returned 403)', n: 3 },
        ],
        // The one line and the stage-by-stage breakdown are the server's, worked out from the same counts.
        summary: '20 found · 11 checked · 0 confirmed · 0 saved',
        breakdown: [
          { stage: 'discover', label: 'Left out at Discover', n: 9, reasons: [{ reason: "not an organisation's own website (directory, news, social or article)", n: 9 }] },
          {
            stage: 'verify', label: 'Dropped at Verify', n: 11,
            reasons: [
              { reason: 'its website never mentions IT companies', n: 8 },
              { reason: 'website could not be opened (website returned 403)', n: 3 },
            ],
          },
        ],
      },
      counts: { organisations: 0, with_contact: 0, verified: 0, duplicates_removed: 0, approved: 0, sent: 0 },
    })

  it('shows an amber "Done · 0 passed" and a grey Skipped, never a green Done for an empty result', async () => {
    sessionStorage.setItem('cargoflow.chat.research', 's1')
    snap = empty()
    show()
    await waitFor(async () => expect((await cards()).map((c) => c.state)).toEqual([
      expect.stringContaining('Done'), expect.stringContaining('Done'), expect.stringContaining('Done · 0 passed'),
      expect.stringContaining('Skipped'), expect.stringContaining('Pending'),
    ]))
    const panel = await screen.findByRole('region', { name: 'Research progress' })
    expect(panel.querySelector('#tab-verify')!.className).toContain('runstep-amber')
    expect(panel.querySelector('#tab-review')!.className).toContain('runstep-skipped')
    expect(within(panel).getByText(/Skipped: nothing received from Verify/)).toBeTruthy()
  })

  it('never says "Found 20 of 10": the target is requested, the rest are candidates', async () => {
    sessionStorage.setItem('cargoflow.chat.research', 's1')
    snap = empty()
    show()
    expect(await screen.findByText(/20 candidates/)).toBeTruthy()
    expect(screen.queryByText(/20 of 10/)).toBeNull()
    expect((await screen.findAllByText(/10 requested · 11 candidates checked/)).length).toBeGreaterThan(0)
  })

  it('shows one closed funnel line that opens to drop reasons which add up and can be opened', async () => {
    sessionStorage.setItem('cargoflow.chat.research', 's1')
    snap = empty()
    show()
    const line = await screen.findByLabelText('What became of every website found')
    // Closed: the server's one line, and no reason on show.
    const toggle = within(line).getByRole('button', { name: /20 found · 11 checked · 0 confirmed · 0 saved/ })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(within(line).queryByRole('button', { name: /not an organisation's own website/ })).toBeNull()
    // Opened: every stage with its count, and every reason with its count. The reasons add up to the stage.
    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(line.textContent).toContain('Left out at Discover 9')
    expect(line.textContent).toContain('Dropped at Verify 11')
    expect(within(line).getByRole('button', { name: /its website never mentions IT companies 8/ })).toBeTruthy()
    expect(within(line).getByRole('button', { name: /website could not be opened .* 3/ })).toBeTruthy()
    fireEvent.click(within(line).getByRole('button', { name: /not an organisation's own website .* 9/ }))
    expect(await within(line).findByLabelText(/Websites: not an organisation's own website/)).toBeTruthy()
  })

  it('has no banner about a source that did not answer', async () => {
    sessionStorage.setItem('cargoflow.chat.research', 's1')
    runs = { s1: [{ ...run, status: 'completed', alert: 'Web search was unavailable: x.' }] }
    snap = empty()
    show()
    await screen.findByLabelText('What became of every website found')
    expect(screen.queryByText(/was unavailable/)).toBeNull()
  })
})
