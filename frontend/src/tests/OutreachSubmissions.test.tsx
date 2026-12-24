/**
 * The Outreach side of "Research submits, a person approves": the "Awaiting your approval" cards on the Sector
 * Batches tab, their approve / review / reject calls, the drafting progress line, and a pending lead on the Leads
 * tab. The gateway is a stand-in in this file only (no network); the page has no built-in data.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../api/client'
import { clearSession, getSession, setSession } from '../auth/session'
import { formatIST, istDate } from '../lib/time'
import { OutreachDataProvider } from '../outreach/pipeline/DataContext'
import type { Drafting, Submission, SubmissionLead } from '../outreach/pipeline/live'
import { PipelineOutreach } from '../outreach/pipeline/PipelineOutreach'
import { decisionError } from '../outreach/pipeline/submissions'

afterEach(() => {
  cleanup()
  clearSession()
  vi.useRealTimers()
  vi.unstubAllGlobals()
  localStorage.clear()
})

const SUBMITTED = '2026-12-23T09:30:00Z'
const FETCHED = '2026-12-22T05:00:00Z'
const APPROVED_AT = '2026-12-23T09:40:00Z'
const ACTOR = 'a@b.in'

/* ---------- fixtures: what the service returns ---------- */

const lead = (id: number, over: Partial<SubmissionLead> = {}): SubmissionLead => ({
  id,
  company_name: `Organisation ${id}`,
  email: `info@org${id}.example`,
  phone: `+91442000${String(id).padStart(4, '0')}`,
  website: `https://org${id}.example/`,
  approval_status: 'pending_approval',
  evidence: [{ url: `https://org${id}.example/contact`, fetched_at: FETCHED }],
  email_source: { url: `https://org${id}.example/contact`, fetched_at: FETCHED },
  phone_source: { url: `https://org${id}.example/about`, fetched_at: FETCHED },
  intake_status: 'valid',
  draft_status: 'none',
  ...over,
})

/** 22 organisations: 19 with an email, 3 (ids 20 to 22) with a phone only. */
const leads22 = (over: Partial<SubmissionLead> = {}) =>
  Array.from({ length: 22 }, (_, i) =>
    i + 1 >= 20 ? lead(i + 1, { email: null, email_source: null, ...over }) : lead(i + 1, over),
  )

const drafting = (
  state: Drafting['state'],
  written = 0,
  total = 19,
  extra: Partial<Drafting> = {},
): Drafting => ({
  state,
  total,
  written,
  needs_review: 0,
  skipped: 0,
  ...extra,
})

const submission = (over: Partial<Submission> = {}): Submission => ({
  run_id: 73,
  title: 'Hospitals in Madurai',
  organisation_type: 'hospitals',
  place: 'Madurai',
  submitted_by: 'research-agent',
  submitted_at: SUBMITTED,
  total: 22,
  awaiting: 22,
  approved: 0,
  rejected: 0,
  with_email: 19,
  phone_only: 3,
  state: 'awaiting_approval',
  approved_by: null,
  approved_at: null,
  drafting: drafting('idle', 0, 0),
  leads: leads22(),
  ...over,
})

/** Every lead approved, drafting under way: the state after a person approved. */
const approved = (d: Drafting, over: Partial<Submission> = {}): Submission =>
  submission({
    awaiting: 0,
    approved: 22,
    state: 'approved',
    approved_by: `admin (${ACTOR})`,
    approved_at: APPROVED_AT,
    drafting: d,
    leads: leads22({ approval_status: 'approved' }),
    ...over,
  })

const QUEUE = {
  settings: {
    daily_limit: 30,
    sent_today: 0,
    gap_min_seconds: 30,
    gap_max_seconds: 120,
    paused: false,
    state: 'ready',
    next_send_at: null,
    mode: 'off',
    mode_reason: 'Real sending is switched off.',
    mailbox: 'outreach@cargoflow.in',
    test_recipient: 'outreach@cargoflow.in',
    imap_configured: false,
    imap_last_poll_at: null,
    imap_last_result: null,
    tracking_enabled: false,
  },
  items: [],
}
const INBOX = { receiving: true, last_event_at: null, leads: 0, by_run: [], undrafted: 0, refused: [] }

