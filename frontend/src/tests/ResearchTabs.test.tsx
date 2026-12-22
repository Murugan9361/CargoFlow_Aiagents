/** RM1-RM3, RM8, TAB1-TAB3 and CHAT4-CHAT5: the Research Agent page, its three tabs and its chat box. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { clearSession, setSession } from '../auth/session'
import { Research } from '../pages/Research'

const settings = {
  llm_mode: 'live',
  llm_mode_note: 'using the agent key',
  provider: 'anthropic',
  model: 'claude-sonnet-5-5',
  paused: false,
  paused_reason: null,
  enabled: true,
}
const finished = {
  id: 7,
  status: 'completed',
  alert: null,
  query: { what: 'hospitals', city: 'Chennai' },
  started_at: '2026-12-18T05:00:00Z',
  finished_at: '2026-12-18T05:01:00Z',
}
let requests: string[]
let sessions: number

beforeEach(() => {
  requests = []
  sessions = 0
  vi.stubGlobal('fetch', async (input: string, init?: RequestInit) => {
    const url = new URL(input)
    requests.push(`${init?.method ?? 'GET'} ${url.pathname}`)
    const path = url.pathname.replace('/api/research', '')
    if (init?.method === 'POST' && path === '/chat/sessions') return Response.json({ id: `s${++sessions}` }, { status: 201 })
    if (init?.method === 'POST') return new Response('event: done\ndata: {}\n\n')
    switch (path) {
      case '/agent/settings':
        return Response.json(settings)
      case '/mode':
        return Response.json({ mode: 'web', missing: [] })
      case '/runs':
        return Response.json([finished])
      case '/history':
        return Response.json({
          searches: [{ ...finished, results: 0 }],
          totals: { searches: 1, organisations: 0, verified: 0, partial: 0, unverified: 0, rejected: 0, approved: 0, sent: 0 },
        })
      case '/runs/7/report':
        return Response.json({ recorded: false, found: [], known: [] })
      case '/results':
        return Response.json({ items: [], total: 0, page: 1, page_size: 100, approved_unsent: [] })
      default:
        return Response.json([])
    }
  })
  setSession({ mode: 'gateway', token: 'test', email: 'test@example.test' })
})

afterEach(() => {
  cleanup()
  clearSession()
  sessionStorage.clear()
  localStorage.clear()
  vi.unstubAllGlobals()
})

function show(initial = '/agents/research') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter initialEntries={['/agents', initial]} initialIndex={1}>
        <Routes>
          <Route path="/agents" element={<p>All agents list</p>} />
          <Route path="/agents/research" element={<Research />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}
const tabs = () => within(screen.getByRole('navigation', { name: 'Research Agent views' })).getAllByRole('button')
const box = async () => {
  const el = await screen.findByLabelText<HTMLTextAreaElement>('Message Research Agent')
  await waitFor(() => expect(el.disabled).toBe(false))
  return el
}

describe('RM: the tab bar and the chat header', () => {
  it('RM1 shows exactly Chat, Dashboard and Search History', async () => {
    show()
    await box()
    expect(tabs().map((t) => t.textContent?.trim())).toEqual(['Chat', 'Dashboard', 'Search History'])
    expect(screen.queryByRole('button', { name: /AI Agent/ })).toBeNull()
  })

  it('RM2 opens on Chat', async () => {
    show()
    await box()
    expect(tabs()[0].getAttribute('aria-current')).toBe('page')
    expect(await screen.findByRole('tablist', { name: 'Research stages' })).toBeTruthy()
  })

  it('RM3 says nothing about a desktop agent, a mouse, a keyboard or a script to run, on any tab', async () => {
    show()
    await box()
    const gone = /desktop agent|mouse|keyboard|run\.bat|agent activity|offline|on this computer/i
    for (const name of ['Chat', 'Dashboard', 'Search History']) {
      fireEvent.click(screen.getByRole('button', { name }))
      await screen.findByLabelText('Chat with Research Agent')
      expect(document.body.textContent ?? '').not.toMatch(gone)
    }
  })

  it('RM8 reads "Chat with Research Agent" and "using the agent key", and asks what to research first', async () => {
    show()
    await box()
    expect(await screen.findByText('Chat with Research Agent')).toBeTruthy()
    expect(await screen.findByText('using the agent key')).toBeTruthy()
    expect(screen.getByText(/What would you like me to research\?/)).toBeTruthy()
    expect(screen.queryByText(/what to do on this computer/i)).toBeNull()
  })
})

describe('TAB: navigation', () => {
  it('TAB1 keeps the chat box and the open step when switching tabs and coming back', async () => {
    show()
    const input = await box()
    fireEvent.change(input, { target: { value: 'find hotels' } })
    fireEvent.click(await screen.findByRole('tab', { name: /Verify/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Dashboard' }))
    await screen.findByRole('region', { name: 'Dashboard' })
    fireEvent.click(screen.getByRole('button', { name: 'Chat' }))
    expect((await box()).value).toBe('find hotels')
    expect((await screen.findByRole('tab', { name: /Verify/ })).getAttribute('aria-selected')).toBe('true')
  })

  it('TAB2 every tab is a real button, so Tab and Enter reach it; a reload keeps the selected tab', async () => {
    const first = show()
    await box()
    expect(tabs().every((t) => t.tagName === 'BUTTON' && !t.hasAttribute('tabindex'))).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Search History' }))
    await screen.findByRole('region', { name: 'Search History' })
    first.unmount() // a reload: the page is built again from nothing
    show()
    await box()
    expect(await screen.findByRole('region', { name: 'Search History' })).toBeTruthy()
  })

  it('TAB3 "← All agents" returns to the agents list', async () => {
    show()
    await box()
    fireEvent.click(screen.getByRole('link', { name: '← All agents' }))
    expect(await screen.findByText('All agents list')).toBeTruthy()
  })
})

describe('CHAT: the box', () => {
  it('CHAT4 Send is disabled when the box is empty; Enter sends; Shift+Enter does not', async () => {
    show()
    const input = await box()
    const send = screen.getByRole('button', { name: 'Send' }) as HTMLButtonElement
    expect(send.disabled).toBe(true)
    fireEvent.change(input, { target: { value: 'find hospitals' } })
    expect(send.disabled).toBe(false)
    fireEvent.keyDown(input, { key: 'Enter', shiftKey: true })
    expect(requests.some((r) => r === 'POST /api/research/chat/sessions')).toBe(false)
    fireEvent.keyDown(input, { key: 'Enter' })
    await waitFor(() => expect(requests).toContain('POST /api/research/chat/sessions'))
  })

  it('CHAT5 "New chat" starts a new session and clears the conversation', async () => {
    show()
    const input = await box()
    fireEvent.change(input, { target: { value: 'find hospitals' } })
    fireEvent.keyDown(input, { key: 'Enter' })
    await waitFor(() => expect(sessions).toBe(1))
    fireEvent.click(screen.getByRole('button', { name: 'New chat' }))
    await waitFor(() => expect(screen.queryByText('find hospitals')).toBeNull())
    const again = await box()
    fireEvent.change(again, { target: { value: 'find hotels' } })
    fireEvent.keyDown(again, { key: 'Enter' })
    await waitFor(() => expect(sessions).toBe(2))
  })
})
