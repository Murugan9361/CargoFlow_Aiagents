import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { applyEvent, type RunSnapshot, type StageView } from '../api/research'
import { clearSession, setSession } from '../auth/session'
import { Research } from '../pages/Research'

const NAMES = ['User query', 'Discover', 'Verify', 'Review', 'Outreach']
const stage = (key: StageView['key'], name: string, state: StageView['state'], counts: Record<string, number>) => ({ key, name, state, counts })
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
    expect(await screen.findByText(/3 found/)).toBeTruthy()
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
})