const leadRow = (id: number, organisation: string, over: Record<string, unknown> = {}) => ({
  id,
  name: null,
  designation: null,
  organisation,
  sector: 'Other',
  city: 'Madurai',
  email: `info@${organisation.toLowerCase().replace(/\W/g, '')}.example`,
  phone: null,
  whatsapp_ok: false,
  intake: 'Valid',
  intake_note: 'All required fields present.',
  outcome: 'not_sent',
  route: null,
  stage: 'leads',
  customer: null,
  upset: false,
  suppressed: false,
  research: {
    source: 'Research Agent',
    verified_email: true,
    date_found: SUBMITTED,
    genuine: true,
    from: null,
    run_id: 73,
  },
  approval_status: 'approved',
  approved_by: null,
  approved_at: null,
  submitted_by: 'research-agent',
  submitted_at: SUBMITTED,
  research_run_id: 73,
  ...over,
})

const leadDetail = (id: number, company: string) => ({
  id,
  origin_line: null,
  research_company_id: null,
  external_ref: null,
  company_name: company,
  contact_name: null,
  contact_role: null,
  email: 'info@sunrise.example',
  phone: null,
  website: null,
  sector: 'Other',
  sector_source: 'default',
  location: 'Madurai',
  description: null,
  research_summary: null,
  lead_source: 'research_agent',
  email_permission: null,
  whatsapp_permission: false,
  consent_note: null,
  raw_research: {},
  intake_status: 'valid',
  validation_errors: [],
  duplicate_of_id: null,
  response_status: 'none',
  qualification_status: 'none',
  follow_up_at: null,
  reengage_attempts: 0,
  next_reengage_at: null,
  created_at: SUBMITTED,
  emails: [],
  responses: [],
  handoffs: [],
  activities: [],
  blockers: [],
  stage: 'leads',
  customer: null,
  upset: false,
  suppressed: false,
})

/* ---------- the stand-in gateway ---------- */

interface Call {
  method: string
  path: string
  body: Record<string, unknown> | null
}
interface Gateway {
  subs: Submission[]
  leads: unknown[]
  calls: Call[]
  /** Answers every POST. Without it a POST is a 404. */
  post?: (
    path: string,
    body: Record<string, unknown> | null,
  ) => Response | undefined | Promise<Response | undefined>
  /** Answers GET /submissions with this instead, when set. */
  listFails?: () => Response
  details: Record<number, unknown>
}

const signIn = () => setSession({ mode: 'gateway', token: 't', email: ACTOR })

function startGateway(subs: Submission[] = [submission()]): Gateway {
  const gw: Gateway = { subs, leads: [], calls: [], details: {} }
  vi.stubGlobal('fetch', async (url: string, init?: RequestInit) => {
    const path = new URL(url, 'http://gw').pathname.replace('/api/outreach', '')
    const method = init?.method ?? 'GET'
    const body = init?.body ? (JSON.parse(String(init.body)) as Record<string, unknown>) : null
    gw.calls.push({ method, path, body })
    if (method === 'POST')
      return (await gw.post?.(path, body)) ?? Response.json({ detail: 'not found' }, { status: 404 })
    if (path === '/submissions') return gw.listFails?.() ?? Response.json({ submissions: gw.subs })
    const one = /^\/submissions\/(\d+)$/.exec(path)
    if (one) {
      const s = gw.subs.find((x) => x.run_id === Number(one[1]))
      return s ? Response.json(s) : Response.json({ detail: 'no such submission' }, { status: 404 })
    }
    const detail = /^\/leads\/(\d+)$/.exec(path)
    if (detail)
      return Response.json(gw.details[Number(detail[1])] ?? { detail: 'no such lead' }, {
        status: gw.details[Number(detail[1])] ? 200 : 404,
      })
    if (path === '/leads') return Response.json(gw.leads)
    if (path === '/send-queue') return Response.json(QUEUE)
    if (path === '/research-inbox') return Response.json(INBOX)
    return Response.json([])
  })
  signIn()
  return gw
}

const posts = (gw: Gateway) => gw.calls.filter((c) => c.method === 'POST')
const gets = (gw: Gateway, path: string) =>
  gw.calls.filter((c) => c.method === 'GET' && c.path === path).length

