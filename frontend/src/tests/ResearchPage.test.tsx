import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearSession, setSession } from '../auth/session'
import { Research } from '../pages/Research'

const QUESTION = /Waiting for your approval: \d+ ready to send to the Outreach Agent/
const SENT_AT = '2026-12-18T11:22:00Z' // 4:52 pm IST
const base = { city: 'Chennai', business_type: 'hospitals', result: 'Enriched', found_at: '2026-12-18' }
const kaveri = {
  ...base,
  id: 1,
  company: 'Kaveri Hospital',
  verification: 'verified',
  phone: '+914423456789',
  email: 'info@kaveri.example',
  website: 'https://kaveri.example/',
  sources: ['https://source.example/kaveri'],
}
const palar = { ...base, id: 2, company: 'Palar Nursing Home', verification: 'unverified', phone: '+9144' }
const silent = {
  ...base,
  id: 3,
  company: 'Silent Clinic',
  verification: 'unverified',
  blocked_reason: 'There is no email or phone.',
}
const finished = {
  id: 7,
  status: 'completed',
  alert: 'New results by source: OpenStreetMap 3.',
  query: { what: 'hospitals', city: 'Chennai', area: 'Adyar' },
  started_at: '2026-12-18T05:00:00Z',
  finished_at: '2026-12-18T05:01:00Z',
}

const found = (name: string | null, website: string | null, extra: Record<string, unknown>) => ({
  name,
  website,
  source: 'OpenStreetMap',
  source_url: 'https://map.example/1',
  website_status: 'opened',
  outcome: 'saved',
  ...extra,
})
const recorded = {
  recorded: true,
  found: [
    found('Kaveri Hospital', 'https://kaveri.example/', {}),
    found(null, 'https://closed.example/', { website_status: 'failed', outcome: 'not_confirmed' }),
    found('Kaveri Hospital Annexe', null, {
      website_status: 'none',
      outcome: 'duplicate',
      matched_name: 'Kaveri Hospital',
      matched_on: 'phone',
    }),
  ],
  known: [{ name: 'Apollo Hospital', url: null, why: 'Saved by an earlier search (same website)' }],
}

let rows: Record<string, unknown>[]
let run: Record<string, unknown> | null
let posts: { path: string; body: string | null }[]
let refuse: string | null
let asked: URLSearchParams
let report: Record<string, unknown>
let outreachOnline: boolean

/** The Review rows and the stored approval state, worked out the way the server does. */
const views = () =>
  rows.map((r, i) => ({
    id: r.id as number,
    number: i + 1,
    name: r.company as string,
    city: r.city as string,
    verified: !r.blocked_reason,
    reason: (r.blocked_reason as string) ?? null,
    website: (r.website as string) ?? null,
    email: (r.email as string) ?? null,
    phone: (r.phone as string) ?? null,
    emails: r.email
      ? [{ value: r.email, kind: 'role', source_url: 'https://kaveri.example/contact', snippet: 'Write to us at info@kaveri.example' }]
      : [],
    phones: r.phone ? [{ value: r.phone, source_url: 'https://kaveri.example/contact', snippet: null }] : [],
    review_status: (r.review_status as string) ?? null,
    sent_at: r.handoff === 'sent' ? SENT_AT : null,
  }))
function gateOf(r: Record<string, unknown>) {
  const all = r.status === 'running' ? [] : views()
  const ready = all.filter((v) => v.verified && !v.sent_at && v.review_status !== 'rejected')
  const sent = all.filter((v) => v.sent_at)
  const state =
    r.status === 'running' ? 'collecting' : r.status !== 'completed' ? 'failed' : ready.length ? 'awaiting_approval' : sent.length ? 'sent' : 'nothing_to_send'
  return {
    state, label: state, note: state === 'nothing_to_send' ? 'Try a wider area.' : null,
    ready: ready.length, ready_ids: ready.map((v) => v.id),
    emails: ready.filter((v) => v.email).length, phones: ready.filter((v) => v.phone).length,
    with_email: ready.filter((v) => v.email).length, phone_only: ready.filter((v) => !v.email && v.phone).length,
    sent: sent.length, queued_unpublished: 0, approved_by: sent.length ? 'owner' : null,
    approved_at: sent.length ? SENT_AT : null, sent_at: sent.length ? SENT_AT : null, open: state === 'awaiting_approval',
    outreach: { online: outreachOnline, published: sent.length, arrived: outreachOnline ? sent.length : 0, queued: outreachOnline ? 0 : sent.length },
  }
}

