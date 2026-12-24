/**
 * A stand-in for the gateway, for tests of the Research page. It answers what the page asks, from plain objects
 * the test changes between renders, and it can hold an answer back (loading) or fail it (an error), then let it
 * through again. Nothing here is shown to anyone: it only drives the page.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { vi } from 'vitest'
import type { Batch, GateView, ResultRow, RowView, RunSnapshot, StageView } from '../api/research'
import { clearSession, setSession } from '../auth/session'
import { queryDefaults } from '../api/retry'
import { Research } from '../pages/Research'
import { rootOptions } from '../rootOptions'

export const CHAT = 'cargoflow.chat.research'

type Json = Record<string, unknown>

export const stage = (
  key: StageView['key'],
  name: string,
  state: StageView['state'],
  counts: Record<string, number> = {},
  extra: Partial<StageView> = {},
): StageView => ({ key, name, state, counts, ...extra })

export const stages = (states: [StageView['state'], StageView['state'], StageView['state'], StageView['state'], StageView['state']]) => [
  stage('query', 'User query', states[0], { requested: 10 }),
  stage('discover', 'Discover', states[1], { found: 12, seconds: 4 }),
  stage('verify', 'Verify', states[2], { checked: 12, with_contact: 5, verified: 4 }),
  stage('review', 'Review', states[3], { ready: 4, duplicates_removed: 1 }),
  stage('outreach', 'Outreach', states[4], { approved: 0, sent: 0, ready: 4 }),
]

export const gate = (over: Partial<GateView> = {}): GateView => ({
  state: 'awaiting_approval',
  label: 'Waiting for your approval',
  note: null,
  ready: 4,
  ready_ids: [1, 2, 3, 4],
  emails: 4,
  phones: 3,
  sent: 0,
  queued_unpublished: 0,
  approved_by: null,
  approved_at: null,
  sent_at: null,
  open: true,
  ...over,
})

export const rowView = (n: number, over: Partial<RowView> = {}): RowView => ({
  id: n,
  number: n,
  name: `Organisation ${n}`,
  city: 'Chennai',
  verified: true,
  website: `https://org${n}.co.in/`,
  email: `info@org${n}.co.in`,
  phone: `+9144200${String(n).padStart(5, '0')}`,
  review_status: null,
  ...over,
})

export const resultRow = (n: number, over: Partial<ResultRow> = {}): ResultRow => ({
  id: n,
  company: `Organisation ${n}`,
  city: 'Chennai',
  business_type: 'hospitals',
  result: 'Enriched',
  found_at: '2026-12-22',
  website: `https://org${n}.co.in/`,
  email: `info@org${n}.co.in`,
  phone: `+9144200${String(n).padStart(5, '0')}`,
  verification: 'verified',
  review_status: null,
  handoff: null,
  ...over,
})

export const batch = (number: number, over: Partial<Batch> = {}): Batch => ({
  number,
  state: 'complete',
  rows: 10,
  size: 10,
  verified: 4,
  ready: 4,
  sent: 0,
  ...over,
})

export const RUN = {
  id: 7,
  status: 'completed',
  alert: null,
  stage: 'prepare',
  query: { what: 'hospitals', city: 'Chennai', area: 'Adyar', limit: 10 },
  started_at: '2026-12-22T05:00:00Z',
  finished_at: '2026-12-22T05:02:00Z',
}

/** A finished run waiting for the owner's approval: the usual state of a search. */
export const snapshot = (over: Partial<RunSnapshot> = {}): RunSnapshot => ({
  run_id: 7,
  session_id: 's1',
  status: 'completed',
  stage: 'prepare',
  alert: null,
  query: { organisation_type: 'hospitals', place: 'Adyar', city: 'Chennai', count: 10 },
  started_at: '2026-12-22T05:00:00Z',
  stages: stages(['done', 'done', 'done', 'done', 'waiting']),
  counts: { organisations: 4, with_contact: 4, verified: 4, duplicates_removed: 1, approved: 0, sent: 0 },
  rows: [1, 2, 3, 4].map((n) => rowView(n)),
  gate: gate(),
  finished: true,
  summary: 'Found 4 hospitals with a public email or phone.',
  ...over,
})

export const report = (over: Json = {}) => ({
  recorded: true,
  found: [
    { name: 'Organisation 1', source: 'osm', source_url: 'https://source.example/1', website: 'https://org1.co.in/', website_status: 'opened', outcome: 'saved' },
    { name: 'Organisation 2', source: 'osm', source_url: null, website: null, website_status: 'none', outcome: 'checked' },
  ],
  known: [],
  sources: [{ name: 'osm', state: 'answering', results: 2 }],
  ...over,
})

export const totals = { searches: 0, organisations: 0, verified: 0, partial: 0, unverified: 0, rejected: 0, approved: 0, sent: 0 }

