/** FLOW6, APP6, DASH1, HIST1 and HIST2: what the left panel and the other tabs show for real runs. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearSession, setSession } from '../auth/session'
import { Research } from '../pages/Research'

const base = { city: 'Chennai', business_type: 'hospitals', result: 'Enriched', found_at: '2026-12-18' }
const rows = [
  { ...base, id: 1, company: 'Sent Hospital', verification: 'verified', phone: '+914423456789', review_status: 'approved', handoff: 'sent', sources: ['https://a.example/'] },
  { ...base, id: 2, company: 'Open Hospital', verification: 'verified', email: 'info@open.example', sources: ['https://b.example/'] },
  { ...base, id: 3, company: 'Doubtful Clinic', verification: 'unverified', blocked_reason: 'No email or phone was found on its official website.' },
]
const run = (id: number, what: string, city: string) => ({
  id, status: 'completed', alert: null, query: { what, city },
  started_at: '2026-12-18T05:00:00Z', finished_at: '2026-12-18T05:01:00Z',
})
const history = {
  searches: [{ ...run(7, 'hospitals', 'Chennai'), results: 3 }, { ...run(5, 'schools', 'Mumbai'), results: 1 }],
  totals: { searches: 2, organisations: 4, verified: 2, partial: 0, unverified: 2, rejected: 0, approved: 1, sent: 1 },
}
let asked: URLSearchParams

beforeEach(() => {
  sessionStorage.setItem('cargoflow.chat.research', 's1')
  vi.stubGlobal('fetch', async (input: string) => {
    const url = new URL(input)
    const path = url.pathname.replace('/api/research', '')
    if (path.startsWith('/chat/sessions/')) return Response.json({ id: 's1', messages: [] })
    if (path === '/results') {
      asked = url.searchParams
      return Response.json({ items: asked.get('run') === '5' ? [rows[0]] : rows, total: 3, page: 1, page_size: 100, approved_unsent: [] })
    }
    if (path === '/agent/settings')
      return Response.json({ llm_mode: 'live', llm_mode_note: 'using the agent key', provider: 'anthropic', model: 'm', paused: false, paused_reason: null, enabled: true })
    if (path === '/mode') return Response.json({ mode: 'web', missing: [] })
    if (path === '/runs') return Response.json([run(7, 'hospitals', 'Chennai')])
    if (path === '/history') return Response.json(history)
    if (path.endsWith('/report')) return Response.json({ recorded: false, found: [], known: [] })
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
        <Research />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
const go = async (name: string) => fireEvent.click(await screen.findByRole('button', { name }))
const tile = (scope: HTMLElement, label: string) =>
  [...scope.querySelectorAll('dt')].find((dt) => dt.textContent === label)!.nextElementSibling!.textContent

describe('FLOW and APP: the left panel', () => {
  it('FLOW6 the stat cards match the table', async () => {
    show()
    const panel = await screen.findByRole('tabpanel')
    await within(panel).findByText('Open Hospital')
    expect(tile(panel, 'Organisations')).toBe(String(rows.length))
    expect(tile(panel, 'With email or phone')).toBe(String(rows.filter((r) => (r as { email?: string }).email || (r as { phone?: string }).phone).length))
    expect(tile(panel, 'Approved')).toBe('1')
    expect(tile(panel, 'Sent to Outreach')).toBe('1')
  })

  it('APP6 a sent row shows "Sent to Outreach", and a row that is not verified says it cannot be approved', async () => {
    show()
    const panel = await screen.findByRole('tabpanel')
    const sent = (await within(panel).findByText('Sent Hospital')).closest('tr')!
    expect(within(sent).getByText(/Sent to Outreach/)).toBeTruthy()
    const doubtful = within(panel).getByText('Doubtful Clinic').closest('tr')!
    expect(within(doubtful).getByText(/Cannot be approved/)).toBeTruthy()
  })
})

describe('DASH and HIST', () => {
  it('DASH1 the Dashboard counts match Search History', async () => {
    show()
    await go('Dashboard')
    const board = await screen.findByRole('region', { name: 'Dashboard' })
    await within(board).findByText('Total searches')
    const listed = history.searches.reduce((n, s) => n + s.results, 0)
    expect(tile(board, 'Total searches')).toBe(String(history.searches.length))
    expect(tile(board, 'Organisations found')).toBe(String(listed))
  })

  it('HIST1 lists every run with its request, date, count and status', async () => {
    show()
    await go('Search History')
    const table = await screen.findByRole('region', { name: 'Search History' })
    for (const s of history.searches) {
      const row = (await within(table).findByRole('button', { name: new RegExp(s.query.what, 'i') })).closest('tr')!
      expect(row.textContent).toMatch(new RegExp(`${s.query.city}.*2026.*${s.results}.*Completed`))
    }
  })

  it('HIST2 opening a past run restores its left panel and its chat', async () => {
    show()
    await go('Search History')
    await go('Schools in Mumbai')
    const history = await screen.findByRole('region', { name: 'Search History' })
    await within(history).findByText('Sent Hospital')
    expect(asked.get('run')).toBe('5')
    const chat = screen.getByRole('complementary', { name: /Chat with/ })
    await waitFor(() => expect(within(chat).getByText(/schools.*Mumbai/i)).toBeTruthy())
  })
})