/** What GET /runs/{id} returns for the run the page is showing, worked out the way the server does. */
function snapshotOf(r: Record<string, unknown>) {
  const at = ({ discover: 1, websites: 2, verify: 2, dedupe: 3, prepare: 3 } as Record<string, number>)[r.stage as string] ?? 1
  const names = ['User query', 'Discover', 'Verify', 'Review', 'Outreach']
  const keys = ['query', 'discover', 'verify', 'review', 'outreach']
  const stages = keys.map((key, i) => {
    let state = 'pending'
    if (key === 'query') state = 'done'
    else if (key === 'outreach') state = ({ awaiting_approval: 'waiting', sent: 'done' } as Record<string, string>)[gateOf(r).state] ?? 'pending'
    else if (r.status === 'completed' || i < at) state = 'done'
    else if (i === at) state = r.status === 'running' ? 'running' : 'failed'
    const g = gateOf(r)
    return { key, name: names[i], state, counts: { requested: 10, found: 3, with_contact: 1, verified: 1, duplicates_removed: 1, ready: g.ready, approved: g.sent, sent: g.sent } }
  })
  return { run_id: r.id, session_id: 's1', status: r.status, stage: r.stage ?? null, alert: r.alert,
    query: { organisation_type: 'hospitals', place: 'Adyar', city: 'Chennai', count: 10 }, started_at: r.started_at,
    stages, counts: {}, rows: r.status === 'running' ? [] : views(), gate: gateOf(r), finished: r.status !== 'running', summary: null }
}

function respond(path: string): unknown {
  switch (path) {
    case '/mode':
      return { mode: 'web', missing: [] }
    case '/runs':
      return run ? [run] : []
    case '/history':
      return {
        searches: [
          { ...finished, results: 3 },
          { ...finished, id: 5, query: { what: 'schools', city: 'Mumbai' }, results: 1 },
        ],
        totals: {
          searches: 2,
          organisations: 4,
          verified: 1,
          partial: 0,
          unverified: 3,
          rejected: 0,
          approved: 0,
          sent: 0,
        },
      }
    case '/runs/7':
      return snapshotOf(run!)
    case '/runs/7/gate':
      return gateOf(run!)
    case '/runs/7/report':
      return report
    case '/results':
      return { items: rows, total: rows.length, page: 1, page_size: 100, approved_unsent: [] }
    default:
      return []
  }
}

/** What the server records, so that the page reads it back. */
function post(path: string, body: string | null): Response {
  posts.push({ path, body })
  if (path === '/chat/sessions') return Response.json({ id: 's1' }, { status: 201 })
  if (refuse === path) return Response.json({ detail: 'This cannot be approved.' }, { status: 409 })
  if (path.startsWith('/runs/7/')) {
    // One server step: it approves, sends each lead once, and says what happened.
    const action = path.split('/')[3]
    const ids: number[] | undefined = body ? JSON.parse(body).company_ids : undefined
    const ready = gateOf(run!).ready_ids
    const chosen = (ids ?? ready).filter((id) => ready.includes(id))
    if (action === 'approve') {
      rows = rows.map((r) => (chosen.includes(r.id as number) ? { ...r, review_status: 'approved', handoff: 'sent' } : r))
      const message = `Approved and sent ${chosen.length} ${chosen.length === 1 ? 'lead' : 'leads'} to the Outreach Agent.`
      return Response.json({ message, sent: chosen.length, skipped: [], gate: gateOf(run!) })
    }
    if (action === 'reject') {
      rows = rows.map((r) => (chosen.includes(r.id as number) ? { ...r, review_status: 'rejected' } : r))
      return Response.json({ message: 'Rejected. Nothing was sent.', rejected: chosen, gate: gateOf(run!) })
    }
    return Response.json({ message: 'Okay. Nothing was sent. The leads stay ready for you to approve later.', gate: gateOf(run!) })
  }
  if (path === '/outreach') {
    const ids: number[] = JSON.parse(body!).company_ids
    rows = rows.map((r) => (ids.includes(r.id as number) ? { ...r, handoff: 'sent' } : r))
    return Response.json(ids.map((id) => ({ id, sent: true, status: 'sent', detail: null })))
  }
  const [, , id, decision] = path.split('/')
  if (id) {
    const status = decision === 'approve' ? 'approved' : 'rejected'
    rows = rows.map((r) => (r.id === Number(id) ? { ...r, review_status: status } : r))
  }
  return Response.json({ ...finished, id: 8, status: 'running' })
}

