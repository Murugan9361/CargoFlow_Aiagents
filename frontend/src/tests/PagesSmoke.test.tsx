/**
 * Every page loads without an error in the console and without a "could not be shown" card: the ten agent pages
 * and the nine main pages. Each is opened through the real routes of the app, in strict mode.
 *
 * This is the demo sign-in, with its built-in sample data and no gateway to reach. The same pages are opened against
 * the real gateway and its real data in the browser smoke run that goes with this suite (see the report); the Research
 * page's own states against a gateway are in ResearchHooks.test.tsx.
 */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { AGENTS } from '../api/agents'
import { App } from '../App'
import { clearSession, setSession } from '../auth/session'
import { rootOptions } from '../rootOptions'

const MAIN: [string, string][] = [
  ['Dashboard', '/'],
  ['Leads', '/leads'],
  ['Pipeline', '/pipeline'],
  ['Handoff queue', '/handoffs'],
  ['Agent flow', '/flow'],
  ['Approvals', '/approvals'],
  ['Compliance', '/compliance'],
  ['Knowledge base', '/knowledge-base'],
  ['Settings', '/settings'],
]
const PAGES: [string, string][] = [...MAIN, ...AGENTS.map((a): [string, string] => [`${a.name} (/agents/${a.id})`, `/agents/${a.id}`])]

let errors: ReturnType<typeof vi.spyOn>

beforeEach(() => {
  errors = vi.spyOn(console, 'error').mockImplementation(() => {})
  vi.spyOn(console, 'warn').mockImplementation(() => {})
  // jsdom has no layout: the charts ask for a size observer.
  vi.stubGlobal('ResizeObserver', class { observe() {} unobserve() {} disconnect() {} })
  Element.prototype.scrollIntoView = () => {}
})
afterEach(() => {
  cleanup()
  clearSession()
  sessionStorage.clear()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

async function visit(path: string) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } })
  render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={[path]}>
        <App />
      </MemoryRouter>
    </QueryClientProvider>,
    { reactStrictMode: true, onCaughtError: rootOptions.onCaughtError },
  )
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 150))
  })
}

const consoleErrors = () => errors.mock.calls.map((call: unknown[]) => call.map(String).join(' ').slice(0, 300))

function expectLoaded() {
  expect(screen.queryAllByText(/could not be shown/).map((e) => e.textContent)).toEqual([])
  expect(consoleErrors()).toEqual([])
  // The page drew something of its own, not only the sidebar: words, or the spinner of a page still loading.
  const main = document.querySelector('main')
  expect((main?.textContent?.trim().length ?? 0) > 0 || !!main?.querySelector('[role=status]')).toBe(true)
}

describe('with the demo sign-in', () => {
  beforeEach(() => {
    setSession({ mode: 'mock' })
    // No gateway is reachable: a page that needs one must say so, and must not fall over.
    vi.stubGlobal('fetch', async () => {
      throw new TypeError('network down')
    })
  })
  it.each(PAGES)('%s', async (_name, path) => {
    await visit(path)
    expectLoaded()
  })
})
