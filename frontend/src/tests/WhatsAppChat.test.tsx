import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { WhatsAppChat } from '../components/WhatsAppChat'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('WhatsApp chat box', () => {
  it('sends a message as a new lead and shows the agent’s reply', async () => {
    const conversation = {
      id: 3,
      phone: '919000010000',
      name: null,
      language: 'en',
      state: 'trucks',
      updated_at: '2026-12-18T05:00:00',
      messages: [
        { id: 1, direction: 'in', sender: 'lead', text: 'Hi' },
        { id: 2, direction: 'out', sender: 'agent', text: 'How many trucks do you run?' },
      ],
    }
    const fetch = vi.fn((url: string, init?: RequestInit) =>
      Promise.resolve(
        new Response(JSON.stringify(init?.method === 'POST' || url.endsWith('/3') ? conversation : [])),
      ),
    )
    vi.stubGlobal('fetch', fetch)
    render(
      <QueryClientProvider client={new QueryClient()}>
        <WhatsAppChat />
      </QueryClientProvider>,
    )
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'Hi' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))

    expect(await screen.findByText('How many trucks do you run?')).toBeTruthy()
    const post = fetch.mock.calls.find(([, init]) => init?.method === 'POST')!
    expect(post[0]).toContain('/api/whatsapp/webhook/mock')
    expect(JSON.parse(String(post[1]!.body))).toMatchObject({ text: 'Hi' })
  })
})
