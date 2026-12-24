import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { clearSession, setSession } from '../auth/session'
import { ChatPanel } from '../chat/ChatPanel'

afterEach(() => {
  cleanup()
  clearSession()
  vi.unstubAllGlobals()
  sessionStorage.clear()
  localStorage.clear()
})

const STARTERS = ['Collect the data from research', 'Show events']

function renderChat() {
  return render(
    <QueryClientProvider client={new QueryClient()}>
      <MemoryRouter>
        <ChatPanel agent="outreach" noDemo followUpButtons={STARTERS} />
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

const sse = (events: [string, unknown][]) =>
  events.map(([name, data]) => `event: ${name}\ndata: ${JSON.stringify(data)}\n\n`).join('')

const REPLY = {
  summary: '3 leads arrived from Research run 73. 3 still need a draft. Draft emails?',
  cards: [],
  answerable: true,
  handover_required: false,
  handover_reason: null,
  suggested_next: null,
  trigger: null,
  lead_id: null,
  score: null,
  payload: {},
  follow_ups: ['Draft emails', 'Show events', 'Open the Research Agent'],
}

/** The gateway, stubbed in these tests only. `answers` are the message streams, one per message sent. */
function stubGateway(opts: { note?: string; mode?: string; answers: string[]; test?: unknown }) {
  const sent: string[] = []
  const calls: string[] = []
  const answers = [...opts.answers]
  const fetch = vi.fn(async (url: string, init?: RequestInit) => {
    const path = new URL(url, 'http://gw').pathname.replace('/api/outreach', '')
    calls.push(`${init?.method ?? 'GET'} ${path}`)
    if (path === '/agent/settings')
      return Response.json({
        llm_mode: opts.mode ?? 'live',
        llm_mode_note: opts.note ?? 'using the agent key · OpenRouter',
        provider: 'openrouter',
        model: 'anthropic/claude-sonnet-5.5',
        paused: false,
        paused_reason: null,
        enabled: true,
      })
    if (path === '/chat/sessions') return Response.json({ id: 's1' }, { status: 201 })
    if (path === '/agent/secret/test') return Response.json(opts.test ?? { ok: true, mode: 'live', message: 'ok' })
    if (path.endsWith('/messages')) {
      sent.push(JSON.parse(String(init?.body)).content)
      return new Response(answers.shift() ?? '', { status: 200 })
    }
    return Response.json([])
  })
  vi.stubGlobal('fetch', fetch)
  return { sent, calls }
}

const say = (text: string) => {
  fireEvent.change(screen.getByLabelText('Message Outreach Agent'), { target: { value: text } })
  fireEvent.click(screen.getByRole('button', { name: 'Send' }))
}

describe('the Outreach chat', () => {
  it('names the key and the provider in its header', async () => {
    setSession({ mode: 'gateway', token: 't', email: 'a@b.in' })
    stubGateway({ answers: [] })
    renderChat()
    expect(await screen.findByText('using the agent key · OpenRouter')).toBeTruthy()
  })

  it('says plainly that no key is set and links to the key settings', async () => {
    setSession({ mode: 'gateway', token: 't', email: 'a@b.in' })
    stubGateway({
      mode: 'no_key',
      note: 'No API key is set for the Outreach Agent. Add one in the key settings.',
      answers: [],
    })
    renderChat()
    expect(await screen.findByText(/No API key is set for the Outreach Agent/)).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Set the API key' })).toBeTruthy()
  })

  it('offers starting buttons, then the buttons the agent sets from what has arrived', async () => {
    setSession({ mode: 'gateway', token: 't', email: 'a@b.in' })
    const gw = stubGateway({
      answers: [sse([['result', REPLY], ['done', {}]])],
    })
    renderChat()
    for (const label of STARTERS) expect(await screen.findByRole('button', { name: label })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Collect the data from research' }))
    expect((await screen.findAllByText(/3 leads arrived from Research run 73/)).length).toBeGreaterThan(0)
    expect(gw.sent).toEqual(['Collect the data from research'])
    expect(await screen.findByRole('button', { name: 'Draft emails' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Open the Research Agent' })).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Collect the data from research' })).toBeNull() // replaced
    expect(screen.queryByRole('button', { name: /import|upload/i })).toBeNull()
  })

  it('says what failed in plain words and offers Try again and Test connection', async () => {
    setSession({ mode: 'gateway', token: 't', email: 'a@b.in' })
    const failure = sse([
      ['error', { message: 'The model account has no credits or the request is too large. Add credits on the provider, or lower the token limit.', kind: 'payment_required' }],
      ['done', {}],
    ])
    const gw = stubGateway({
      answers: [failure, sse([['result', REPLY], ['done', {}]])],
      test: { ok: false, mode: 'live', message: 'The API key is invalid. Check the key in the agent settings.', kind: 'invalid_key' },
    })
    renderChat()
    await screen.findByText('using the agent key · OpenRouter')
    say('how many leads')
    expect(await screen.findByText(/no credits or the request is too large/)).toBeTruthy()
    expect(screen.queryByText(/HTTP/)).toBeNull() // never a bare code
    const group = await screen.findByRole('group', { name: 'The model did not answer' })
    expect(group.textContent).toContain('Try again')

    fireEvent.click(screen.getByRole('button', { name: 'Test connection' }))
    expect(await screen.findByText('The API key is invalid. Check the key in the agent settings.')).toBeTruthy()
    expect(gw.calls).toContain('POST /agent/secret/test')

    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(gw.sent).toEqual(['how many leads', 'how many leads']))
    expect((await screen.findAllByText(/3 leads arrived from Research run 73/)).length).toBeGreaterThan(0)
    expect(screen.queryByRole('group', { name: 'The model did not answer' })).toBeNull()
  })
})