beforeEach(() => {
  rows = [kaveri, palar, silent]
  run = finished
  posts = []
  refuse = null
  outreachOnline = true
  report = recorded
  sessionStorage.setItem('cargoflow.chat.research', 's1')
  vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
    const url = new URL(input, 'http://localhost')
    const path = url.pathname.replace('/api/research', '')
    if (path.startsWith('/chat/sessions/') && !init?.method) return Response.json({ id: 's1', messages: [] })
    if (init?.method === 'POST') return post(path, (init.body as string | undefined) ?? null)
    if (path === '/results') asked = url.searchParams
    return Response.json(respond(path))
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
const output = () => screen.findByRole('tabpanel')
const open = async (name: RegExp) => fireEvent.click(await screen.findByRole('tab', { name }))
const chat = () => screen.findByRole('group', { name: 'Approval' })
const press = async (name: string) =>
  fireEvent.click(await within(await chat()).findByRole('button', { name }))
const say = async (text: string) => {
  const box = await screen.findByLabelText<HTMLTextAreaElement>('Message Research Agent')
  await waitFor(() => expect(box.disabled).toBe(false))
  fireEvent.change(box, { target: { value: text } })
  fireEvent.submit(box.closest('form')!)
}

describe('one simple page', () => {
  it('opens on the final list, without the old panels', async () => {
    show()
    const box = await output()
    expect(await within(box).findByText('Silent Clinic')).toBeTruthy()
    expect(within(box).getByRole('heading').textContent).toContain('Review')
    expect(within(box).getByRole('heading').textContent).toContain('Hospitals in Adyar, Chennai')
    for (const gone of [/API pending/i, /Companies found/, /by source/]) {
      expect(screen.queryByText(gone)).toBeNull()
    }
    expect(screen.queryByRole('button', { name: 'Run research now' })).toBeNull()
    expect(asked.get('run')).toBe('7')
    expect(screen.getAllByLabelText('Chat with Research Agent')).toHaveLength(1)
  })

  it('says where the details will appear before any search', async () => {
    run = null
    show()
    expect(await screen.findByText(/The details will appear here/)).toBeTruthy()
    expect(screen.queryByText(QUESTION)).toBeNull()
  })

  it('shows the result when the search finishes', { timeout: 15_000 }, async () => {
    run = { ...finished, status: 'running', finished_at: null }
    rows = []
    show()
    await screen.findByText(/I will ask for your approval/)
    rows = [kaveri]
    run = finished
    expect((await screen.findAllByText(QUESTION, {}, { timeout: 9_000 })).length).toBeGreaterThan(0)
  })
})

describe('approval', () => {
  const bar = () => screen.findByRole('group', { name: 'Approve and send' })

  it('sends nothing until APPROVE is pressed', async () => {
    show()
    const box = await chat()
    expect(within(box).getByText(QUESTION)).toBeTruthy()
    expect(within(box).getByText(/2 leads verified \(1 email, 2 phones\)\. Nothing is sent until you approve/)).toBeTruthy()
    expect(posts).toEqual([])
  })

  it('APPROVE in the chat is one request, and the server sends the verified leads', async () => {
    show()
    await press('Approve and send')
    expect(await within(await chat()).findByText('Approved and sent 2 leads to the Outreach Agent.')).toBeTruthy()
    expect(posts).toEqual([{ path: '/runs/7/approve', body: '{}' }])
    await waitFor(() => expect(screen.queryByRole('button', { name: 'Approve and send' })).toBeNull())
    expect(screen.queryByRole('button', { name: /^Approve all verified/ })).toBeNull()
  })

  it('a refusal from the server is shown and nothing is marked as sent', async () => {
    refuse = '/runs/7/approve'
    show()
    await press('Approve and send')
    expect((await within(await chat()).findAllByText(/This cannot be approved/)).length).toBeGreaterThan(0)
    expect(rows.some((r) => r.handoff)).toBe(false)
  })

  it('NOT NOW sends nothing and the leads keep waiting', async () => {
    show()
    await press('Not now')
    await waitFor(() => expect(posts).toEqual([{ path: '/runs/7/not-now', body: null }]))
    expect(rows.some((r) => r.handoff || r.review_status)).toBe(false)
    expect(await bar()).toBeTruthy() // the left bar still offers the approval
  })

  it('REJECT SELECTED rejects the ticked rows and sends nothing', async () => {
    show()
    fireEvent.click(await within(await bar()).findByRole('button', { name: 'Reject selected' }))
    await waitFor(() => expect(posts).toEqual([{ path: '/runs/7/reject', body: '{"company_ids":[1,2]}' }]))
    expect(rows.some((r) => r.handoff)).toBe(false)
  })

  it('remembers what was decided', async () => {
    rows = [{ ...kaveri, handoff: 'sent', review_status: 'approved' }]
    show()
    expect(await within(await chat()).findByText('Approved. 1 lead sent to the Outreach Agent.')).toBeTruthy()
    expect(screen.queryByText(QUESTION)).toBeNull()
  })

  it('cannot decide anything in the demo session', async () => {
    setSession({ mode: 'mock' })
    show()
    await screen.findByLabelText('Message Research Agent')
    expect(screen.queryByRole('button', { name: /^Approve all verified/ })).toBeNull()
    expect(posts).toEqual([])
  })
})

describe('research by chat', () => {
  it('sends every message to the agent: the page answers none of them itself, and starts nothing itself', async () => {
    run = null
    show()
    expect(await screen.findByText(/What would you like me to research/)).toBeTruthy()
    for (const text of ['hospitals', 'Adyar, Chennai', '10']) {
      await say(text)
      await waitFor(() => expect(posts.filter((p) => p.path.endsWith('/messages'))).toHaveLength(['hospitals', 'Adyar, Chennai', '10'].indexOf(text) + 1))
    }
    const sent = posts.filter((p) => p.path.endsWith('/messages')).map((p) => JSON.parse(p.body!).content)
    expect(sent).toEqual(['hospitals', 'Adyar, Chennai', '10'])
    expect(posts.some((p) => p.path === '/runs')).toBe(false)
  })
})

describe('the five steps', () => {
  const states = async () => {
    const tabs = await screen.findAllByRole('tab')
    return tabs.map((tab) => tab.querySelector('.runlabel')!.textContent)
  }
  const running = { ...finished, status: 'running', finished_at: null }

  it('names them in order, all waiting before any search', async () => {
    run = null
    show()
    const panel = await screen.findByRole('region', { name: 'Research progress' })
    expect([...panel.querySelectorAll('[role=tab] b')].map((b) => b.textContent)).toEqual([
      'User query',
      'Discover',
      'Verify',
      'Review',
      'Outreach',
    ])
    expect(await states()).toEqual(Array(5).fill('Pending'))
  })

  it.each([
    ['discover', ['Done', 'Running...', 'Pending', 'Pending', 'Pending']],
    ['verify', ['Done', 'Done', 'Running...', 'Pending', 'Pending']],
    ['prepare', ['Done', 'Done', 'Done', 'Running...', 'Pending']],
  ])('follows the step the server is on: %s', async (stage, expected) => {
    run = { ...running, stage }
    show()
    await waitFor(async () => expect(await states()).toEqual(expected))
    expect(screen.queryByRole('button', { name: /^Approve all verified/ })).toBeNull()
  })

  it('marks every step done only when the search has completed', async () => {
    show()
    await waitFor(async () =>
      expect(await states()).toEqual(['Done', 'Done', 'Done', 'Done', 'Waiting for your approval']),
    )
  })

  it('shows where it failed and asks for no approval', async () => {
    run = { ...finished, status: 'failed', stage: 'websites', alert: 'The connection dropped.' }
    show()
    await waitFor(async () =>
      expect(await states()).toEqual(['Done', 'Done', 'Failed', 'Pending', 'Pending']),
    )
    expect(screen.getByRole('alert').textContent).toContain('The connection dropped.')
    expect(screen.getByText(/I am not asking for approval/)).toBeTruthy()
    expect(screen.queryByRole('button', { name: /^Approve all verified/ })).toBeNull()
    expect(posts).toEqual([])
  })

  it('shows no error banner for a source that did not answer in a completed search', async () => {
    run = { ...finished, alert: 'Web search was unavailable: not reachable. New results by source: x.' }
    show()
    await waitFor(async () =>
      expect(await states()).toEqual(['Done', 'Done', 'Done', 'Done', 'Waiting for your approval']),
    )
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('the five dashboards', () => {
  const shown = async (name: RegExp, text: string | RegExp) => {
    await open(name)
    const box = await output()
    await within(box).findAllByText(text)
    return box
  }
  const tile = (box: HTMLElement, label: string) =>
    within(box).getByText(label, { selector: 'dt' }).nextElementSibling!.textContent

  it('opens the clicked module and starts nothing', async () => {
    show()
    await shown(/Discover/, 'https://closed.example/')
    expect(screen.getByRole('tab', { name: /Discover/ }).getAttribute('aria-selected')).toBe('true')
    expect(screen.getAllByRole('tab', { selected: true })).toHaveLength(1)
    expect(posts).toEqual([])
  })

  it('discovery: every organisation with its category, city and source', async () => {
    show()
    const box = await shown(/Discover/, 'Kaveri Hospital Annexe')
    expect(tile(box, 'Organisations discovered')).toBe('3')
    expect(tile(box, 'Already known, skipped')).toBe('1')
    expect(within(box).getAllByText('hospitals · Adyar, Chennai')).toHaveLength(3)
    expect(within(box).getAllByRole('link', { name: 'Source ↗' })[0]!.getAttribute('href')).toBe(
      'https://map.example/1',
    )
  })

  it('websites: what happened to each one', async () => {
    show()
    const box = await shown(/Verify/, 'Could not be opened')
    expect([tile(box, 'Checked'), tile(box, 'Failed'), tile(box, 'No website')]).toEqual(['1', '1', '1'])
    expect(within(box).getByText('No official website listed')).toBeTruthy()
  })

  it('verification: contacts, level and evidence, and what was not kept', async () => {
    rows = [{ ...kaveri, evidence: { fields: {} } }, palar]
    show()
    const box = await shown(/Verify/, /info@kaveri\.example/)
    expect(within(box).getByText('✓ Verified')).toBeTruthy()
    expect(tile(box, 'Not kept')).toBe('1')
    fireEvent.click(within(box).getByRole('button', { name: 'View evidence for Kaveri Hospital' }))
    expect(within(box).getByText('Evidence for Kaveri Hospital')).toBeTruthy()
  })

  it('duplicates: what matched what, and on what', async () => {
    show()
    const box = await shown(/Review/, 'Same phone number')
    expect([tile(box, 'Records checked'), tile(box, 'Duplicates detected')]).toEqual(['3', '2'])
    expect(tile(box, 'Unique organisations')).toBe('1')
    expect(within(box).getByText('An earlier record')).toBeTruthy()
  })

  it('approval: status per lead, and the bar approves in one server step', async () => {
    show()
    const box = await shown(/Review/, /Cannot be approved/)
    expect(tile(box, 'Sent to Outreach')).toBe('0')
    fireEvent.click(await within(box).findByRole('button', { name: /^Approve all verified/ }))
    await waitFor(() => expect(tile(box, 'Sent to Outreach')).toBe('2'))
    expect(posts.map((p) => p.path)).toEqual(['/runs/7/approve'])
  })

  it('an older search says its step details were not kept', async () => {
    report = { recorded: false, found: [], known: [] }
    show()
    expect(await (await shown(/Discover/, /before step details were kept/)).textContent).toContain(
      'Silent Clinic',
    )
  })
})

describe('dashboard and search history', () => {
  const view = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }))

  it('shows saved totals and earlier searches, and keeps the chat beside them', async () => {
    show()
    await view('Dashboard')
    const board = await screen.findByRole('region', { name: 'Dashboard' })
    await within(board).findByText('Total searches')
    const tile = (label: string) => within(board).getByText(label).nextSibling!.textContent
    expect(tile('Total searches')).toBe('2')
    expect(tile('Organisations found')).toBe('4')
    expect(tile('Unverified')).toBe('3')
    expect(tile('Sent to Outreach')).toBe('0')
    expect(within(board).getByRole('button', { name: 'Schools in Mumbai' })).toBeTruthy()
    expect(screen.queryByRole('tablist')).toBeNull()
    expect(screen.getByRole('complementary', { name: /Chat with/ })).toBeTruthy()
    await view('Chat')
    expect(await screen.findByRole('tablist')).toBeTruthy()
  })

  it('opens the saved results of an earlier search without changing anything', async () => {
    show()
    await view('Search History')
    await view('Schools in Mumbai')
    const history = await screen.findByRole('region', { name: 'Search History' })
    await within(history).findByText('Kaveri Hospital')
    expect(asked.get('run')).toBe('5')
    expect(within(history).queryByRole('button', { name: /^Approve all verified/ })).toBeNull()
    expect(posts).toEqual([])
    await view('← All searches')
    expect(await within(history).findByRole('button', { name: 'Schools in Mumbai' })).toBeTruthy()
  })
})

describe('collect, wait for approval, then send', () => {
  const gate = () => screen.findByRole('region', { name: 'Review and approval' })
  const bar = () => screen.findByRole('group', { name: 'Approve and send' })
  const rowOf = async (name: string) => (await within(await gate()).findByText(name)).closest('tr')!

  it('the Outreach card says it is waiting and how many are ready', async () => {
    show()
    const card = await screen.findByRole('tab', { name: /Outreach/ })
    await waitFor(() => expect(card.textContent).toContain('Waiting for your approval · 2 ready'))
    expect(posts).toEqual([])
  })

  it('lists every organisation, with a ticked checkbox only on Verified rows and the reason on the others', async () => {
    show()
    const kaveriRow = await rowOf('Kaveri Hospital')
    expect(within(kaveriRow).getByRole<HTMLInputElement>('checkbox', { name: 'Send Kaveri Hospital' }).checked).toBe(true)
    expect(within(await rowOf('Palar Nursing Home')).getByRole<HTMLInputElement>('checkbox').checked).toBe(true)
    const silentRow = await rowOf('Silent Clinic')
    expect(within(silentRow).queryByRole('checkbox')).toBeNull()
    expect(within(silentRow).getByText('Unverified')).toBeTruthy()
    expect(within(silentRow).getByText('Cannot be approved: no public email or phone')).toBeTruthy()
  })

  it('shows each contact with its source link and the words it was read from', async () => {
    show()
    const row = await rowOf('Kaveri Hospital')
    expect(within(row).getByText('info@kaveri.example')).toBeTruthy()
    expect(within(row).getAllByRole('link', { name: 'Source ↗' })[0]!.getAttribute('href')).toBe('https://kaveri.example/contact')
    expect(within(row).getByText('Write to us at info@kaveri.example')).toBeTruthy()
  })

  it('the bar counts what is ready and sends only the ticked rows', async () => {
    show()
    const box = await bar()
    expect(within(box).getByText('2 ready to send to the Outreach Agent')).toBeTruthy()
    expect(within(box).getByText(/2 selected · 1 with email · 1 phone only · nothing is sent until you approve/)).toBeTruthy()
    fireEvent.click(within(await rowOf('Palar Nursing Home')).getByRole('checkbox'))
    fireEvent.click(await within(box).findByRole('button', { name: 'Approve selected (1)' }))
    await waitFor(() => expect(posts).toEqual([{ path: '/runs/7/approve', body: '{"company_ids":[1]}' }]))
    expect(await within(await rowOf('Kaveri Hospital')).findByText('Sent to Outreach · 4:52 pm IST')).toBeTruthy()
    expect(await within(await gate()).findByText('Sent 1 to the Outreach Agent at 4:52 pm IST.')).toBeTruthy()
    expect(await within(await bar()).findByText('1 ready to send to the Outreach Agent')).toBeTruthy() // Palar still waits
  })

  it('Approve all verified sends them all, the card is done and the stat cards follow', async () => {
    show()
    fireEvent.click(await within(await bar()).findByRole('button', { name: /^Approve all verified/ }))
    expect(await within(await gate()).findByText('Sent 2 to the Outreach Agent at 4:52 pm IST.')).toBeTruthy()
    expect(posts).toEqual([{ path: '/runs/7/approve', body: '{}' }])
    await waitFor(() => expect(screen.queryByRole('group', { name: 'Approve and send' })).toBeNull())
    const card = screen.getByRole('tab', { name: /Outreach/ })
    await waitFor(() => expect(card.textContent).toContain('2 approved · 2 sent'))
    const panel = await output()
    const tile = (label: string) => within(panel).getByText(label, { selector: 'dt' }).nextElementSibling!.textContent
    await waitFor(() => expect([tile('Approved'), tile('Sent to Outreach')]).toEqual(['2', '2']))
    expect(within(await rowOf('Silent Clinic')).getByText('Unverified')).toBeTruthy() // never sent
  })

  it('says so when the Outreach Agent is offline and the leads are queued', async () => {
    outreachOnline = false
    show()
    fireEvent.click(await within(await bar()).findByRole('button', { name: /^Approve all verified/ }))
    expect(
      await within(await gate()).findByText('Outreach is offline: 2 queued. They will arrive when it is back.'),
    ).toBeTruthy()
  })

  it('Not now on the bar sends nothing and can be reopened', async () => {
    show()
    fireEvent.click(await within(await bar()).findByRole('button', { name: 'Not now' }))
    await waitFor(() => expect(posts).toEqual([{ path: '/runs/7/not-now', body: null }]))
    expect(await within(await gate()).findByText(/2 leads still waiting for your approval/)).toBeTruthy()
    fireEvent.click(within(await gate()).getByRole('button', { name: 'Review now' }))
    expect(await bar()).toBeTruthy()
  })

  it('is still waiting, with the same rows, after a reload', async () => {
    show()
    await bar()
    cleanup()
    show()
    expect(await within(await bar()).findByText('2 ready to send to the Outreach Agent')).toBeTruthy()
    expect((await within(await gate()).findAllByRole('checkbox')).length).toBe(2)
    expect(posts).toEqual([])
  })

  it('can be approved later from Search History', async () => {
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Search History' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Hospitals in Adyar, Chennai' }))
    const history = await screen.findByRole('region', { name: 'Search History' })
    fireEvent.click(await within(history).findByRole('button', { name: /^Approve all verified/ }))
    await waitFor(() => expect(posts).toEqual([{ path: '/runs/7/approve', body: '{}' }]))
  })

  it('says why nothing is waiting when no row is Verified', async () => {
    rows = [silent]
    show()
    const box = await gate()
    expect(await within(box).findByText('Nothing to send.')).toBeTruthy()
    expect(within(box).getByText(/Try a wider area/)).toBeTruthy()
    expect(screen.queryByRole('group', { name: 'Approve and send' })).toBeNull()
    const card = await screen.findByRole('tab', { name: /Outreach/ })
    expect(card.textContent).not.toContain('Waiting')
  })

  it('has no API key anywhere in the page', async () => {
    show()
    await bar()
    expect(document.body.innerHTML).not.toMatch(/sk-or-|sk-ant-|api_key/i)
  })
})
