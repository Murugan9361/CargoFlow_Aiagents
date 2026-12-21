import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { clearSession, setSession } from '../auth/session'
import { OutreachDataProvider } from '../outreach/pipeline/DataContext'
import { PipelineOutreach } from '../outreach/pipeline/PipelineOutreach'

afterEach(() => {
  cleanup()
  clearSession()
  vi.unstubAllGlobals()
  localStorage.clear()
})

const renderAt = (tab = '') =>
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter initialEntries={[`/agents/outreach${tab ? `?tab=${tab}` : ''}`]}>
        <OutreachDataProvider>
          <PipelineOutreach />
        </OutreachDataProvider>
      </MemoryRouter>
    </QueryClientProvider>,
  )
const tabBar = () => screen.getByRole('navigation', { name: 'Outreach sections' })
const signIn = () => setSession({ mode: 'gateway', token: 't', email: 'a@b.in' })

/* The gateway is stubbed in these tests only (no network). The page itself has no built-in data. */

const LIVE: Record<string, unknown> = {
  '/leads': [
    {
      id: 41,
      name: 'Anitha Raman',
      designation: 'Principal',
      organisation: 'Sunrise School',
      sector: 'School',
      city: null,
      email: 'anitha@sunrisetest.in',
      phone: null,
      whatsapp_ok: false,
      intake: 'Valid',
      intake_note: 'All required fields present.',
      outcome: 'no_reply',
      route: null,
      stage: 'no-reply',
      customer: null,
      upset: false,
      suppressed: false,
      research: {
        source: 'CSV upload',
        verified_email: false,
        date_found: '2026-12-19T04:00:00',
      },
    },
    {
      id: 42,
      name: null,
      designation: null,
      organisation: 'Pixelforge Technologies',
      sector: 'IT',
      city: 'Bengaluru',
      email: null,
      phone: null,
      whatsapp_ok: false,
      intake: 'Invalid',
      intake_note: 'business email is missing',
      outcome: 'not_sent',
      route: null,
      stage: 'leads',
      customer: null,
      upset: false,
      suppressed: false,
      research: {
        source: 'CSV upload',
        verified_email: false,
        date_found: '2026-12-19T04:00:00',
      },
    },
  ],
  '/drafts': [
    {
      id: 7,
      lead_id: 41,
      subject: 'Parent enquiries at Sunrise School',
      body: 'Dear Anitha Raman,\n\nBody text.',
      words: 98,
      personalization: 'Medium',
      status: 'ok',
      review_note: null,
      problems: [],
      facts_used: ['name', 'organisation'],
      email_status: 'simulated',
      approved_by: 'owner (a@b.in)',
      approved_at: '2026-12-19T04:10:00',
    },
  ],
  '/send-queue': {
    settings: {
      daily_limit: 30,
      sent_today: 1,
      gap_min_seconds: 30,
      gap_max_seconds: 120,
      paused: false,
      state: 'ready',
      next_send_at: null,
      mode: 'simulation',
      mode_reason: 'Cause: EMAIL_SIMULATION_MODE is true.',
      mailbox: 'outreach@cargoflow.in',
      test_recipient: 'outreach@cargoflow.in',
      imap_configured: false,
      imap_last_poll_at: null,
      imap_last_result: null,
      tracking_enabled: false,
    },
    items: [
      {
        email_id: 7,
        lead_id: 41,
        mailbox: 'outreach@cargoflow.in',
        scheduled_at: '2026-12-19T04:11:00',
        status: 'sent',
        simulated: true,
        message_id: 'simulated-1',
        error: null,
      },
    ],
  },
  '/events': [
    {
      lead_id: 41,
      type: 'sent',
      at: '2026-12-19T04:11:00',
      detail: 'Simulated send',
    },
  ],
  '/no-reply': [
    {
      lead_id: 41,
      sent_at: '2026-12-19T04:11:00',
      days_since: 0,
      next_step: 'Follow-up email in 7 days',
      note: 'x',
    },
  ],
  '/bounced': [],
  '/viewed': [],
  '/handoff': [],
  '/whatsapp': [],
}