/** Approves what the call names (or every pending lead) and answers as the service does. */
function approving(gw: Gateway, d: Drafting = drafting('running', 0, 19)) {
  gw.post = (path, body) => {
    const m = /^\/submissions\/(\d+)\/approve$/.exec(path)
    if (!m) return undefined
    const s = gw.subs.find((x) => x.run_id === Number(m[1]))!
    const ids =
      (body?.lead_ids as number[] | undefined) ??
      s.leads.filter((l) => l.approval_status === 'pending_approval').map((l) => l.id)
    const leads = s.leads.map((l) =>
      ids.includes(l.id) ? { ...l, approval_status: 'approved' as const } : l,
    )
    const left = leads.filter((l) => l.approval_status === 'pending_approval').length
    gw.subs = gw.subs.map((x) =>
      x === s
        ? {
            ...s,
            leads,
            awaiting: left,
            approved: s.approved + ids.length,
            state: left ? 'partly_approved' : 'approved',
            approved_by: `admin (${ACTOR})`,
            approved_at: APPROVED_AT,
            drafting: d,
          }
        : x,
    )
    return Response.json({
      run_id: s.run_id,
      approved: ids,
      skipped: [],
      already: 0,
      approved_by: `admin (${ACTOR})`,
      approved_at: APPROVED_AT,
      drafting: d,
      state: left ? 'partly_approved' : 'approved',
    })
  }
}

const rejecting = (gw: Gateway) => {
  gw.post = (path) => {
    const m = /^\/submissions\/(\d+)\/reject$/.exec(path)
    if (!m) return undefined
    const s = gw.subs.find((x) => x.run_id === Number(m[1]))!
    const ids = s.leads.map((l) => l.id)
    gw.subs = gw.subs.map((x) =>
      x === s
        ? {
            ...s,
            awaiting: 0,
            rejected: ids.length,
            state: 'rejected',
            leads: s.leads.map((l) => ({ ...l, approval_status: 'rejected' as const })),
          }
        : x,
    )
    return Response.json({ run_id: s.run_id, rejected: ids, skipped: [], state: 'rejected' })
  }
}

/* ---------- the page ---------- */

function renderAt(tab = 'batches') {
  return render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[`/agents/outreach?tab=${tab}`]}>
        <OutreachDataProvider>
          <PipelineOutreach />
        </OutreachDataProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const settle = (ms = 30) =>
  act(async () => {
    await new Promise((resolve) => setTimeout(resolve, ms))
  })

const advance = async (ms: number) => {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
  await settle()
}

const card = () => screen.findByRole('region', { name: /Hospitals in Madurai/ })
const button = (root: HTMLElement, name: string | RegExp) =>
  within(root).getByRole('button', { name }) as HTMLButtonElement

