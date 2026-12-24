/**
 * The Research page must never stop with "Rendered fewer hooks than expected" (React error 300) or its twin,
 * "Rendered more hooks than during the previous render" (error 310). React counts the hooks a component calls and
 * throws on any render that calls a different number than the render before it, in development and in
 * production alike. So a test that renders in strict mode, through every state and every change between states,
 * and sees no throw, no "could not be shown" card and no hooks message in the console, has checked that the hook
 * count stayed the same on every transition.
 */
import { cleanup, fireEvent, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import {
  batch,
  broken,
  CHAT,
  consoleErrors,
  gate,
  mount,
  ready,
  refresh,
  resultRow,
  rowView,
  RUN,
  settle,
  snapshot,
  stages,
  startServer,
  stopServer,
  totals,
  type Server,
} from './researchHarness'

// Every state x every stage x every tab, in strict mode, is slow when the whole suite is running at once.
vi.setConfig({ testTimeout: 60_000 })

let server: Server
let errors: ReturnType<typeof vi.spyOn>

beforeEach(() => {
  server = startServer()
  errors = vi.spyOn(console, 'error').mockImplementation(() => {})
})
afterEach(() => {
  cleanup()
  stopServer()
  vi.restoreAllMocks()
})

const HOOKS = /fewer hooks|more hooks|Invalid hook call|Rendered .* hooks/i
const hookErrors = () => consoleErrors(errors).filter((line) => HOOKS.test(line))
/** Nothing broke: no card, no hooks message, no error React caught on the way. */
const healthy = () => {
  expect(broken().map((el) => el.textContent)).toEqual([])
  expect(hookErrors()).toEqual([])
}

const running = (over = {}) => ({
  ...snapshot({
    status: 'running',
    finished: false,
    stage: 'discover',
    stages: stages(['done', 'running', 'pending', 'pending', 'pending']),
    gate: undefined,
    rows: [],
    summary: null,
    counts: { organisations: 3, with_contact: 0, verified: 0, duplicates_removed: 0, approved: 0, sent: 0 },
    progress: { stage: 'discover', text: 'Looking at 12 websites' },
  }),
  ...over,
})
const runningRun = { ...RUN, status: 'running', stage: 'discover', finished_at: null }

/** Every state of the page that was asked for. Each sets the server up as that state would look. */
const STATES: [string, (s: Server) => void][] = [
  ['empty: no chat yet', (s) => { sessionStorage.removeItem(CHAT); s.runs = {} }],
  ['running', (s) => { s.runs.s1 = [runningRun]; s.snaps[7] = running() }],
  [
    'failed',
    (s) => {
      s.runs.s1 = [{ ...RUN, status: 'failed', stage: 'verify', alert: 'The model could not be reached.' }]
      s.snaps[7] = snapshot({ status: 'failed', stage: 'verify', alert: 'The model could not be reached.', stages: stages(['done', 'done', 'failed', 'pending', 'pending']), gate: undefined, rows: [] })
    },
  ],
  ['failed at the Outreach stage', (s) => { s.snaps[7] = snapshot({ stages: stages(['done', 'done', 'done', 'done', 'failed']), gate: gate({ state: 'failed', label: 'Not sent', note: 'Request failed (500)' }) }) }],
  ['sending to Outreach', (s) => { s.snaps[7] = snapshot({ stages: stages(['done', 'done', 'done', 'done', 'running']), gate: gate({ state: 'sending', label: 'Sending' }) }) }],
  ['awaiting approval', () => {}],
  ['approved, not sent yet', (s) => { s.snaps[7] = snapshot({ gate: gate({ state: 'approved', label: 'Approved', approved_by: 'owner', approved_at: '2026-12-22T06:00:00Z' }) }) }],
  [
    'nothing to send',
    (s) => {
      s.snaps[7] = snapshot({
        stages: stages(['done', 'done', 'done', 'done', 'skipped']),
        counts: { organisations: 4, with_contact: 0, verified: 0, duplicates_removed: 0, approved: 0, sent: 0 },
        rows: [1, 2, 3, 4].map((n) => rowView(n, { verified: false, email: null, phone: null, reason: 'There is no email or phone.' })),
        gate: gate({ state: 'nothing_to_send', label: 'Nothing to send', ready: 0, ready_ids: [], emails: 0, phones: 0, open: false }),
      })
      s.results[7] = [1, 2, 3, 4].map((n) => resultRow(n, { verification: 'unverified', email: null, phone: null, blocked_reason: 'There is no email or phone.' }))
    },
  ],
  [
    'batches complete, 0 verified',
    (s) => {
      const batches = [batch(1, { verified: 0, ready: 0 }), batch(2, { state: 'collecting', rows: 3, verified: 0, ready: 0 })]
      s.snaps[7] = snapshot({
        batches,
        rows: [1, 2, 3, 4].map((n) => rowView(n, { verified: false, batch: 1, email: null, phone: null })),
        gate: gate({ ready: 0, ready_ids: [], batches }),
      })
    },
  ],
  [
    'batches with verified rows',
    (s) => {
      const batches = [batch(1), batch(2, { state: 'collecting', rows: 3, verified: 1, ready: 1 }), batch(3, { state: 'waiting', rows: 0, verified: 0, ready: 0 })]
      s.snaps[7] = snapshot({ batches, rows: [1, 2, 3, 4].map((n) => rowView(n, { batch: 1 })), gate: gate({ batches }) })
    },
  ],
  [
    'submitted to Outreach',
    (s) => {
      s.snaps[7] = snapshot({
        stages: stages(['done', 'done', 'done', 'done', 'done']),
        counts: { organisations: 4, with_contact: 4, verified: 4, duplicates_removed: 1, approved: 4, sent: 4 },
        rows: [1, 2, 3, 4].map((n) => rowView(n, { review_status: 'approved', sent_at: '2026-12-22T06:05:00Z' })),
        gate: gate({ state: 'sent', label: 'Sent to Outreach', sent: 4, open: false, approved_by: 'owner', approved_at: '2026-12-22T06:00:00Z', sent_at: '2026-12-22T06:05:00Z' }),
      })
      s.results[7] = [1, 2, 3, 4].map((n) => resultRow(n, { review_status: 'approved', handoff: 'sent', handoff_at: '2026-12-22T06:05:00Z' }))
    },
  ],
  [
    'a past run opened from Search History',
    (s) => {
      s.history = { searches: [{ ...RUN, results: 4 }], totals: { ...totals, searches: 1, organisations: 4, verified: 4 } }
      sessionStorage.setItem('research.tab', JSON.stringify({ view: 'history', open: 7 }))
    },
  ],
  [
    'an old record: no stages, no gate, no counts',
    (s) => {
      // What a search from before these fields existed looks like: the page falls back on the run's own line.
      s.snaps[7] = { run_id: 7, session_id: 's1', status: 'completed', started_at: null, finished: true, query: null }
      s.reports[7] = { recorded: false, found: [], known: [] }
      s.results[7] = [{ id: 1, company: 'Old Clinic', result: 'Enriched', found_at: '2025-01-01' }]
      s.runs.s1 = [{ id: 7, status: 'completed', alert: null, query: null, started_at: '2025-01-01T00:00:00Z', finished_at: null }]
    },
  ],
  [
    'an old record: stages but no funnel, gate, batches, counts or rows',
    (s) => {
      s.snaps[7] = {
        run_id: 7,
        session_id: 's1',
        status: 'completed',
        stage: null,
        alert: null,
        query: { organisation_type: 'hospitals', place: null, city: 'Chennai', count: 10 },
        started_at: '2025-01-01T00:00:00Z',
        stages: stages(['done', 'done', 'done', 'done', 'pending']),
        finished: true,
        summary: null,
      }
      s.reports[7] = { recorded: false, found: [], known: [] }
      s.results[7] = [{ id: 1, company: 'Old Clinic', result: 'Enriched', found_at: '2025-01-01' }]
    },
  ],
  [
    '100 rows',
    (s) => {
      const all = Array.from({ length: 100 }, (_, i) => i + 1)
      const batches = [batch(1, { rows: 50, size: 50, verified: 40, ready: 40 }), batch(2, { rows: 50, size: 50, verified: 38, ready: 38 })]
      s.snaps[7] = snapshot({
        query: { organisation_type: 'hospitals', place: null, city: 'Chennai', count: 100 },
        counts: { organisations: 100, with_contact: 80, verified: 78, duplicates_removed: 4, approved: 0, sent: 0 },
        rows: all.map((n) => rowView(n, { batch: n <= 50 ? 1 : 2 })),
        gate: gate({ ready: 78, ready_ids: all.slice(0, 78), batches }),
        batches,
      })
      s.results[7] = all.map((n) => resultRow(n))
    },
  ],
]

const STAGES = ['query', 'discover', 'verify', 'review', 'outreach'] as const
const VIEWS = ['Dashboard', 'Search History', 'Chat'] as const
const views = () => within(screen.getByRole('navigation', { name: 'Research Agent views' }))

describe('every state of the Research page, in strict mode', () => {
  beforeEach(() => sessionStorage.setItem(CHAT, 's1'))

  it.each(STATES)('%s: no stage and no tab breaks it', async (_name, set) => {
    set(server)
    mount()
    await ready()
    healthy()
    for (const key of STAGES) {
      const tab = document.getElementById(`tab-${key}`)
      if (!tab) continue // the empty state still draws all five; an old record may not
      fireEvent.click(tab)
      await settle()
      healthy()
    }
    for (const name of VIEWS) {
      fireEvent.click(views().getByRole('button', { name }))
      await settle()
      healthy()
    }
  })
})

describe('changes between states', () => {
  beforeEach(() => sessionStorage.setItem(CHAT, 's1'))

  it('empty -> running -> failed', async () => {
    server.runs.s1 = []
    const { client } = mount()
    await ready()
    healthy()
    server.runs.s1 = [runningRun]
    server.snaps[7] = running()
    await refresh(client)
    expect(await screen.findByRole('heading', { level: 2, name: /Hospitals in Adyar, Chennai/ })).toBeTruthy()
    healthy()
    server.runs.s1 = [{ ...RUN, status: 'failed', stage: 'verify', alert: 'The model could not be reached.' }]
    server.snaps[7] = snapshot({ status: 'failed', stage: 'verify', alert: 'The model could not be reached.', stages: stages(['done', 'done', 'failed', 'pending', 'pending']), gate: undefined, rows: [] })
    await refresh(client)
    healthy()
  })

  it('running -> awaiting approval -> sending -> submitted to Outreach', async () => {
    server.runs.s1 = [runningRun]
    server.snaps[7] = running()
    const { client } = mount()
    await ready()
    healthy()
    for (const next of [
      snapshot(),
      snapshot({ stages: stages(['done', 'done', 'done', 'done', 'running']), gate: gate({ state: 'sending', label: 'Sending' }) }),
      snapshot({ stages: stages(['done', 'done', 'done', 'done', 'done']), gate: gate({ state: 'sent', label: 'Sent to Outreach', sent: 4, open: false }) }),
    ]) {
      server.runs.s1 = [RUN]
      server.snaps[7] = next
      fireEvent.click(document.getElementById('tab-outreach')!)
      await refresh(client)
      healthy()
    }
  })

  it('run A -> run B from Search History, and back', async () => {
    const other = { ...RUN, id: 8, query: { what: 'colleges', city: 'Madurai', limit: 10 } }
    server.history = { searches: [{ ...RUN, results: 4 }, { ...other, results: 2 }], totals: { ...totals, searches: 2 } }
    server.snaps[8] = snapshot({ run_id: 8, query: { organisation_type: 'colleges', place: null, city: 'Madurai', count: 10 } })
    server.results[8] = [resultRow(1), resultRow(2)]
    sessionStorage.setItem('research.tab', JSON.stringify({ view: 'history' }))
    mount()
    await ready()
    for (const name of [/Hospitals in Adyar, Chennai/, /Colleges in Madurai/, /Hospitals in Adyar, Chennai/]) {
      fireEvent.click(await screen.findByRole('button', { name }))
      await settle()
      healthy()
      fireEvent.click(await screen.findByRole('button', { name: /All searches/ }))
      await settle()
      healthy()
    }
  })

  it('chat -> dashboard -> history -> chat, repeatedly, with a run on screen', async () => {
    mount()
    await ready()
    for (let round = 0; round < 2; round++) {
      for (const name of VIEWS) {
        fireEvent.click(views().getByRole('button', { name }))
        await settle()
        healthy()
      }
    }
  })

  it('a run, then New chat, then the chat opens the run again', async () => {
    const { client } = mount()
    await ready()
    fireEvent.click(await screen.findByRole('button', { name: 'New chat' }))
    await settle()
    healthy()
    sessionStorage.setItem(CHAT, 's1')
    await refresh(client)
    healthy()
  })
})

/** The page's own requests. A held one is loading; a failed one is an error; both end, and the page goes on. */
const ENDPOINTS: [string, RegExp][] = [
  ['server mode', /^\/mode/],
  ['the chat session’s runs', /^\/runs\?/],
  ['the run’s snapshot', /^\/runs\/7$/],
  ['the run’s report', /^\/runs\/7\/report/],
  ['the saved results', /^\/results/],
  ['the approval gate', /^\/runs\/7\/gate/],
  ['the history', /^\/history/],
  ['the chat session', /^\/chat\/sessions/],
]
/** Which stage the page follows decides which dashboard it draws, and each draws different hooks. */
const FOLLOWING: [string, (s: Server) => void][] = [
  ['Outreach followed', (s) => { s.snaps[7] = snapshot({ stages: stages(['done', 'done', 'done', 'done', 'running']), gate: gate({ state: 'sending', label: 'Sending' }) }) }],
  ['Review followed (a finished run)', () => {}],
  ['Discover followed (a running run)', (s) => { s.runs.s1 = [runningRun]; s.snaps[7] = running() }],
]

describe('every data hook: loading -> loaded -> error -> loaded again', () => {
  beforeEach(() => sessionStorage.setItem(CHAT, 's1'))

  for (const [following, set] of FOLLOWING) {
    it.each(ENDPOINTS)(`${following}: %s`, async (_name, pattern) => {
      set(server)
      server.hold = [pattern]
      const { client } = mount()
      await ready({ loading: pattern.source.includes('mode') }) // loading
      healthy()
      server.hold = []
      server.release() // loaded
      await settle()
      healthy()
      server.fail = [pattern]
      await refresh(client) // error
      healthy()
      server.fail = []
      await refresh(client) // loaded again
      healthy()
    })
  }
})

describe('the Outreach stage when a refresh fails (the reported crash, React error 300)', () => {
  beforeEach(() => sessionStorage.setItem(CHAT, 's1'))

  it('shows that panel’s own error and a Retry, not "This page could not be shown", and recovers', async () => {
    const { client } = mount()
    await ready()
    server.fail = [/^\/runs\/7\/report/]
    fireEvent.click(document.getElementById('tab-outreach')!)
    await settle()
    healthy()
    const alert = await screen.findByText(/gateway hiccup/)
    expect(alert.closest('[role=alert]')).toBeTruthy()
    server.fail = []
    fireEvent.click(within(alert.closest('[role=alert]') as HTMLElement).getByRole('button', { name: 'Retry' }))
    await settle()
    healthy()
    expect(screen.queryByText(/gateway hiccup/)).toBeNull()
    await refresh(client)
    healthy()
  })

  it('does not stop when the saved list fails to load while the run is being followed to Outreach', async () => {
    server.snaps[7] = snapshot({ stages: stages(['done', 'done', 'done', 'done', 'running']), gate: gate({ state: 'sending', label: 'Sending' }) })
    server.fail = [/^\/results/]
    const { client } = mount()
    await ready()
    healthy()
    server.fail = []
    await refresh(client)
    healthy()
  })
})

describe('a gateway answer of the wrong shape', () => {
  beforeEach(() => sessionStorage.setItem(CHAT, 's1'))

  it('does not take the page down: the history answer is a list, not an object', async () => {
    server.history = [] as unknown as Server['history']
    mount()
    await ready()
    healthy()
    for (const name of VIEWS) {
      fireEvent.click(views().getByRole('button', { name }))
      await settle()
      expect(screen.queryAllByText('This page could not be shown')).toEqual([])
    }
  })
})
