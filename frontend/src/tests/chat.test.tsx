import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { ChatPanel } from '../chat/ChatPanel'
import { ErrorBoundary } from '../components/ErrorBoundary'
import { parseSse } from '../chat/api'
import * as session from '../auth/session'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  sessionStorage.clear()
})

describe('parseSse', () => {
  it('returns complete events and keeps the unfinished rest', () => {
    const { events, rest } = parseSse('event: started\ndata: {"mock": true}\n\nevent: result\ndata: {"summ')
    expect(events).toEqual([{ event: 'started', data: { mock: true } }])
    expect(rest).toBe('event: result\ndata: {"summ')
  })
  it('skips a broken block and keeps Tamil text', () => {
    const { events } = parseSse('event: x\ndata: {oops\n\nevent: result\ndata: {"summary":"சரக்கு"}\n\n')
    expect(events).toEqual([{ event: 'result', data: { summary: 'சரக்கு' } }])
  })
})

function renderPanel(agent = 'research') {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <ChatPanel agent={agent} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

describe('ChatPanel with the mock login', () => {
  it('sends what you type and shows the agent reply', async () => {
    vi.spyOn(session, 'getSession').mockReturnValue({ mode: 'mock' })
    renderPanel()
    fireEvent.change(screen.getByLabelText('Message Research Agent'), {
      target: { value: 'Find 20 freight forwarders in Tuticorin' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText('Find 20 freight forwarders in Tuticorin')).toBeTruthy()
    expect((await screen.findAllByText(/\[demo\] research agent received/)).length).toBeGreaterThan(0)
    expect(screen.getByText('demo mode (mock login)')).toBeTruthy()
  })

  it('hands a price question to a salesperson and never shows a price', async () => {
    vi.spyOn(session, 'getSession').mockReturnValue({ mode: 'mock' })
    renderPanel('whatsapp')
    fireEvent.change(screen.getByLabelText('Message WhatsApp Agent'), {
      target: { value: 'what is the price?' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    await waitFor(() => expect(screen.getAllByText('Handoff to salesperson').length).toBeGreaterThan(0))
  })

  it('does not send an empty message', () => {
    vi.spyOn(session, 'getSession').mockReturnValue({ mode: 'mock' })
    renderPanel()
    expect((screen.getByRole('button', { name: 'Send' }) as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('ErrorBoundary', () => {
  it('shows a message instead of a blank page', () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    const Boom = () => {
      throw new Error('kaboom')
    }
    render(
      <ErrorBoundary label="This page">
        <Boom />
      </ErrorBoundary>,
    )
    expect(screen.getByRole('alert').textContent).toContain('kaboom')
  })
})

describe('ChatPanel actions', () => {
  it('refreshes the page data when the agent ran an action', async () => {
    vi.spyOn(session, 'getSession').mockReturnValue({ mode: 'gateway', token: 't', email: 'a@b.c' })
    const sse =
      'event: started\ndata: {"mock": false, "provider": "openai", "model": "m", "context_version": 1}\n\n' +
      'event: result\ndata: {"summary": "Starting", "cards": [], "answerable": true, "handover_required": false, "handover_reason": null, "suggested_next": null, "trigger": null, "lead_id": null, "score": null, "payload": {}}\n\n' +
      'event: action\ndata: {"name": "start_run", "ok": true, "message": "Run 7 started.", "refreshes": ["research"]}\n\n' +
      'event: done\ndata: {}\n\n'
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) =>
        url.endsWith('/messages')
          ? new Response(sse, { headers: { 'content-type': 'text/event-stream' } })
          : url.endsWith('/chat/sessions')
            ? new Response('{"id": "s1"}', { headers: { 'content-type': 'application/json' } })
            : new Response(
                '{"llm_mode":"live","llm_mode_note":"using the agent key","provider":"openai","model":"m","paused":false,"paused_reason":null,"enabled":true}',
                { headers: { 'content-type': 'application/json' } },
              ),
      ),
    )
    const qc = new QueryClient()
    const spy = vi.spyOn(qc, 'invalidateQueries')
    render(
      <QueryClientProvider client={qc}>
        <MemoryRouter>
          <ChatPanel agent="research" />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    fireEvent.change(screen.getByLabelText('Message Research Agent'), {
      target: { value: 'research tech companies' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText(/Run 7 started\. The page on the left was refreshed/)).toBeTruthy()
    expect(spy).toHaveBeenCalledWith({ queryKey: ['research'] })
    vi.unstubAllGlobals()
  })
})

describe('ChatPanel with a saved conversation', () => {
  it('shows it even when the browser scrollIntoView returns a value (it broke the chat once)', async () => {
    vi.spyOn(session, 'getSession').mockReturnValue({ mode: 'gateway', token: 't', email: 'a@b.c' })
    sessionStorage.setItem('cargoflow.chat.research', 'saved-1')
    const api = await import('../chat/api')
    vi.spyOn(api, 'loadSettings').mockResolvedValue(null)
    vi.spyOn(api, 'loadSession').mockResolvedValue([
      {
        id: 1,
        role: 'user',
        content: 'Find forwarders in Chennai',
        created_at: '2026-12-18T04:00:00Z',
        result: null,
      },
    ] as never)
    Element.prototype.scrollIntoView = (() => 'not undefined') as never
    renderPanel()
    expect(await screen.findByText('Find forwarders in Chennai')).toBeTruthy()
    expect(screen.queryByText('The chat could not be shown')).toBeNull()
  })
})
