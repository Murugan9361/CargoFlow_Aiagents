/// <reference types="vite/client" />
/**
 * The Research page against the worldwide API: no list of places in the page, the left panel follows the newest
 * request, every value shows where it came from, batches, the ranking source, the blocked countries and answers
 * with their citations. The server here is a fake that lives only in this file.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearSession, setSession } from '../auth/session'
import { Research } from '../pages/Research'

type Json = Record<string, unknown>

const TOKEN = 'sign-in-token-that-must-never-be-shown'
const READ_AT = '2026-12-22T05:10:00Z' // 22 Dec 2026 in IST
const UNCONFIRMED = 'secondary source, unconfirmed'
const NOT_FOUND = 'Not found on a public source'

// --- what the server holds ------------------------------------------------------------------------------------

let sessionRuns: Json[]
let snaps: Record<number, Json>
let stored: Json[]
let replies: Json[]
let posts: { path: string; body: unknown }[]
let puts: { path: string; body: unknown }[]
let gets: string[]
let settings: Json
let history: Json[]

const reply = (summary: string, payload: Json): Json => ({
  summary, cards: [], answerable: true, handover_required: false, handover_reason: null, suggested_next: null,
  trigger: null, lead_id: null, score: null, payload,
})
const said = (id: number, content: string): Json => ({ id, role: 'user', content, result: null, created_at: READ_AT })
const answered = (id: number, summary: string, payload: Json): Json => ({
  id, role: 'assistant', content: summary, result: reply(summary, payload), created_at: READ_AT,
})
const listed = (id: number, what: string, city: string, status = 'completed'): Json => ({
  id, status, alert: null, stage: status === 'running' ? 'verify' : 'prepare', query: { what, city },
  started_at: '2026-12-22T05:00:00Z', finished_at: status === 'running' ? null : '2026-12-22T05:05:00Z',
})

const proof = (value: string, over: Json = {}): Json => ({
  status: 'verified', value, source_url: 'https://kaveri.example/contact', source_type: 'primary', fetched_at: READ_AT,
  snippet: `On the page: ${value}`, method: 'text', ...over,
})
const missing: Json = { status: 'not_found', value: null, note: NOT_FOUND }

const kaveri: Json = {
  id: 1, number: 1, name: 'Kaveri Hospital', city: 'Chennai', verified: true, reason: null, note: null, review_status: null,
  website: 'https://kaveri.example/', email: 'info@kaveri.example', phone: null,
  emails: [{ value: 'info@kaveri.example', kind: 'role', source_url: 'https://kaveri.example/contact', snippet: 'Write to us at info@kaveri.example', source_type: 'primary', fetched_at: READ_AT, method: 'text' }],
  phones: [], sent_at: null, batch: 1, rank: 12, listed_only: false, country: 'IN', country_name: 'India',
  country_basis: 'its own website', blocked: false, checked_at: READ_AT, stale: true,
  compliance_note: 'Check the data protection law of the country before writing. Guidance, not legal advice.',
  found_via: { url: 'https://ranking.example/top', fetched_at: READ_AT, source_type: 'secondary', snippet: '12. Kaveri Hospital' },
  evidence: {
    name: proof('Kaveri Hospital', { source_url: 'https://kaveri.example/', snippet: 'Welcome to Kaveri Hospital' }),
    website: proof('https://kaveri.example/', { source_url: 'https://kaveri.example/', snippet: null, method: 'opened' }),
    kind: proof('hospitals', { source_url: 'https://kaveri.example/about', snippet: 'A 300-bed multi-speciality hospital' }),
    location: proof('Chennai', { source_url: 'https://kaveri.example/about', snippet: 'Serving Chennai since 1990' }),
    address: {
      status: 'unverified', value: '12 Sea Road, Chennai', source_url: 'https://directory.example/kaveri', source_type: 'secondary',
      fetched_at: READ_AT, snippet: 'Kaveri Hospital, 12 Sea Road', method: 'list entry', note: UNCONFIRMED,
    },
    email: proof('info@kaveri.example', {
      snippet: 'Write to us at info@kaveri.example',
      conflicts: [{
        value: 'kaveri.desk@mail.example', source_url: 'https://directory.example/kaveri', source_type: 'secondary',
        fetched_at: READ_AT, snippet: 'Email: kaveri.desk@mail.example', note: UNCONFIRMED,
      }],
    }),
    phone: missing,
    ranking: { value: 12, source_url: 'https://ranking.example/top', source_type: 'government', fetched_at: READ_AT, snippet: '12. Kaveri Hospital' },
  },
}
const listedOnly: Json = {
  id: 2, number: 2, name: 'Lakeside Clinic', city: 'Nairobi', verified: false, note: null, review_status: null,
  reason: 'Cannot be approved: it is named by a list only, and its own website does not confirm it.',
  website: null, email: null, phone: null, emails: [], phones: [], sent_at: null, batch: 2, rank: null, listed_only: true,
  country: 'KE', country_name: 'Kenya', country_basis: 'the country that was searched', blocked: true, checked_at: READ_AT,
  stale: false, compliance_note: 'Check the data protection law of Kenya before writing. Guidance, not legal advice.',
  found_via: null,
  evidence: {
    name: { status: 'unverified', value: 'Lakeside Clinic', source_url: 'https://ranking.example/top', source_type: 'secondary', fetched_at: READ_AT, snippet: '40. Lakeside Clinic', note: UNCONFIRMED },
    website: missing, kind: missing, location: missing, address: missing, email: missing, phone: missing,
  },
}

/** GET /runs/{id}, in the shape the worldwide server sends it. */
function snapshot(id: number, title: string, over: Json = {}): Json {
  const status = (over.status as string) ?? 'completed'
  const done = status !== 'running'
  const rows = (over.rows as Json[]) ?? []
  const ready = rows.filter((r) => r.verified && !r.sent_at)
  const batches = (over.batches as Json[]) ?? []
  const state = !done ? 'collecting' : ready.length ? 'awaiting_approval' : 'nothing_to_send'
  const stage = (key: string, name: string, at: string) => ({
    key, name, state: at, tone: null, note: null,
    counts: { requested: 10, found: 3, checked: 3, seconds: 9, with_contact: 1, verified: ready.length, duplicates_removed: 0, ready: ready.length, approved: 0, sent: 0 },
  })
  return {
    run_id: id, session_id: 's1', status, stage: done ? 'prepare' : 'verify', alert: null, started_at: '2026-12-22T05:00:00Z',
    stages: [
      stage('query', 'User query', 'done'), stage('discover', 'Discover', 'done'),
      stage('verify', 'Verify', done ? 'done' : 'running'), stage('review', 'Review', done ? 'done' : 'pending'),
      stage('outreach', 'Outreach', state === 'awaiting_approval' ? 'waiting' : 'pending'),
    ],
    counts: { organisations: rows.length, with_contact: 1, verified: ready.length, duplicates_removed: 0, approved: 0, sent: 0 },
    rows, known: [], progress: null, batches, ranking: null, listings: [], guidance: 'Guidance, not legal advice.',
    limits: { max_per_run: 200, batch_size: 25, recheck_days: 30 }, finished: done, summary: null,
    ...over,
    query: {
      title, organisation_type: 'hospitals', place: null, city: 'India', country: 'IN', country_name: 'India', region: null,
      world: false, ranking: null, radius_km: null, count: 10, count_defaulted: false, asked: null, local_terms: [], language: null,
      ...((over.query as Json) ?? {}),
    },
    gate: {
      state, label: state, note: state === 'nothing_to_send' ? 'Try a wider area.' : null, ready: ready.length,
      ready_ids: ready.map((r) => r.id), emails: ready.filter((r) => r.email).length, phones: ready.filter((r) => r.phone).length,
      with_email: ready.filter((r) => r.email).length, phone_only: ready.filter((r) => !r.email && r.phone).length,
      sent: 0, queued_unpublished: 0, approved_by: null, approved_at: null, sent_at: null, open: state === 'awaiting_approval', batches,
    },
  }
}

