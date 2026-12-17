import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { ResearchData, ServerMode } from '../api/research'
import { clearSession, setSession } from '../auth/session'
import { safeLink } from '../components/Verification'
import { Research } from '../pages/Research'

const field = (value: string, source_url: string) => ({ status: 'verified', value, source_url })
const realRow = {
  id: 2,
  company: 'Kaveri Freight Forwarders',
  city: 'Chennai',
  business_type: 'Forwarder',
  result: 'Enriched',
  found_at: '2026-12-17T05:00:00Z',
  evidence: {
    fields: {
      company_name: field('Kaveri Freight Forwarders', 'https://kaveri.example/about'),
      website: field('https://kaveri.example/', 'https://kaveri.example/'),
      location: field('Chennai', 'https://kaveri.example/contact'),
      address: { status: 'not_found', value: null, source_url: null },
      business_type: { status: 'unverified', value: 'Forwarder', source_url: null },
      email: field('info@kaveri.example', 'https://kaveri.example/contact'),
      phone: field('+914423456789', 'javascript:alert(1)'),
    },
  },
}
const mockRow = { ...realRow, id: 1, company: 'Made Up Couriers', evidence: null }
const data = (rows: unknown[]) => ({
  stats: {
    companies_found: rows.length,
    leads_enriched: rows.length,
    verified_contacts: 0,
    duplicates_removed: 0,
  },
  perDay: [],
  byType: [],
  recent: rows as ResearchData['recent'],
})

let server: ServerMode
let real: unknown[]
let posts: { url: string; body: string | null }[]

function respond(url: URL): unknown {
  const mode = url.searchParams.get('mode')
  const set = data(mode === 'web' ? real : [mockRow])
  switch (url.pathname.replace('/api/research', '')) {
    case '/mode':
      return server
    case '/cities':
      return ['Bengaluru', 'Chennai', 'Delhi', 'Kolkata', 'Mumbai']
    case '/runs':
      return []
    case '/stats':
      return set.stats
    case '/companies-per-day':
    case '/by-business-type':
      return []
    case '/recent':
      return set.recent
    default:
      return []
  }
}

beforeEach(() => {
  server = { mode: 'mock', missing: [] }
  real = [realRow]
  posts = []
  vi.stubGlobal(
    'ResizeObserver',
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  )
  vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
    const url = new URL(input)
    if (init?.method === 'POST') {
      posts.push({ url: url.pathname, body: (init.body as string | undefined) ?? null })
      return Response.json({ id: 9, status: 'running', alert: null, started_at: '', finished_at: null })
    }
    return Response.json(respond(url))
  })
  setSession({ mode: 'gateway', token: 'test', email: 'test@example.test' })
})

afterEach(() => {
  cleanup()
  clearSession()
  vi.unstubAllGlobals()
})

function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <Research />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
const runButton = () => screen.getByRole<HTMLButtonElement>('button', { name: 'Run research now' })
const viewReal = async () => fireEvent.click(await screen.findByRole('button', { name: 'Real companies' }))

describe('mock and real modes', () => {
  it('opens in MOCK when the server is in mock mode, with every row labelled', async () => {
    show()
    expect(await screen.findByText('MOCK')).toBeTruthy()
    expect(await screen.findByText('Made Up Couriers')).toBeTruthy()
    expect(screen.getByText('Mock, not real')).toBeTruthy()
  })

  it('opens in REAL when the server is in web mode', async () => {
    server = { mode: 'web', missing: [] }
    show()
    expect(await screen.findByText('REAL')).toBeTruthy()
    expect(await screen.findByText('Kaveri Freight Forwarders')).toBeTruthy()
  })

  it('never shows a mock company in the real view', async () => {
    real = []
    show()
    await screen.findByText('Made Up Couriers')
    await viewReal()
    expect(screen.queryByText('Made Up Couriers')).toBeNull()
    expect(await screen.findByText('No real companies have been found yet.')).toBeTruthy()
    expect(screen.queryByText('Made Up Couriers')).toBeNull()
  })

  it('never shows built-in sample companies in the real view of the demo session', async () => {
    setSession({ mode: 'mock' })
    show()
    await viewReal()
    expect(await screen.findByText('No real companies have been found yet.')).toBeTruthy()
  })

  it('has no city picker for runs in the mock view', async () => {
    show()
    await screen.findByText('MOCK')
    expect(screen.queryByLabelText('City to search')).toBeNull()
  })
})

