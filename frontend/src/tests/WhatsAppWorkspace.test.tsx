import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { gateway } from '../api/client'
import { LEAD_FILTER_KEY } from '../api/whatsapp'
import type { Progress } from '../components/LeadProgress'
import { WhatsAppWorkspace } from '../components/WhatsAppWorkspace'

const lead = (id: number, name: string, state: string, updated: Date): Progress => ({
  id,
  name,
  state,
  phone: `91900000000${id}`,
  language: 'en',
  updated_at: updated.toISOString(),
  created_at: updated.toISOString(),
  sources: ['ad_agent'],
  steps: ['done', 'done', 'done', 'done', 'now', 'todo'],
  destination: state === 'call_requested' ? 'calling' : null,
  note: null,
  label: state,
  need: null,
  budget: null,
  timeline: null,
  consent: true,
  followup_consent: null,
  interest: null,
  summary: null,
  next_step: null,
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('WhatsAppWorkspace', () => {
  it('opens on the chat grouped by day, then shows the group of leads picked in the menu', async () => {
    const now = new Date()
    vi.spyOn(gateway, 'pending').mockImplementation((path: string) =>
      Promise.resolve(
        (path.endsWith('/progress')
          ? [
              lead(1, 'Asha', 'call_requested', now),
              lead(2, 'Bala', 'declined', new Date(now.getTime() - 86_400_000)),
            ]
          : {}) as never,
      ),
    )
    const client = new QueryClient()
    render(
      <QueryClientProvider client={client}>
        <WhatsAppWorkspace reports={<p>charts</p>} drafts={null} />
      </QueryClientProvider>,
    )
    expect(screen.getByRole('button', { name: /Chat$/ }).getAttribute('aria-current')).toBe('page')
    expect(await screen.findByRole('region', { name: 'Conversation' })).toBeTruthy()

    const open = (name: RegExp) => fireEvent.click(screen.getByRole('button', { name }))
    const today = await screen.findByRole('region', { name: /^Today/ })
    expect(today.textContent).toContain('Asha')
    expect(today.textContent).not.toContain('Bala')
    expect(screen.getByRole('region', { name: /^Yesterday/ }).textContent).toContain('Bala')
    expect(screen.queryByRole('region', { name: 'Before' })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Today/ })).toBeNull()

    open(/^Not interested/)
    expect(screen.getByText('Not interested (1)')).toBeTruthy()

    open(/Dashboard/)
    expect(screen.getByText('Stages reached')).toBeTruthy()

    act(() => {
      client.setQueryData(LEAD_FILTER_KEY, { status: 'declined', language: 'any', asked: 1 })
    })
    expect(await screen.findByText('Lead details (1)')).toBeTruthy()
  })

  it('counts new leads by when they arrived and opens them', async () => {
    const ago = (days: number) => new Date(Date.now() - days * 86_400_000)
    vi.spyOn(gateway, 'pending').mockImplementation((path: string) =>
      Promise.resolve(
        (path.endsWith('/progress')
          ? [ago(0), ago(1), ago(10), ago(100), ago(400)].map((d, i) => lead(i + 1, `L${i + 1}`, 'trucks', d))
          : {}) as never,
      ),
    )
    render(
      <QueryClientProvider client={new QueryClient()}>
        <WhatsAppWorkspace reports={null} drafts={null} />
      </QueryClientProvider>,
    )
    await screen.findByRole('region', { name: 'Conversation' })
    fireEvent.click(screen.getByRole('button', { name: /Dashboard/ }))
    const tiles = screen.getByRole('region', { name: 'New leads' })
    const names = [...tiles.querySelectorAll('button span')].map((s) => s.textContent)
    expect(names).toEqual(['Today', 'Yesterday', 'Last 30 days', 'Last 1 year'])
    for (const [label, count] of [
      ['Today', 1],
      ['Yesterday', 1],
      ['Last 30 days', 3],
      ['Last 1 year', 4],
    ] as const) {
      fireEvent.click(screen.getByRole('button', { name: /Dashboard/ }))
      fireEvent.click(within(screen.getByRole('region', { name: 'New leads' })).getByText(label))
      expect(screen.getByText(`New leads · ${label} (${count})`)).toBeTruthy()
    }
  })

  it('sends a test message as the lead and lets the agent answer', async () => {
    vi.spyOn(gateway, 'pending').mockImplementation((path: string) =>
      Promise.resolve(
        (path.endsWith('/progress')
          ? [lead(1, 'Asha', 'trucks', new Date())]
          : path.endsWith('/settings')
            ? { enabled: true }
            : { messages: [{ id: 1, direction: 'out', sender: 'agent', text: 'Hello Asha' }] }) as never,
      ),
    )
    const send = vi.spyOn(gateway, 'send').mockResolvedValue({} as never)
    render(
      <QueryClientProvider client={new QueryClient()}>
        <WhatsAppWorkspace reports={null} drafts={null} />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Hello Asha')).toBeTruthy()
    expect(await screen.findByRole('switch')).toBeTruthy()

    fireEvent.change(screen.getByLabelText('Message'), { target: { value: ' We have 5 trucks ' } })
    await act(async () => {
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    })
    expect(send).toHaveBeenCalledWith(
      'POST',
      '/api/whatsapp/webhook/mock',
      { phone: '919000000001', text: 'We have 5 trucks' },
      60_000,
    )
  })

  it('asks before the owner takes a chat over', async () => {
    vi.spyOn(gateway, 'pending').mockImplementation((path: string) =>
      Promise.resolve((path.endsWith('/progress') ? [lead(1, 'Asha', 'trucks', new Date())] : {}) as never),
    )
    const send = vi.spyOn(gateway, 'send').mockResolvedValue({} as never)
    const confirm = vi.spyOn(window, 'confirm').mockReturnValue(false)
    render(
      <QueryClientProvider client={new QueryClient()}>
        <WhatsAppWorkspace reports={null} drafts={null} />
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Reply myself' }))
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'Hi' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(confirm).toHaveBeenCalled()
    expect(send).not.toHaveBeenCalled()
  })
})
