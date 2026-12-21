import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { gateway } from '../api/client'
import { LEAD_FILTER_KEY } from '../api/whatsapp'
import { WhatsAppLeads } from '../components/WhatsAppLeads'

const lead = (id: number, name: string, state: string, language = 'en') => ({
  id,
  phone: `91900000000${id}`,
  name,
  language,
  state,
  updated_at: '2026-12-18T10:00:00',
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('WhatsAppLeads', () => {
  it('filters when the chat asks, and clears again', async () => {
    vi.spyOn(gateway, 'pending').mockResolvedValue([
      lead(1, 'Asha', 'declined'),
      lead(2, 'Bala', 'call_requested'),
      lead(3, 'Chitra', 'declined', 'ta'),
    ])
    const client = new QueryClient()
    render(
      <QueryClientProvider client={client}>
        <WhatsAppLeads />
      </QueryClientProvider>,
    )
    expect(await screen.findByText('Bala')).toBeTruthy()

    act(() => {
      client.setQueryData(LEAD_FILTER_KEY, { status: 'declined', language: 'any' })
    })
    expect(await screen.findByText('Filtered conversations (2)')).toBeTruthy()
    expect(screen.queryByText('Bala')).toBeNull()

    fireEvent.change(screen.getByLabelText('Filter by language'), { target: { value: 'ta' } })
    expect(await screen.findByText('Filtered conversations (1)')).toBeTruthy()

    fireEvent.click(screen.getByText('Clear filter'))
    expect(await screen.findByText('Bala')).toBeTruthy()
  })
})