describe('running a search', () => {
  it('a mock run works as before, without a city', async () => {
    show()
    await screen.findByText('Made Up Couriers')
    fireEvent.click(runButton())
    await waitFor(() => expect(posts).toEqual([{ url: '/api/research/runs', body: null }]))
  })

  it('a real run is blocked while the server is in mock mode', async () => {
    show()
    await viewReal()
    expect(await screen.findByText(/Real search is switched off/)).toBeTruthy()
    expect(runButton().disabled).toBe(true)
  })

  it('a real run is blocked while keys are missing', async () => {
    server = { mode: 'web', missing: ['SEARXNG_URL'] }
    show()
    expect(await screen.findByText(/Missing: SEARXNG_URL/)).toBeTruthy()
    expect(runButton().disabled).toBe(true)
  })

  it('a mock run is blocked while the server is in real mode', async () => {
    server = { mode: 'web', missing: [] }
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'Mock data' }))
    expect(await screen.findByText(/Mock runs are switched off/)).toBeTruthy()
    expect(runButton().disabled).toBe(true)
  })

  it('a real run needs a city, then sends it', async () => {
    server = { mode: 'web', missing: [] }
    show()
    const picker = await screen.findByLabelText('City to search')
    await within(picker).findByRole('option', { name: 'Kolkata' })
    expect(runButton().disabled).toBe(true)
    fireEvent.change(picker, { target: { value: 'Kolkata' } })
    fireEvent.click(runButton())
    await waitFor(() => expect(posts).toEqual([{ url: '/api/research/runs', body: '{"city":"Kolkata"}' }]))
  })
})

describe('verification and sources', () => {
  async function openSources() {
    server = { mode: 'web', missing: [] }
    show()
    fireEvent.click(await screen.findByRole('button', { name: 'View sources for Kaveri Freight Forwarders' }))
  }

  it.each([
    ['Enriched', '✓ Verified'],
    ['Needs review', 'Needs review'],
    ['Duplicate', 'Duplicate'],
  ])('a %s company is badged %s', async (result, badge) => {
    server = { mode: 'web', missing: [] }
    real = [{ ...realRow, result, company: 'Badge Test' }]
    show()
    const row = (await screen.findByText('Badge Test')).closest('tr')!
    expect(within(row).getAllByText(badge).length).toBeGreaterThan(0)
  })

  it('shows each field with its status', async () => {
    await openSources()
    const panel = document.querySelector('.evidence')!
    expect(within(panel as HTMLElement).getAllByText('Verified')).toHaveLength(5)
    expect(within(panel as HTMLElement).getAllByText('Unverified')).toHaveLength(1)
    expect(within(panel as HTMLElement).getAllByText('Not found')).toHaveLength(1)
  })

  it('links to the original page, in a new tab', async () => {
    await openSources()
    const link = screen.getByRole('link', { name: 'Source for business email' })
    expect(link.getAttribute('href')).toBe('https://kaveri.example/contact')
    expect(link.getAttribute('target')).toBe('_blank')
    expect(link.getAttribute('rel')).toBe('noopener noreferrer')
  })

  it('does not link a field that has no source', async () => {
    await openSources()
    expect(screen.queryByRole('link', { name: 'Source for address' })).toBeNull()
  })

  it('does not turn a javascript: address into a link', async () => {
    await openSources()
    expect(screen.queryByRole('link', { name: 'Source for business phone' })).toBeNull()
  })

  it('can be closed again', async () => {
    await openSources()
    fireEvent.click(screen.getByRole('button', { name: 'Hide sources for Kaveri Freight Forwarders' }))
    expect(document.querySelector('.evidence')).toBeNull()
  })

  it.each(['javascript:alert(1)', 'data:text/html,x', 'file:///etc/passwd', '', null, 'not a url'])(
    'safeLink refuses %s',
    (url) => expect(safeLink(url)).toBeNull(),
  )
})