function stubGateway(fail = false, data: Record<string, unknown> = LIVE) {
  const fetch = vi.fn(async (url: string) => {
    const path = new URL(url, 'http://gw').pathname.replace('/api/outreach', '')
    if (fail)
      return new Response(JSON.stringify({ detail: 'outreach-agent is unavailable' }), { status: 503 })
    return new Response(JSON.stringify(path === '/send-queue' ? LIVE[path] : (data[path] ?? [])), {
      status: 200,
    })
  })
  vi.stubGlobal('fetch', fetch)
  return fetch
}

describe('Outreach pipeline (live data only)', () => {
  it('loads every tab from the service and counts the badges from the loaded data', async () => {
    signIn()
    stubGateway()
    renderAt('leads')
    await screen.findByText('Pixelforge Technologies')
    const tabs = within(tabBar())
      .getAllByRole('button')
      .map((t) => t.textContent)
    // Stage badges count each lead once (No Reply 1 + Leads stage 1 = 2 leads); empty tabs show 0.
    expect(tabs).toEqual([
      '1Dashboard2',
      '2Leads2',
      '3Drafts0',
      '4Sector Batches0',
      '5Automation0',
      '6Events1',
      '7No Reply1',
      '8Bounced0',
      '9Viewed0',
      '10Handoff0',
      '11WhatsApp0',
    ])
    expect(screen.getAllByText('-').length).toBeGreaterThan(0) // missing fields show "-"
    expect(screen.getByText('business email is missing')).toBeTruthy() // invalid row with its reason
    fireEvent.click(within(tabBar()).getByRole('button', { name: /Bounced/ }))
    expect(screen.getByText(/No email has bounced/)).toBeTruthy() // empty state
    expect(within(tabBar()).getByRole('button', { name: /Bounced/ }).className).toBe('on')
  })

  it('shows the live banner on the dashboard and offers no data-source switch', async () => {
    signIn()
    stubGateway()
    renderAt()
    expect(await screen.findByText('Live data from the Outreach Agent service')).toBeTruthy()
    expect(screen.queryByRole('group', { name: 'Data source' })).toBeNull()
    expect(screen.queryByText(/sample/i)).toBeNull()
  })

  it('shows an empty state, not made-up rows, when the service has no leads', async () => {
    signIn()
    stubGateway(false, {})
    renderAt()
    expect(await screen.findByText(/No leads yet/)).toBeTruthy()
    expect(within(tabBar()).getAllByRole('button')[1].textContent).toBe('2Leads0')
  })

  it('says when live data is unavailable and offers only a retry', async () => {
    signIn()
    stubGateway(true)
    renderAt()
    expect(await screen.findByText('Live data unavailable', {}, { timeout: 3000 })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: /Sample/ })).toBeNull()
  })

  it('needs a gateway sign-in', () => {
    renderAt()
    expect(screen.getByText('Live data unavailable')).toBeTruthy()
  })

  it('has one nav bar, keeps the tab in the URL, and scrolls the tab bar instead of wrapping', async () => {
    signIn()
    stubGateway()
    renderAt('no-reply')
    await screen.findByText('Follow-up email in 7 days')
    expect(screen.getAllByRole('navigation')).toHaveLength(1)
    expect(
      within(tabBar())
        .getByRole('button', { name: /No Reply/ })
        .getAttribute('aria-current'),
    ).toBe('page')
    expect(screen.queryByText(/Classic prospect view/)).toBeNull()
  })

  it('shows the stage and the customer status of a lead, without a Watching status', async () => {
    signIn()
    const leads = (LIVE['/leads'] as Record<string, unknown>[]).map((l, i) =>
      i === 0 ? { ...l, outcome: 'viewed', stage: 'whatsapp', customer: 'Little ok' } : l,
    )
    stubGateway(false, { ...LIVE, '/leads': leads })
    renderAt('leads')
    await screen.findByText('Pixelforge Technologies')
    expect(screen.getAllByText('Little ok').length).toBeGreaterThan(0)
    expect(screen.queryByText(/Watching/)).toBeNull()
    expect(within(tabBar()).getByRole('button', { name: /WhatsApp/ }).textContent).toBe('11WhatsApp1')
  })
})
