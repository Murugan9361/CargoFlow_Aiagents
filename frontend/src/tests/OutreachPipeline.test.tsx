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
        source: 'Research Agent',
        verified_email: true,
        date_found: '2026-12-19T04:00:00',
        genuine: true,
        from: 'From Research run 73, approved by admin on 19 Dec',
        run_id: 73,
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
        source: 'Research Agent',
        verified_email: false,
        date_found: '2026-12-19T04:00:00',
        genuine: true,
        from: 'From Research run 73, approved by admin on 19 Dec',
        run_id: 73,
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
      email_status: 'smtp_accepted',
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
      mode: 'smtp',
      mode_reason: '',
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
        message_id: '<7@mail.test>',
        error: null,
      },
    ],
  },
  '/events': [
    {
      lead_id: 41,
      type: 'sent',
      at: '2026-12-19T04:11:00',
      detail: 'Accepted by the email provider',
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
  '/research-inbox': {
    receiving: true,
    last_event_at: '2026-12-19T04:00:00',
    leads: 2,
    by_run: [{ run_id: 73, leads: 2 }],
    undrafted: 1,
    refused: [],
  },
}

/** No email provider connected and nothing has arrived: the state of a clean install. */
const NOTHING: Record<string, unknown> = {
  '/send-queue': {
    settings: {
      ...(LIVE['/send-queue'] as { settings: Record<string, unknown> }).settings,
      sent_today: 0,
      mode: 'off',
      mode_reason: 'Real sending is switched off.',
      state: 'sending is off: no email provider is connected',
    },
    items: [],
  },
  '/research-inbox': { receiving: true, last_event_at: null, leads: 0, by_run: [], undrafted: 0, refused: [] },
}

function stubGateway(fail = false, data: Record<string, unknown> = LIVE) {
  const fetch = vi.fn(async (url: string) => {
    const path = new URL(url, 'http://gw').pathname.replace('/api/outreach', '')
    if (fail)
      return new Response(JSON.stringify({ detail: 'outreach-agent is unavailable' }), { status: 503 })
    const body = path in data ? data[path] : path === '/send-queue' || path === '/research-inbox' ? LIVE[path] : []
    return new Response(JSON.stringify(body), { status: 200 })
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

  it('says on the dashboard whether the Research Agent is connected, and offers no data-source switch', async () => {
    signIn()
    stubGateway()
    renderAt()
    expect(await screen.findByText(/Receiving from the Research Agent\./)).toBeTruthy()
    expect(screen.queryByText(/Live data from the Outreach Agent service/)).toBeNull()
    expect(screen.queryByRole('group', { name: 'Data source' })).toBeNull()
    expect(screen.queryByText(/sample|simulat/i)).toBeNull()
  })

  it('says the Research Agent is not connected when it is not', async () => {
    signIn()
    stubGateway(false, { '/research-inbox': { ...(LIVE['/research-inbox'] as object), receiving: false } })
    renderAt()
    expect(await screen.findByText(/Not receiving from the Research Agent/)).toBeTruthy()
  })

  it('shows an empty state with zeros, and a Sent card that says sending is off, on a clean install', async () => {
    signIn()
    stubGateway(false, NOTHING)
    renderAt()
    expect(await screen.findByText(/No leads yet\. Approve leads in the Research Agent/)).toBeTruthy()
    expect(screen.getByText('Nothing has arrived yet.', { exact: false })).toBeTruthy()
    expect(within(tabBar()).getAllByRole('button')[1].textContent).toBe('2Leads0')
    const sent = screen.getByText('Sent', { selector: '*' }).closest('div') as HTMLElement
    expect(within(sent).getByText('Not connected: sending is off')).toBeTruthy()
    expect(screen.queryByText(/Simulated/i)).toBeNull()
  })

  it('has no way to add a lead on the Leads tab: no import, no CSV, no file chooser', async () => {
    signIn()
    stubGateway()
    const view = renderAt('leads')
    await screen.findByText('Pixelforge Technologies')
    expect(screen.queryByRole('button', { name: /import|upload csv/i })).toBeNull()
    expect(view.container.querySelector('input[type="file"]')).toBeNull()
    expect(screen.queryByText(/CSV/)).toBeNull()
    expect(screen.getAllByText('From Research run 73, approved by admin on 19 Dec').length).toBeGreaterThan(0)
  })

  it('lists a refused Research hand-off in Events with its reason', async () => {
    signIn()
    stubGateway(false, {
      ...LIVE,
      '/events': [
        { lead_id: null, type: 'refused', at: '2026-12-19T05:00:00', detail: 'Lead refused: it is incomplete: run_id' },
      ],
    })
    renderAt('events')
    expect(await screen.findByText('Lead refused: it is incomplete: run_id')).toBeTruthy()
    expect(screen.getByText('Research hand-off')).toBeTruthy()
  })

  it('shows an Automation tab that says nothing is sent while no provider is connected', async () => {
    signIn()
    stubGateway(false, { ...LIVE, ...NOTHING })
    renderAt('automation')
    expect(await screen.findByText(/Not connected: sending is off/)).toBeTruthy()
    expect(screen.queryByText(/simulat/i)).toBeNull()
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