/** One chat turn as the server streams it. */
function turn(result: Json): Response {
  const event = (name: string, data: unknown) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`
  return new Response(
    event('started', { mock: false, provider: 'x', model: 'm', context_version: 1 }) + event('typing', {}) +
      event('delta', { text: 'one ' }) + event('result', result) + event('done', {}),
  )
}

function read(path: string, url: URL): unknown {
  const run = /^\/runs\/(\d+)(\/\w+)?$/.exec(path)
  if (run) {
    const snap = snaps[Number(run[1])]
    if (!snap) return null
    if (!run[2]) return snap
    if (run[2] === '/gate') return { ...(snap.gate as Json), outreach: { online: true, published: 0, arrived: 0, queued: 0 } }
    if (run[2] === '/report') return { recorded: true, found: [], known: [], sources: [] }
    if (run[2] === '/candidates')
      return { candidates: [{ id: 1, url: 'https://directory.example/a', domain: 'directory.example', name: 'A directory', stage: url.searchParams.get('stage'), status: 'dropped', reason: url.searchParams.get('reason') }] }
    return []
  }
  switch (path) {
    case '/chat/sessions/s1':
      return { id: 's1', messages: stored }
    case '/agent/settings':
      return { llm_mode: 'live', llm_mode_note: 'using the agent key', provider: 'x', model: 'm', paused: false, paused_reason: null, enabled: true }
    case '/mode':
      return { mode: 'web', missing: [] }
    case '/runs':
      return url.searchParams.get('session') ? sessionRuns : history
    case '/history':
      return {
        searches: history.map((h) => ({ ...h, results: 1 })),
        totals: { searches: history.length, organisations: 1, verified: 1, partial: 0, unverified: 0, rejected: 0, approved: 0, sent: 0 },
      }
    case '/results': {
      const rows = ((snaps[Number(url.searchParams.get('run'))]?.rows as Json[]) ?? []).map((r) => ({
        id: r.id, company: r.name, city: r.city, business_type: 'hospitals', result: 'Enriched', found_at: READ_AT,
        verification: r.verified ? 'verified' : 'unverified', email: r.email, phone: r.phone, website: r.website,
        blocked_reason: r.reason, sources: [],
      }))
      return { items: rows, total: rows.length, page: 1, page_size: 100, approved_unsent: [] }
    }
    case '/settings':
      return settings
    case '/countries':
      return [{ code: 'DE', name: 'Germany' }, { code: 'KE', name: 'Kenya' }, { code: 'KP', name: 'North Korea' }, { code: 'PE', name: 'Peru' }]
    default:
      return []
  }
}

beforeEach(() => {
  sessionRuns = []
  snaps = {}
  stored = []
  replies = []
  posts = []
  puts = []
  gets = []
  history = []
  settings = { enabled: true, blocked_countries: ['KE', 'KP'], blocked_by_config: ['KP'], guidance: 'Guidance, not legal advice.' }
  vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
    const url = new URL(input, 'http://localhost')
    const path = url.pathname.replace('/api/research', '')
    const body = typeof init?.body === 'string' ? JSON.parse(init.body) : null
    if (init?.method === 'POST') {
      posts.push({ path, body })
      if (path === '/chat/sessions') return Response.json({ id: 's1' }, { status: 201 })
      if (path.endsWith('/messages')) return turn(replies.shift() ?? reply('Nothing more to say.', {}))
      const run = /^\/runs\/(\d+)\/approve$/.exec(path)
      if (run) return Response.json({ message: 'Approved and sent 20 leads to the Outreach Agent.', sent: 20, skipped: [], failed: [], gate: snaps[Number(run[1])]!.gate })
      return Response.json({})
    }
    if (init?.method === 'PUT') {
      puts.push({ path, body })
      settings = { ...settings, enabled: body.enabled, blocked_countries: [...new Set([...(body.blocked_countries as string[]), 'KP'])].sort() }
      return Response.json(settings)
    }
    gets.push(path)
    const found = read(path, url)
    return found === null ? Response.json({ detail: 'Run not found' }, { status: 404 }) : Response.json(found)
  })
  setSession({ mode: 'gateway', token: TOKEN, email: 'owner@example.test' })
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
/** A chat session that already asked for run 11. */
function withRun(snap: Json) {
  sessionStorage.setItem('cargoflow.chat.research', 's1')
  stored = [said(1, 'find hospitals'), answered(2, 'Searching.', { run_id: snap.run_id, stage: 'discover', suggestions: [] })]
  sessionRuns = [listed(snap.run_id as number, 'hospitals', 'India', snap.status as string)]
  snaps = { ...snaps, [snap.run_id as number]: snap }
}
const say = async (text: string) => {
  const box = await screen.findByLabelText<HTMLTextAreaElement>('Message Research Agent')
  await waitFor(() => expect(box.disabled).toBe(false))
  fireEvent.change(box, { target: { value: text } })
  fireEvent.submit(box.closest('form')!)
}
const left = () => document.querySelector<HTMLElement>('.research-results')!
const title = (name: string) => screen.findByRole('heading', { level: 2, name })
const chat = () => screen.getByRole('complementary', { name: 'Chat with Research Agent' })
const gate = () => screen.findByRole('region', { name: 'Review and approval' })
const rowOf = async (name: string) => (await within(await gate()).findByText(name)).closest('tr')!
const field = (row: HTMLElement, label: string) => within(row).getByText(label, { selector: 'dt' }).parentElement!
const links = (scope: HTMLElement) => within(scope).getAllByRole<HTMLAnchorElement>('link')

// --- A: no list of places is left in the page -------------------------------------------------------------------

describe('the page holds no list of places or industries', () => {
  const sources = import.meta.glob(['../research/**/*.{ts,tsx}', '../pages/Research.tsx', '../api/research.ts'], {
    query: '?raw', import: 'default', eager: true,
  }) as Record<string, string>
  const code = Object.entries(sources).filter(([file]) => !/\.test\./.test(file))
  const has = (pattern: RegExp) => code.filter(([, text]) => pattern.test(text)).map(([file]) => file)

  it('finds the page, its API file and its components', () => {
    expect(code.length).toBeGreaterThan(12)
    expect(code.map(([file]) => file)).toEqual(expect.arrayContaining(['../pages/Research.tsx', '../api/research.ts']))
  })

  it('has no CITIES list and no useSearchCities', () => {
    expect(has(/\bCITIES\b/)).toEqual([])
    expect(has(/useSearchCities/)).toEqual([])
    expect(has(/\/cities\b/)).toEqual([])
  })

  it.each([
    'Real search is currently limited', 'is not a supported city', 'Choose a city to search', 'Indian city', 'India only',
  ])('never says "%s"', (words) => {
    expect(has(new RegExp(words))).toEqual([])
  })

  it('names no country and no place', () => {
    expect(has(/\bIndia(?:n)?\b/)).toEqual([])
    const places = [
      'Chennai', 'Mumbai', 'Delhi', 'Bengaluru', 'Bangalore', 'Hyderabad', 'Kolkata', 'Coimbatore', 'Pune', 'Tiruppur', 'Adyar',
      'Guindy', 'Madurai', 'Tuticorin', 'Nhava Sheva', 'Lagos', 'Nairobi', 'Berlin', 'London', 'Paris', 'New York', 'Tokyo',
      'Dubai', 'Singapore', 'Sao Paulo', 'São Paulo', 'Toronto', 'Sydney', 'Springfield',
    ]
    for (const place of places) expect([place, has(new RegExp(`(?<![\\w-])${place}(?![\\w-])`))]).toEqual([place, []])
  })

  it('greets without an example place, and never asks the server for a list of cities', async () => {
    show()
    const greeting = await screen.findByText(/What would you like me to research/)
    expect(greeting.textContent).toMatch(/any kind of organisation, any place/i)
    await screen.findByRole('tablist', { name: 'Research stages' })
    expect(gets.filter((path) => path.includes('cities'))).toEqual([])
    expect(screen.queryByRole('combobox')).toBeNull() // no dropdown of places
    expect(screen.queryByRole('button', { name: /Run research now/ })).toBeNull()
  })
})

// --- B: the left panel follows the newest request ---------------------------------------------------------------

describe('the left panel follows the newest request', () => {
  it('switches to each new run and shows that run\'s own title', async () => {
    snaps = { 11: snapshot(11, 'Top 100 hospitals in India'), 12: snapshot(12, '5 dentists in Lagos') }
    replies = [
      reply('Searching for the top 100 hospitals.', { run_id: 11, stage: 'discover', suggestions: [] }),
      reply('Searching for 5 dentists.', { run_id: 12, stage: 'discover', suggestions: [] }),
    ]
    show()
    await say('find the top 100 hospitals in India')
    expect(await title('Top 100 hospitals in India')).toBeTruthy()

    // The server's list of the session still names only the first run: the reply decides, not the list.
    sessionRuns = [listed(11, 'hospitals', 'India')]
    await say('find 5 dentists in Lagos')
    expect(await title('5 dentists in Lagos')).toBeTruthy()
    expect(left().textContent).not.toContain('Top 100 hospitals in India')
    expect(within(left()).getAllByRole('heading', { level: 2 })).toHaveLength(1)
  })

  it('a reply with no run but a request shows the request card, and the old run is gone', async () => {
    withRun(snapshot(11, '10 hospitals in Chennai', { rows: [kaveri] }))
    replies = [
      reply('Where should I look?', {
        run_id: null, stage: null, suggestions: [{ label: 'Worldwide', send: 'Worldwide' }],
        ask: { kind: 'order', order: { what: 'hospitals', limit: 100 }, missing: 'city' },
        request: {
          title: 'Top 100 hospitals', what: 'hospitals', place: null, area: null, country: null, country_name: null, world: false,
          count: 100, ranking: 'top', status: 'needs_place', reason: 'Name a city, a region or a country, or say worldwide.',
        },
      }),
    ]
    show()
    expect(await title('10 hospitals in Chennai')).toBeTruthy()
    expect(await within(await gate()).findByText('Kaveri Hospital')).toBeTruthy()

    await say('find the top 100 hospitals')
    const card = await screen.findByRole('region', { name: 'Request' })
    expect(within(card).getByRole('heading', { level: 2, name: 'Top 100 hospitals' })).toBeTruthy()
    expect(within(card).getByText('Waiting for the place')).toBeTruthy()
    expect(within(card).getByText('Name a city, a region or a country, or say worldwide.')).toBeTruthy()

    expect(left().textContent).not.toContain('10 hospitals in Chennai')
    expect(left().textContent).not.toContain('Kaveri Hospital')
    expect(screen.queryByRole('region', { name: 'Review and approval' })).toBeNull()
    expect(screen.queryByRole('group', { name: 'Approval' })).toBeNull() // no approval card for the old run either
    const steps = within(screen.getByRole('tablist', { name: 'Research stages' })).getAllByRole('tab')
    expect(steps.map((tab) => tab.querySelector('.runlabel')!.textContent)).toEqual(Array(5).fill('Pending'))
  })

  it.each([
    ['needs_place', 'Waiting for the place'],
    ['needs_kind', 'Waiting for the kind of organisation'],
    ['not_started', 'Not started'],
  ])('says in words what a request is waiting for: %s', async (status, words) => {
    withRun(snapshot(11, '10 hospitals in Chennai'))
    replies = [reply('I need one more thing.', { run_id: null, request: { title: 'Search', status, reason: 'A run is already in progress.' } })]
    show()
    await title('10 hospitals in Chennai')
    await say('something new')
    const card = await screen.findByRole('region', { name: 'Request' })
    expect(within(card).getByText(words)).toBeTruthy()
    expect(within(card).getByText('A run is already in progress.')).toBeTruthy()
    expect(left().textContent).not.toContain('10 hospitals in Chennai')
  })

  it('a reply about no run and with no request (an answer, a refusal) leaves the panel as it was', async () => {
    withRun(snapshot(11, '10 hospitals in Chennai'))
    replies = [
      reply('I do not look up private people.', { run_id: null, stage: null, refused: 'private_person', suggestions: [] }),
      reply('Here is what I can do.', { run_id: null, stage: null, suggestions: [] }),
    ]
    show()
    await title('10 hospitals in Chennai')
    await say('find the home address of a person')
    expect(await within(chat()).findByText('I do not look up private people.')).toBeTruthy()
    await say('what can you do?')
    expect(await within(chat()).findByText('Here is what I can do.')).toBeTruthy()
    expect(await title('10 hospitals in Chennai')).toBeTruthy()
    expect(screen.queryByRole('region', { name: 'Request' })).toBeNull()
  })

  it('after a reload it shows what the newest reply was about, not the session\'s newest run', async () => {
    withRun(snapshot(11, '10 hospitals in Chennai'))
    stored = [
      ...stored,
      said(3, 'find schools'),
      answered(4, 'Where should I look?', { run_id: null, request: { title: 'Schools', status: 'needs_place', reason: 'Say where.' } }),
    ]
    show()
    const card = await screen.findByRole('region', { name: 'Request' })
    expect(within(card).getByRole('heading', { level: 2, name: 'Schools' })).toBeTruthy()
    expect(left().textContent).not.toContain('10 hospitals in Chennai')
    expect(gets).not.toContain('/runs/11') // the older run was never opened
  })

  it('goes on to the run when the open question is answered', async () => {
    snaps = { 14: snapshot(14, 'Schools in Peru') }
    replies = [
      reply('Where should I look?', { run_id: null, request: { title: 'Schools', status: 'needs_place', reason: 'Say where.' } }),
      reply('Searching.', { run_id: 14, stage: 'discover', suggestions: [] }),
    ]
    show()
    await say('find schools')
    await screen.findByRole('region', { name: 'Request' })
    await say('Peru')
    expect(await title('Schools in Peru')).toBeTruthy()
    expect(screen.queryByRole('region', { name: 'Request' })).toBeNull()
  })

  it('New chat clears the panel', async () => {
    withRun(snapshot(11, '10 hospitals in Chennai'))
    show()
    await title('10 hospitals in Chennai')
    fireEvent.click(screen.getByRole('button', { name: 'New chat' }))
    await waitFor(() => expect(within(left()).queryByRole('heading', { level: 2 })).toBeNull())
    expect(screen.getAllByText(/Ask in the chat/).length).toBeGreaterThan(0)
  })

  it('a run opened from Search History still opens while a request is waiting', async () => {
    history = [listed(5, 'schools', 'Mumbai')]
    snaps = { 5: snapshot(5, 'Schools in Mumbai', { rows: [kaveri] }) }
    replies = [reply('Where should I look?', { run_id: null, request: { title: 'Hotels', status: 'needs_place', reason: 'Say where.' } })]
    show()
    await say('find hotels')
    await screen.findByRole('region', { name: 'Request' })
    fireEvent.click(screen.getByRole('button', { name: 'Search History' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Schools in Mumbai' }))
    const opened = await screen.findByRole('region', { name: 'Search History' })
    expect(await within(opened).findByText('Kaveri Hospital')).toBeTruthy()
  })
})

describe('the header of a run', () => {
  it('says when the number was a default, and when more was asked than one run holds', async () => {
    withRun(snapshot(11, 'Hospitals in Kenya', { query: { count: 10, count_defaulted: true } }))
    show()
    await title('Hospitals in Kenya')
    expect(await screen.findByText('default of 10, no number was given')).toBeTruthy()
    cleanup()
    withRun(snapshot(11, 'Top 200 hospitals in Kenya', { query: { count: 200, asked: 500 } }))
    show()
    expect(await screen.findByText('You asked for 500; one run holds 200. The rest can follow in another run.')).toBeTruthy()
    expect(screen.queryByText(/no number was given/)).toBeNull()
  })

  it('shows the progress line while the run is running, with the stop control', async () => {
    withRun(snapshot(11, 'Top 100 hospitals in India', {
      status: 'running', progress: { stage: 'verify', text: 'Verified 34 of 100 · batch 2 of 4 · 60 found · 212 websites, 95 s' },
    }))
    show()
    const line = await screen.findByText('Verified 34 of 100 · batch 2 of 4 · 60 found · 212 websites, 95 s')
    expect(line.closest('[role=status]')).toBeTruthy()
    expect(screen.getByRole('button', { name: "Stop and use what's found" })).toBeTruthy()
  })
})

// --- C: the funnel ----------------------------------------------------------------------------------------------

describe('the funnel line', () => {
  const funnel = {
    discovered: 212, dropped_discover: 72, dropped_verify: 79, dropped_review: 1, confirmed: 61, saved: 60, undecided: 0, ready: 0,
    drops: [], summary: '212 found · 140 checked · 61 confirmed · 60 saved',
    breakdown: [
      { stage: 'discover', label: 'Left out at Discover', n: 72, reasons: [{ reason: 'a directory, not an own website', n: 50 }, { reason: 'already saved by an earlier search', n: 22 }] },
      { stage: 'verify', label: 'Dropped at Verify', n: 79, reasons: [{ reason: 'its website never mentions hospitals', n: 79 }] },
      { stage: 'review', label: 'Left out at Review', n: 1, reasons: [{ reason: 'same phone number as another row', n: 1 }] },
    ],
  }

  it('is one readable line when closed, and the breakdown by stage and reason when opened', async () => {
    withRun(snapshot(11, 'Hospitals in Kenya', { funnel }))
    show()
    const line = await screen.findByLabelText('What became of every website found')
    const toggle = within(line).getByRole('button', { name: /212 found · 140 checked · 61 confirmed · 60 saved/ })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(within(line).queryByText('Dropped at Verify')).toBeNull()

    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    for (const step of funnel.breakdown) {
      const item = within(line).getByText(step.label).closest('li')!
      expect(item.textContent).toContain(String(step.n))
      for (const r of step.reasons) expect(within(item).getByRole('button', { name: `${r.reason} ${r.n}` })).toBeTruthy()
    }
    // A reason still opens the websites behind it.
    fireEvent.click(within(line).getByRole('button', { name: 'its website never mentions hospitals 79' }))
    expect(await within(line).findByText(/A directory · https:\/\/directory\.example\/a/)).toBeTruthy()

    fireEvent.click(toggle)
    expect(within(line).queryByText('Dropped at Verify')).toBeNull()
  })
})

// --- D and E: evidence on every row -----------------------------------------------------------------------------

describe('where every value came from', () => {
  beforeEach(() => withRun(snapshot(11, 'Top 100 hospitals in India', { rows: [kaveri, listedOnly] })))

  it('shows a value with its Source link, the kind of source, the day it was read and the exact words', async () => {
    show()
    const website = field(await rowOf('Kaveri Hospital'), 'Website')
    expect(website.textContent).toContain('kaveri.example')
    const kind = field(await rowOf('Kaveri Hospital'), 'Kind')
    expect(within(kind).getByText('hospitals')).toBeTruthy()
    const source = within(kind).getByRole<HTMLAnchorElement>('link', { name: 'Source ↗' })
    expect(source.href).toBe('https://kaveri.example/about')
    expect(source.target).toBe('_blank')
    expect(source.rel).toBe('noopener noreferrer')
    expect(within(kind).getByText('primary')).toBeTruthy()
    expect(within(kind).getByText(/read 22 Dec 2026/)).toBeTruthy()
    const words = within(kind).getByText('A 300-bed multi-speciality hospital')
    expect(words.closest('details')!.querySelector('summary')!.textContent).toBe('Exact words')
  })

  it('shows the name with its own source', async () => {
    show()
    const row = await rowOf('Kaveri Hospital')
    const name = within(row).getByText('Kaveri Hospital').closest<HTMLElement>('.proof')!
    expect(within(name).getByRole<HTMLAnchorElement>('link', { name: 'Source ↗' }).href).toBe('https://kaveri.example/')
    expect(within(name).getByText('Welcome to Kaveri Hospital')).toBeTruthy()
  })

  it('says "Not found on a public source" for a value that was not found', async () => {
    show()
    const phone = field(await rowOf('Kaveri Hospital'), 'Phone')
    expect(within(phone).getByText(NOT_FOUND)).toBeTruthy()
    expect(within(phone).queryByRole('link')).toBeNull()
    const other = await rowOf('Lakeside Clinic')
    for (const label of ['Website', 'Kind', 'Location', 'Address', 'Email', 'Phone']) {
      expect(within(field(other, label)).getByText(NOT_FOUND)).toBeTruthy()
    }
  })

  it('marks a value known only from a directory as "secondary source, unconfirmed"', async () => {
    show()
    const address = field(await rowOf('Kaveri Hospital'), 'Address')
    expect(within(address).getByText('12 Sea Road, Chennai')).toBeTruthy()
    expect(within(address).getByText(UNCONFIRMED)).toBeTruthy()
    expect(within(address).getByText('Unconfirmed')).toBeTruthy()
    expect(within(address).getByText('secondary')).toBeTruthy()
    expect(within(address).getByRole<HTMLAnchorElement>('link', { name: 'Source ↗' }).href).toBe('https://directory.example/kaveri')
    // A confirmed value carries no such mark.
    expect(within(field(await rowOf('Kaveri Hospital'), 'Kind')).queryByText('Unconfirmed')).toBeNull()
  })

  it('shows both values when two sources disagree, each with its own source', async () => {
    show()
    const email = field(await rowOf('Kaveri Hospital'), 'Email')
    expect(within(email).getByText('info@kaveri.example')).toBeTruthy()
    expect(within(email).getByText('kaveri.desk@mail.example')).toBeTruthy()
    expect(within(email).getByText(/Sources disagree/)).toBeTruthy()
    expect(links(email).map((a) => a.href)).toEqual(['https://kaveri.example/contact', 'https://directory.example/kaveri'])
    const other = within(email).getByText('kaveri.desk@mail.example').closest<HTMLElement>('.proof')!
    expect(within(other).getByText(UNCONFIRMED)).toBeTruthy()
    expect(within(other).getByText('Email: kaveri.desk@mail.example')).toBeTruthy()
  })

  it('shows the rank with its source, the country and how it is known, and the notes on the row', async () => {
    show()
    const row = await rowOf('Kaveri Hospital')
    const rank = within(row).getByText('#12').closest<HTMLElement>('.proof')!
    expect(within(rank).getByRole<HTMLAnchorElement>('link', { name: 'Source ↗' }).href).toBe('https://ranking.example/top')
    expect(within(rank).getByText('12. Kaveri Hospital')).toBeTruthy()
    expect(within(row).getByText('India')).toBeTruthy()
    expect(within(row).getByText(/from its own website/)).toBeTruthy()
    expect(within(row).getByText('Will be re-checked before sending')).toBeTruthy()
    const note = within(row).getByText('Check the data protection law of the country before writing. Guidance, not legal advice.')
    expect(note.closest('details')!.querySelector('summary')!.textContent).toBe('Compliance note')
    expect(within(row).queryByText('Blocked country')).toBeNull()
    expect(within(row).queryByText('Named by the list only')).toBeNull()
  })

  it('marks a row named by the list only, and a row from a blocked country', async () => {
    show()
    const row = await rowOf('Lakeside Clinic')
    expect(within(row).getByText('Named by the list only')).toBeTruthy()
    expect(within(row).getByText('Blocked country')).toBeTruthy()
    expect(within(row).getByText('Kenya')).toBeTruthy()
    expect(within(row).getByText(/from the country that was searched/)).toBeTruthy()
    expect(within(row).queryByText('Will be re-checked before sending')).toBeNull()
    expect(within(row).getByText('Check the data protection law of Kenya before writing. Guidance, not legal advice.')).toBeTruthy()
  })

  it('an Unverified row cannot be ticked or approved, and says why', async () => {
    show()
    const row = await rowOf('Lakeside Clinic')
    expect(within(row).queryByRole('checkbox')).toBeNull()
    expect(within(row).getByText('Unverified')).toBeTruthy()
    expect(within(row).getByText(/Cannot be approved: it is named by a list only, and its own website does not confirm it/)).toBeTruthy()
    expect(within(await rowOf('Kaveri Hospital')).getByRole<HTMLInputElement>('checkbox', { name: 'Send Kaveri Hospital' }).checked).toBe(true)

    const bar = await screen.findByRole('group', { name: 'Approve and send' })
    fireEvent.click(within(bar).getByRole('button', { name: 'Approve selected (1)' }))
    await waitFor(() => expect(posts).toEqual([{ path: '/runs/11/approve', body: { company_ids: [1] } }]))
  })

  it('renders no sign-in token and no API key anywhere', async () => {
    show()
    await rowOf('Kaveri Hospital')
    expect(document.body.innerHTML).not.toContain(TOKEN)
    expect(document.body.innerHTML).not.toMatch(/sk-or-|sk-ant-|api_key|Bearer /i)
  })
})

// --- F: batches -------------------------------------------------------------------------------------------------

describe('batches of a large run', () => {
  const batches = [
    { number: 1, state: 'complete', rows: 25, size: 25, verified: 20, ready: 20, sent: 0, can_approve: true, why_not: null },
    {
      number: 2, state: 'complete', rows: 25, size: 25, verified: 18, ready: 0, sent: 18, can_approve: false,
      why_not: 'All 18 verified rows in this batch were already sent',
    },
    { number: 3, state: 'collecting', rows: 12, size: 25, verified: 9, ready: 9, sent: 0, can_approve: true, why_not: null },
    { number: 4, state: 'waiting', rows: 0, size: 25, verified: 0, ready: 0, sent: 0, can_approve: false, why_not: '0 verified rows in this batch' },
  ]
  const running = () =>
    snapshot(21, 'Top 100 hospitals in India', {
      status: 'running', batches, rows: [kaveri, listedOnly],
      progress: { stage: 'verify', text: 'Verified 47 of 100 · batch 3 of 4 · 62 found · 212 websites, 95 s' },
    })
  const strip = () => screen.findByRole('region', { name: 'Batches' })
  const button = async (n: number) => within(await strip()).getByRole<HTMLButtonElement>('button', { name: new RegExp(`^Approve batch ${n}\\b`) })

  it('shows every batch with its state and counts', async () => {
    withRun(running())
    show()
    const items = within(await strip()).getAllByRole('listitem').map((li) => li.textContent)
    expect(items[0]).toMatch(/Batch 1.*Complete.*25 of 25 rows.*20 verified.*20 ready.*0 sent/)
    expect(items[1]).toMatch(/Batch 2.*Complete.*25 of 25 rows.*18 verified.*0 ready.*18 sent/)
    expect(items[2]).toMatch(/Batch 3.*Collecting.*12 of 25 rows.*9 verified.*9 ready.*0 sent/)
    expect(items[3]).toMatch(/Batch 4.*Waiting.*0 of 25 rows/)
  })

  it('offers Approve for every batch that holds a verified row nobody has sent, complete or not, and says why when it cannot', async () => {
    withRun(running())
    show()
    expect((await button(1)).disabled).toBe(false)
    expect((await button(1)).textContent).toBe('Approve batch 1 · 20 ready')
    expect((await button(2)).disabled).toBe(true) // nothing left to send
    expect((await button(3)).disabled).toBe(false) // still being collected, but 9 verified rows wait
    expect((await button(4)).disabled).toBe(true)
    expect((await button(4)).title).toBe('0 verified rows in this batch')
    expect(within(await strip()).getByText('0 verified rows in this batch')).toBeTruthy() // said in words, not only in a tooltip
    expect(within(await strip()).getByText('All 18 verified rows in this batch were already sent')).toBeTruthy()
    expect(screen.getByRole('button', { name: "Stop and use what's found" })).toBeTruthy()
    expect(screen.getByText(/Verified 47 of 100 · batch 3 of 4/)).toBeTruthy()
  })

  it('Approve batch N asks the server for that batch only', async () => {
    withRun(running())
    show()
    fireEvent.click(await button(1))
    await waitFor(() => expect(posts).toEqual([{ path: '/runs/21/approve', body: { batch: 1 } }]))
    expect(await within(await strip()).findByText('Approved and sent 20 leads to the Outreach Agent.')).toBeTruthy()
  })

  it('labels the rows by batch while the run goes on, with nothing to tick yet', async () => {
    withRun(running())
    show()
    fireEvent.click(await screen.findByRole('tab', { name: /Review/ }))
    const list = await gate()
    const groups = [...list.querySelectorAll('tr')].map((tr) => (tr.querySelector('th[scope=rowgroup]') ? 'group' : tr.querySelector('b')?.textContent))
    expect(within(list).getByText(/^Batch 1 · Complete/)).toBeTruthy()
    expect(within(list).getByText(/^Batch 2 · Complete/)).toBeTruthy()
    // Each batch heads its own rows.
    expect(groups.filter(Boolean)).toEqual(['group', 'Kaveri Hospital', 'group', 'Lakeside Clinic'])
    expect(within(list).queryByRole('checkbox')).toBeNull()
    expect(screen.queryByRole('group', { name: 'Approve and send' })).toBeNull()
  })

  it('cannot approve a batch in the demo session', async () => {
    withRun(running())
    setSession({ mode: 'mock' })
    show()
    expect((await button(1)).disabled).toBe(true)
    expect(posts).toEqual([])
  })

  it('shows no strip for a small run', async () => {
    withRun(snapshot(11, '10 hospitals in Chennai', { rows: [kaveri] }))
    show()
    await gate()
    expect(screen.queryByRole('region', { name: 'Batches' })).toBeNull()
  })
})

// --- G: the ranking ---------------------------------------------------------------------------------------------

describe('the ranking a "top" request rests on', () => {
  it('names the ranking source with its link, who published it, its date and the day it was read', async () => {
    withRun(snapshot(11, 'Top 100 hospitals in India', {
      ranking: {
        status: 'found', source_url: 'https://ranking.example/top', source_type: 'government', title: 'National hospital ranking 2026',
        published: '2026-05-01', fetched_at: '2026-12-20T06:00:00Z', word: 'top', entries: [{ rank: 1, name: 'Kaveri Hospital', snippet: '1. Kaveri Hospital', url: null }],
      },
    }))
    show()
    const note = (await screen.findByText(/Ranking source:/)).closest('p')!
    const link = within(note).getByRole<HTMLAnchorElement>('link', { name: /National hospital ranking 2026/ })
    expect(link.href).toBe('https://ranking.example/top')
    expect(link.target).toBe('_blank')
    expect(link.rel).toBe('noopener noreferrer')
    expect(note.textContent).toContain('government')
    expect(note.textContent).toContain('dated 2026-05-01')
    expect(note.textContent).toContain('read 20 Dec 2026')
  })

  it('says plainly when there is no published ranking, and what was used instead', async () => {
    withRun(snapshot(11, 'Top 100 hospitals in India', {
      ranking: {
        status: 'none', word: 'top', note: 'No published ranking from a government body or a recognised publisher was found.',
        criteria: 'The list is in the order the organisations were found. It is not a ranking.',
        looked_at: [{ url: 'https://blog.example/best', reason: 'not a recognised ranking source' }],
      },
    }))
    show()
    expect(await screen.findByText('No published ranking from a government body or a recognised publisher was found.')).toBeTruthy()
    expect(screen.getByText('The list is in the order the organisations were found. It is not a ranking.')).toBeTruthy()
    expect(screen.queryByText(/Ranking source:/)).toBeNull()
  })
})

// --- H: the blocked countries -----------------------------------------------------------------------------------

describe('the setting "Do not send leads from these countries"', () => {
  const open = async () => {
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Dashboard' }))
    const box = await screen.findByRole('region', { name: 'Settings' })
    await within(box).findByText('Kenya')
    return box
  }

  it('lists what is blocked, with the guidance beside it', async () => {
    const box = await open()
    expect(within(box).getByText('Do not send leads from these countries')).toBeTruthy()
    const blocked = within(box).getByRole('list', { name: 'Blocked countries' })
    expect(within(blocked).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      expect.stringContaining('Kenya'), expect.stringContaining('North Korea'),
    ])
    expect(within(box).getByText('Guidance, not legal advice.')).toBeTruthy()
  })

  it('cannot remove a country that the service itself blocks', async () => {
    const box = await open()
    expect(within(box).getByRole('button', { name: 'Remove Kenya' })).toBeTruthy()
    expect(within(box).queryByRole('button', { name: 'Remove North Korea' })).toBeNull()
    expect(within(box).getByText(/set by the service/)).toBeTruthy()
  })

  it('finds a country by typing, adds it and saves the codes', async () => {
    const box = await open()
    const save = within(box).getByRole<HTMLButtonElement>('button', { name: 'Save' })
    expect(save.disabled).toBe(true) // nothing changed yet
    fireEvent.change(within(box).getByLabelText('Find a country to block'), { target: { value: 'ger' } })
    expect(within(box).queryByRole('button', { name: 'Add Peru' })).toBeNull()
    fireEvent.click(await within(box).findByRole('button', { name: 'Add Germany' }))
    expect(within(box).getByRole('button', { name: 'Remove Germany' })).toBeTruthy()
    expect(puts).toEqual([]) // nothing is saved before Save
    fireEvent.click(save)
    await waitFor(() => expect(puts).toEqual([{ path: '/settings', body: { enabled: true, blocked_countries: ['DE', 'KE'] } }]))
    expect(await within(box).findByText('Saved.')).toBeTruthy()
  })

  it('removes a country and saves', async () => {
    const box = await open()
    fireEvent.click(within(box).getByRole('button', { name: 'Remove Kenya' }))
    fireEvent.click(within(box).getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(puts).toEqual([{ path: '/settings', body: { enabled: true, blocked_countries: [] } }]))
    await waitFor(() => expect(within(box).queryByText('Kenya')).toBeNull())
    expect(within(box).getByText('North Korea')).toBeTruthy()
  })

  it('does not offer a country that is already blocked', async () => {
    const box = await open()
    fireEvent.change(within(box).getByLabelText('Find a country to block'), { target: { value: 'ke' } })
    expect(within(box).queryByRole('button', { name: 'Add Kenya' })).toBeNull()
  })
})

// --- I: the chat ------------------------------------------------------------------------------------------------

describe('the chat', () => {
  const answer = {
    question: 'how many hospitals are there in Kenya', status: 'answered',
    points: [
      { text: 'Kenya has 9,000 registered health facilities.', quote: 'a total of 9,000 registered health facilities', source: 1, source_url: 'https://health.example/report', source_type: 'primary', fetched_at: READ_AT },
      { text: 'About half of them are public.', quote: 'roughly half are publicly owned', source: 2, source_url: 'https://news.example/story', source_type: 'secondary', fetched_at: READ_AT },
    ],
    sources: [
      { n: 1, url: 'https://health.example/report', title: 'Ministry of Health report', fetched_at: READ_AT, source_type: 'primary' },
      { n: 2, url: 'https://news.example/story', title: 'Health in numbers', fetched_at: READ_AT, source_type: 'secondary' },
    ],
  }
  const cited = (box: HTMLElement) => {
    const block = within(box).getByRole('group', { name: 'Answer with sources' })
    const points = within(block).getAllByRole('listitem').filter((li) => li.closest('ol')!.classList.contains('answerpoints'))
    const sources = within(within(block).getByRole('list', { name: 'Sources' })).getAllByRole('listitem')
    return { block, points, sources }
  }

  it('shows an answer as numbered points with their [n] and a list of sources with the day read and the kind of source', async () => {
    withRun(snapshot(11, '10 hospitals in Chennai'))
    replies = [reply('From the pages I read just now.', { run_id: 11, stage: 'review', answer, suggestions: [] })]
    show()
    await title('10 hospitals in Chennai')
    await say('how many hospitals are there in Kenya?')
    await within(chat()).findByText('From the pages I read just now.')
    const { points, sources } = cited(chat())
    expect(points).toHaveLength(2)
    expect(points[0]!.textContent).toContain('Kenya has 9,000 registered health facilities.')
    const first = within(points[0]!).getByRole<HTMLAnchorElement>('link', { name: '[1]' })
    expect(first.href).toBe('https://health.example/report')
    expect(first.target).toBe('_blank')
    expect(first.rel).toBe('noopener noreferrer')
    expect(within(points[1]!).getByRole<HTMLAnchorElement>('link', { name: '[2]' }).href).toBe('https://news.example/story')
    expect(within(points[0]!).getByText('a total of 9,000 registered health facilities')).toBeTruthy()

    expect(sources).toHaveLength(2)
    expect(within(sources[0]!).getByRole<HTMLAnchorElement>('link', { name: 'Ministry of Health report' }).href).toBe('https://health.example/report')
    expect(sources[0]!.textContent).toMatch(/\[1\].*primary.*read 22 Dec 2026/)
    expect(sources[1]!.textContent).toMatch(/\[2\].*secondary.*read 22 Dec 2026/)
    expect(await title('10 hospitals in Chennai')).toBeTruthy() // an answer starts nothing and moves nothing
  })

  it('shows the citations of an earlier answer again after a reload', async () => {
    sessionStorage.setItem('cargoflow.chat.research', 's1')
    stored = [said(1, 'how many hospitals are there in Kenya?'), answered(2, 'From the pages I read just now.', { run_id: null, answer })]
    show()
    await screen.findByText('From the pages I read just now.') // the page is still loading here, so the chat is not on screen yet
    expect(cited(chat()).sources).toHaveLength(2)
  })

  it('shows the pages that were read when no answer was found', async () => {
    replies = [reply('I could not find an answer to that.', { run_id: null, answer: { ...answer, status: 'not_found', points: [] } })]
    show()
    await say('how many hospitals are there in Kenya?')
    await within(chat()).findByText('I could not find an answer to that.')
    const { points, sources } = cited(chat())
    expect(points).toHaveLength(0)
    expect(sources).toHaveLength(2)
  })

  it('offers the buttons of the newest reply and sends exactly what a button says', async () => {
    replies = [
      reply('Where should I look?', {
        run_id: null, request: { title: 'Hospitals', status: 'needs_place', reason: 'Say where.' },
        suggestions: [{ label: 'Worldwide', send: 'Worldwide' }, { label: 'Never mind', send: 'Never mind' }],
      }),
      reply('Searching worldwide.', { run_id: null, suggestions: [{ label: 'What can you do?', send: 'What can you do?' }] }),
    ]
    show()
    await say('find hospitals')
    const quick = await screen.findByRole('group', { name: 'Quick answers' })
    expect(within(quick).getAllByRole('button').map((b) => b.textContent)).toEqual(['Worldwide', 'Never mind'])
    fireEvent.click(within(quick).getByRole('button', { name: 'Worldwide' }))
    await within(chat()).findByText('Searching worldwide.')
    const sent = posts.filter((p) => p.path.endsWith('/messages')).map((p) => (p.body as { content: string }).content)
    expect(sent).toEqual(['find hospitals', 'Worldwide'])
    await waitFor(() =>
      expect(within(screen.getByRole('group', { name: 'Quick answers' })).getAllByRole('button').map((b) => b.textContent)).toEqual(['What can you do?']),
    )
  })

  it('starts no search itself: every message goes to the agent', async () => {
    replies = [reply('Searching.', { run_id: null, suggestions: [] })]
    show()
    await say('find 10 hospitals in Lagos')
    await within(chat()).findByText('Searching.')
    expect(posts.map((p) => p.path)).toEqual(['/chat/sessions', '/chat/sessions/s1/messages'])
    expect(document.body.innerHTML).not.toContain(TOKEN)
  })
})