export interface Server {
  /** The runs of each chat session, newest first. */
  runs: Record<string, unknown[]>
  snaps: Record<number, unknown>
  reports: Record<number, unknown>
  /** The saved rows of each run. */
  results: Record<number, unknown[]>
  gates: Record<number, unknown>
  history: { searches: unknown[]; totals: unknown }
  /** Requests whose path matches any of these answer 500. */
  fail: RegExp[]
  /** Requests whose path matches any of these are refused as "too many requests" (429), as the gateway does. */
  busy: RegExp[]
  /** What the live event stream of run 7 says, when a test pushes into it. Empty answer when null. */
  events: ReadableStream<Uint8Array> | null
  /** Requests whose path matches any of these wait, as if still loading, until `release()`. */
  hold: RegExp[]
  release: () => void
  calls: string[]
}

export function startServer(): Server {
  let release!: () => void
  let released = new Promise<void>((resolve) => (release = resolve))
  const server: Server = {
    runs: { s1: [RUN] },
    snaps: { 7: snapshot() },
    reports: { 7: report() },
    results: { 7: [1, 2, 3, 4].map((n) => resultRow(n)) },
    gates: { 7: gate() },
    history: { searches: [], totals },
    fail: [],
    busy: [],
    events: null,
    hold: [],
    release: () => {
      release()
      released = new Promise<void>((resolve) => (release = resolve))
    },
    calls: [],
  }
  vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
    const url = new URL(input, 'http://localhost')
    const path = url.pathname.replace('/api/research', '') + url.search
    server.calls.push(`${init?.method ?? 'GET'} ${path}`)
    if (server.hold.some((re) => re.test(path))) await released
    if (server.fail.some((re) => re.test(path))) return Response.json({ detail: 'gateway hiccup' }, { status: 500 })
    if (server.busy.some((re) => re.test(path))) {
      return Response.json({ detail: 'Too many requests' }, { status: 429, headers: { 'Retry-After': '60' } })
    }
    if (server.events && /\/runs\/\d+\/events$/.test(url.pathname)) {
      return new Response(server.events, { headers: { 'content-type': 'text/event-stream' } })
    }
    if (init?.method === 'POST') return Response.json({ id: 's1' }, { status: 201 })
    const bare = url.pathname.replace('/api/research', '')
    const id = Number(/^\/runs\/(\d+)/.exec(bare)?.[1])
    if (bare.startsWith('/chat/sessions/')) return Response.json({ id: 's1', messages: [] })
    if (bare === '/mode') return Response.json({ mode: 'web', missing: [] })
    if (bare === '/history') return Response.json(server.history)
    if (bare === '/runs') return Response.json(server.runs[url.searchParams.get('session') ?? ''] ?? [])
    if (bare === '/results') {
      const rows = server.results[Number(url.searchParams.get('run'))] ?? []
      return Response.json({ items: rows, total: rows.length, page: 1, page_size: 100, approved_unsent: [] })
    }
    if (/^\/runs\/\d+$/.test(bare)) return server.snaps[id] ? Response.json(server.snaps[id]) : Response.json({ detail: 'no such run' }, { status: 404 })
    if (/^\/runs\/\d+\/report$/.test(bare)) return Response.json(server.reports[id] ?? { recorded: false, found: [], known: [] })
    if (/^\/runs\/\d+\/gate$/.test(bare)) return Response.json(server.gates[id] ?? gate())
    if (/^\/runs\/\d+\/chat$/.test(bare)) return Response.json([])
    if (/^\/runs\/\d+\/progress$/.test(bare)) return Response.json({ succeeded: 0, failed: 0, pending: 0, duplicates: 0 })
    return Response.json([])
  })
  setSession({ mode: 'gateway', token: 'test-token', email: 'test@example.test' })
  return server
}

export function stopServer() {
  clearSession()
  sessionStorage.clear()
  vi.unstubAllGlobals()
}

/** The page, in strict mode, with the app's own root options, the way main.tsx renders it. */
export function mount(initialView: 'chat' | 'dashboard' | 'history' = 'chat') {
  const client = new QueryClient({ defaultOptions: queryDefaults })
  const view = render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Research initialView={initialView} />
      </MemoryRouter>
    </QueryClientProvider>,
    { reactStrictMode: true, onCaughtError: rootOptions.onCaughtError },
  )
  return { client, ...view }
}

/** Every "could not be shown" card on the page: none when nothing broke. */
export const broken = () => screen.queryAllByText(/could not be shown/)

/** Lets the pending requests finish and the page render what they returned. */
export async function settle(ms = 25) {
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, ms))
  })
}

/** Reads every query of the Research page again, as a finished action or a poll would. */
export async function refresh(client: QueryClient) {
  await act(async () => {
    await client.invalidateQueries({ queryKey: ['research'] })
  })
  await settle()
}

/**
 * The page has drawn its tabs and what it asked for first has answered. `loading`: the first request is held on
 * purpose, so only a spinner is on screen and there is nothing to wait for.
 */
export async function ready(options: { loading?: boolean } = {}) {
  if (!options.loading) await screen.findByRole('navigation', { name: 'Research Agent views' })
  await settle(40)
}

/** Reads what React and the page wrote to the console as errors. */
export const consoleErrors = (spy: { mock: { calls: unknown[][] } }) =>
  spy.mock.calls.map((call) => call.map((x) => (x instanceof Error ? `${x.name}: ${x.message}` : String(x))).join(' '))