describe('the Awaiting your approval cards', () => {
  it('shows each submission with leads waiting as a card above the sector batches', async () => {
    startGateway()
    renderAt()
    const c = await card()
    expect(within(c).getByText('Hospitals in Madurai')).toBeTruthy()
    expect(
      within(c).getByText(`From Research run 73 · submitted ${formatIST(SUBMITTED)} by research-agent`),
    ).toBeTruthy()
    expect(within(c).getByText('22 organisations · 19 with email · 3 phone only')).toBeTruthy()
    expect(within(c).getByText('Nothing is drafted or sent until you approve.')).toBeTruthy()
    for (const name of ['Approve all 22', 'Review and untick', 'Reject'])
      expect(button(c, name).disabled).toBe(false)

    const heading = screen.getByRole('heading', { name: 'Awaiting your approval' })
    const batches = screen.getByText(/No drafts yet\. Write them on the Drafts tab first/)
    expect(heading.compareDocumentPosition(batches) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    expect(heading.compareDocumentPosition(c) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('counts the waiting submissions on the Sector Batches tab', async () => {
    startGateway([
      submission(),
      submission({ run_id: 74, title: 'Clinics in Salem' }),
      approved(drafting('done', 19), { run_id: 75 }),
    ])
    renderAt()
    await card()
    const tab = screen.getByRole('navigation', { name: 'Outreach sections' })
    await waitFor(() =>
      expect(within(tab).getByRole('button', { name: /Sector Batches/ }).textContent).toBe(
        '4Sector Batches2',
      ),
    )
  })

  it('says nothing is waiting when there are no submissions', async () => {
    startGateway([])
    renderAt()
    expect(
      await screen.findByText(
        'Nothing is waiting for your approval. Leads from the Research Agent appear here before any email is drafted.',
      ),
    ).toBeTruthy()
    expect(screen.queryByRole('region', { name: /submission/i })).toBeNull()
  })

  it('says why the list is missing, and keeps the rest of the page, when the service does not answer', async () => {
    const gw = startGateway()
    gw.listFails = () => Response.json({ detail: 'outreach-agent is unavailable' }, { status: 503 })
    renderAt()
    const alert = await screen.findByText(/outreach-agent is unavailable/)
    expect(alert.closest('[role="alert"]')).toBeTruthy()
    expect(screen.getByText(/No drafts yet\. Write them on the Drafts tab first/)).toBeTruthy()
  })
})

describe('approving', () => {
  it('Approve all sends confirm and no lead_ids, then refreshes the leads, drafts and submissions', async () => {
    const gw = startGateway()
    approving(gw)
    renderAt()
    const c = await card()
    const before = gw.calls.length
    fireEvent.click(button(c, 'Approve all 22'))
    await screen.findByText(/Approved 22 by admin \(a@b\.in\) at /)

    expect(posts(gw)).toHaveLength(1)
    expect(posts(gw)[0]).toEqual({
      method: 'POST',
      path: '/submissions/73/approve',
      body: { confirm: true, actor: ACTOR },
    })
    expect('lead_ids' in (posts(gw)[0].body as object)).toBe(false)
    const after = gw.calls.slice(before)
    for (const p of ['/leads', '/drafts', '/submissions']) {
      expect(
        after.some((x) => x.method === 'GET' && x.path === p),
        `${p} is read again`,
      ).toBe(true)
    }
    // The card has turned into the approved line and offers no second approval.
    expect(screen.queryByRole('button', { name: /Approve all/ })).toBeNull()
    expect(
      screen.getByText(`Approved 22 by admin (${ACTOR}) at ${formatIST(APPROVED_AT)} · drafting 0 of 19`),
    ).toBeTruthy()
  })

  it('Review and untick lists a ticked row per lead; Approve N selected sends exactly the ticked ids', async () => {
    const gw = startGateway()
    approving(gw)
    renderAt()
    const c = await card()
    fireEvent.click(button(c, 'Review and untick'))
    expect(within(c).getAllByRole('row')).toHaveLength(23) // header + 22
    expect(button(c, 'Approve 22 selected').disabled).toBe(false)
    expect(within(c).queryByRole('button', { name: /Approve all/ })).toBeNull()

    for (const n of [3, 7])
      fireEvent.click(within(c).getByRole('checkbox', { name: `Select Organisation ${n}` }))
    expect(button(c, 'Approve 20 selected')).toBeTruthy()
    fireEvent.click(button(c, 'Approve 20 selected'))
    await screen.findByText(/Approved 20 by /)

    const body = posts(gw)[0].body as { confirm: boolean; lead_ids: number[]; actor: string }
    expect(posts(gw)).toHaveLength(1)
    expect(body.confirm).toBe(true)
    expect(body.actor).toBe(ACTOR)
    expect(body.lead_ids).toEqual(
      Array.from({ length: 22 }, (_, i) => i + 1).filter((n) => n !== 3 && n !== 7),
    )
    // The two left out are still waiting: the card stays, with the rest to decide.
    expect(button(await card(), 'Approve all 2')).toBeTruthy()
  })

  it('disables Approve when nothing is ticked', async () => {
    const gw = startGateway()
    approving(gw)
    renderAt()
    const c = await card()
    fireEvent.click(button(c, 'Review and untick'))
    fireEvent.click(within(c).getByRole('checkbox', { name: 'Select every organisation shown' }))
    expect(button(c, 'Approve 0 selected').disabled).toBe(true)
    fireEvent.click(button(c, 'Approve 0 selected'))
    expect(posts(gw)).toHaveLength(0)
    // Ticking one again enables it.
    fireEvent.click(within(c).getByRole('checkbox', { name: 'Select Organisation 5' }))
    expect(button(c, 'Approve 1 selected').disabled).toBe(false)
  })

  it('shows the evidence of every value as links that open the source in a new tab', async () => {
    const odd = [
      lead(1),
      lead(2, { email_source: null }), // an email with no source recorded
      lead(3, { phone_source: { url: 'javascript:alert(1)', fetched_at: null } }), // never a link
      lead(4, { email: null, email_source: null, phone: null, phone_source: null }),
    ]
    startGateway([submission({ total: 4, awaiting: 4, with_email: 3, phone_only: 0, leads: odd })])
    renderAt()
    const c = await card()
    fireEvent.click(button(c, 'Review and untick'))

    const email = within(c).getAllByRole('link', { name: 'email: page' })[0]
    expect(email.getAttribute('href')).toBe('https://org1.example/contact')
    expect(email.getAttribute('target')).toBe('_blank')
    expect(email.getAttribute('rel')).toBe('noopener noreferrer')
    const phone = within(c).getAllByRole('link', { name: 'phone: page' })[0]
    expect(phone.getAttribute('href')).toBe('https://org1.example/about')
    expect(phone.getAttribute('rel')).toBe('noopener noreferrer')
    expect(within(c).getAllByText(istDate(new Date(FETCHED))).length).toBeGreaterThan(0)
    // The email and phone chosen, and the website, are shown as text.
    expect(within(c).getByText('info@org1.example')).toBeTruthy()
    expect(within(c).getByText('+914420000001')).toBeTruthy()
    expect(within(c).getByText('https://org1.example/')).toBeTruthy()
    // A value without a source says so; an unsafe address is text, never a link.
    expect(within(c).getByText('email: no source recorded')).toBeTruthy()
    expect(within(c).queryByRole('link', { name: /javascript/ })).toBeNull()
    expect(c.querySelector('a[href^="javascript"]')).toBeNull()
    // Every link in the card opens safely.
    for (const a of Array.from(c.querySelectorAll('a'))) {
      expect(a.getAttribute('target')).toBe('_blank')
      expect(a.getAttribute('rel')).toBe('noopener noreferrer')
    }
  })

  it('lists what the service did not approve, and keeps the card for what is still waiting', async () => {
    const gw = startGateway()
    gw.post = () => {
      const s = gw.subs[0]
      gw.subs = [
        {
          ...s,
          awaiting: 1,
          approved: 21,
          state: 'partly_approved',
          approved_by: `admin (${ACTOR})`,
          approved_at: APPROVED_AT,
          drafting: drafting('running', 0, 19),
          leads: s.leads.map((l) => ({
            ...l,
            approval_status: l.id === 22 ? ('pending_approval' as const) : ('approved' as const),
          })),
        },
      ]
      return Response.json({
        run_id: 73,
        approved: Array.from({ length: 21 }, (_, i) => i + 1),
        skipped: [{ id: 22, why: 'no email or phone to contact' }],
        already: 0,
        approved_by: `admin (${ACTOR})`,
        approved_at: APPROVED_AT,
        drafting: drafting('running', 0, 19),
        state: 'partly_approved',
      })
    }
    renderAt()
    fireEvent.click(button(await card(), 'Approve all 22'))
    const note = await screen.findByText(/Approved 21\. Not approved: lead 22: no email or phone to contact/)
    expect(note.closest('[role="status"]')).toBeTruthy()
    expect(button(await card(), 'Approve all 1')).toBeTruthy()
  })
})

describe('rejecting', () => {
  it('needs a second, confirming click, and Cancel sends nothing', async () => {
    const gw = startGateway()
    rejecting(gw)
    renderAt()
    const c = await card()
    fireEvent.click(button(c, 'Reject'))
    expect(posts(gw)).toHaveLength(0)
    expect(within(c).getByText(/Reject all 22 organisations\?/)).toBeTruthy()
    fireEvent.click(button(c, 'Cancel'))
    expect(posts(gw)).toHaveLength(0)
    expect(button(c, 'Reject')).toBeTruthy()

    fireEvent.click(button(c, 'Reject'))
    fireEvent.click(button(c, 'Confirm reject'))
    await screen.findByText(/Rejected 22/)
    expect(posts(gw)).toHaveLength(1)
    expect(posts(gw)[0]).toEqual({
      method: 'POST',
      path: '/submissions/73/reject',
      body: { confirm: true, actor: ACTOR },
    })
    expect(screen.queryByRole('button', { name: /Approve all/ })).toBeNull()
  })
})

describe('when the service refuses', () => {
  it.each([
    [409, 'Run 73 was already decided by another reviewer.'],
    [422, 'Lead 4 has no email or phone, so it cannot be approved.'],
  ])("a %i shows the service's own words and the buttons work again", async (status, detail) => {
    const gw = startGateway()
    gw.post = () => Response.json({ detail }, { status })
    renderAt()
    const c = await card()
    fireEvent.click(button(c, 'Approve all 22'))
    const alert = await within(c).findByRole('alert')
    expect(alert.textContent).toBe(detail)
    for (const name of ['Approve all 22', 'Review and untick', 'Reject'])
      expect(button(c, name).disabled).toBe(false)
    // Still waiting: nothing was approved, and the card did not change.
    expect(within(c).getByText('Nothing is drafted or sent until you approve.')).toBeTruthy()
    // The error goes away on the next try, which works.
    approving(gw)
    fireEvent.click(button(c, 'Approve all 22'))
    await screen.findByText(/Approved 22 by /)
    expect(within(c).queryByRole('alert')).toBeNull()
  })

  it('a 401 says to sign in again, and the page asks for the sign-in', async () => {
    const gw = startGateway()
    gw.post = () => Response.json({ detail: 'Not authenticated' }, { status: 401 })
    renderAt()
    fireEvent.click(button(await card(), 'Approve all 22'))
    // The shared gateway client ends the session on a 401; the page then asks for the sign-in.
    await screen.findByText('Live data unavailable')
    expect(getSession()).toBeNull()
    expect(decisionError(new ApiError('Not authenticated', 401), 'approve')).toBe('Sign in again to approve.')
    expect(decisionError(new ApiError('Not authenticated', 401), 'reject')).toBe('Sign in again to reject.')
  })

  it('says it in plain words when the gateway is busy or cannot be reached', () => {
    expect(
      decisionError(new ApiError('The server is busy. Wait a few seconds and try again.', 429), 'approve'),
    ).toBe('The server is busy. Wait a few seconds and try again.')
    expect(decisionError(new ApiError('The gateway could not be reached.', 0), 'approve')).toBe(
      'The gateway could not be reached.',
    )
    expect(decisionError('boom', 'approve')).toBe('Something went wrong.')
  })

  it('keeps every button off while a call is in flight, and sends one call only', async () => {
    const gw = startGateway()
    approving(gw)
    const answer = gw.post!
    let release!: () => void
    const held = new Promise<void>((resolve) => (release = resolve))
    gw.post = async (path, body) => {
      await held
      return answer(path, body)
    }
    renderAt()
    const c = await card()
    fireEvent.click(button(c, 'Approve all 22'))
    await waitFor(() => expect(button(c, 'Approve all 22').disabled).toBe(true))
    expect(button(c, 'Review and untick').disabled).toBe(true)
    expect(button(c, 'Reject').disabled).toBe(true)
    fireEvent.click(button(c, 'Approve all 22'))
    release()
    await screen.findByText(/Approved 22 by /)
    expect(posts(gw)).toHaveLength(1)
  })
})

describe('the drafting progress line', () => {
  it('updates in place every 3 seconds, ends when drafting is done, and stops asking', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    const gw = startGateway()
    approving(gw, drafting('running', 0, 19))
    renderAt()
    fireEvent.click(button(await card(), 'Approve all 22'))
    await settle()
    const line = screen.getByText(/drafting 0 of 19/)
    const polls = () => gets(gw, '/submissions/73')

    const set = (d: Drafting) => (gw.subs = gw.subs.map((s) => ({ ...s, drafting: d })))
    set(drafting('running', 8, 19))
    const before = polls()
    await advance(3000)
    expect(polls()).toBe(before + 1)
    expect(line.isConnected).toBe(true)
    expect(line.textContent).toBe(
      `Approved 22 by admin (${ACTOR}) at ${formatIST(APPROVED_AT)} · drafting 8 of 19`,
    )

    set(drafting('running', 14, 19))
    await advance(3000)
    expect(polls()).toBe(before + 2)
    expect(line.textContent).toMatch(/drafting 14 of 19/)

    set(drafting('done', 19, 19, { needs_review: 2 }))
    await advance(3000)
    expect(line.textContent).toMatch(/drafted 19 of 19, 2 need review/)
    const last = polls()
    await advance(9000)
    expect(polls()).toBe(last)
  })

  it('stops when drafting is done even if fewer were written than the total', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    const gw = startGateway([approved(drafting('done', 17, 19, { skipped: 2 }))])
    renderAt()
    const line = await screen.findByText(/drafted 17 of 19, 2 skipped/)
    expect(line.textContent).toContain(`Approved 22 by admin (${ACTOR})`)
    await advance(9000)
    expect(gets(gw, '/submissions/73')).toBe(0)
  })

  it('stops asking when the card goes away', async () => {
    vi.useFakeTimers({ toFake: ['setInterval', 'clearInterval'] })
    const gw = startGateway([approved(drafting('running', 2, 19))])
    const view = renderAt()
    await screen.findByText(/drafting 2 of 19/)
    // One read when it mounted, one more from the 3 s timer: the timer was alive before the card went away.
    await advance(3000)
    expect(gets(gw, '/submissions/73')).toBeGreaterThanOrEqual(2)
    view.unmount()
    const after = gets(gw, '/submissions/73')
    await advance(9000)
    expect(gets(gw, '/submissions/73')).toBe(after)
  })

  it('keeps submissions that are already approved in a collapsed list, with their progress', async () => {
    startGateway([
      submission(),
      approved(drafting('done', 19, 19), { run_id: 70, title: 'Clinics in Salem' }),
    ])
    renderAt()
    await card()
    const details = screen.getByText('Approved submissions (1)').closest('details') as HTMLDetailsElement
    expect(details.open).toBe(false)
    expect(within(details).getByText('Clinics in Salem')).toBeTruthy()
    expect(within(details).getByText(/drafted 19 of 19/)).toBeTruthy()
    // Only the waiting one is a card in the section above.
    expect(screen.getAllByRole('region', { name: /submission/i })).toHaveLength(1)
  })
})

describe('the Leads tab', () => {
  const pending = leadRow(41, 'Sunrise Hospital', { approval_status: 'pending_approval' })
  const approvedLead = leadRow(42, 'Meenakshi Clinic')

  it('shows a pending lead as Awaiting approval, and offers no draft, hand-off or WhatsApp action for it', async () => {
    const gw = startGateway([])
    gw.leads = [pending, approvedLead]
    gw.details[41] = leadDetail(41, 'Sunrise Hospital')
    renderAt('leads')
    const row = await screen.findByRole('row', { name: 'Open Sunrise Hospital' })
    expect(within(row).getByText('Awaiting approval')).toBeTruthy()
    const box = within(row).getByRole('checkbox', { name: 'Select Sunrise Hospital' }) as HTMLInputElement
    expect(box.disabled).toBe(true)
    expect(box.title).toMatch(/approve/i)

    // The approved lead is unchanged: its stage, and a box that works.
    const other = screen.getByRole('row', { name: 'Open Meenakshi Clinic' })
    expect(within(other).getByText('New')).toBeTruthy()
    expect(within(other).queryByText('Awaiting approval')).toBeNull()
    expect(
      (within(other).getByRole('checkbox', { name: 'Select Meenakshi Clinic' }) as HTMLInputElement).disabled,
    ).toBe(false)

    // "Select every lead" skips the one that is waiting.
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select every lead shown' }))
    expect(screen.getByRole('status').textContent).toContain('1')
    expect(screen.getByRole('button', { name: 'Draft emails' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Clear' }))

    // The side panel's own actions are off, and say why.
    fireEvent.click(row)
    await screen.findByRole('button', { name: 'Draft email' })
    for (const name of ['Draft email', 'Hand off', 'Route to WhatsApp']) {
      const b = screen.getByRole('button', { name }) as HTMLButtonElement
      expect(b.disabled, name).toBe(true)
      expect(b.title, name).toMatch(/awaiting approval/i)
    }
    expect(posts(gw)).toHaveLength(0)
  })

  it('says how many leads are waiting, and where to approve them', async () => {
    const gw = startGateway([])
    gw.leads = [pending, approvedLead]
    renderAt('leads')
    await screen.findByRole('row', { name: 'Open Sunrise Hospital' })
    expect(screen.getByText(/1 lead is awaiting your approval/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Open Sector Batches' }))
    expect(await screen.findByRole('heading', { name: 'Awaiting your approval' })).toBeTruthy()
  })
})
