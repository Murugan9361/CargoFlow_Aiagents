import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { gateway } from '../api/client'
import { LeadInputs } from '../components/LeadInputs'

const lead = (id: number, name: string, source: string, consent: boolean | null) => ({
  id,
  name,
  phone: `91900000000${id}`,
  sources: [source],
  campaign_name: `Campaign ${id}`,
  consent,
  created_at: '2026-12-18T10:00:00',
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('LeadInputs', () => {
  it('filters by source, campaign and consent', async () => {
    vi.spyOn(gateway, 'pending').mockResolvedValue([
      lead(1, 'Asha', 'ad_agent', true),
      lead(2, 'Bala', 'outreach_agent', false),
    ])
    render(
      <QueryClientProvider client={new QueryClient()}>
        <MemoryRouter>
          <LeadInputs />
        </MemoryRouter>
      </QueryClientProvider>,
    )
    expect((await screen.findByText('Asha')).getAttribute('href')).toBe('/agents/whatsapp/leads/1')

    fireEvent.change(screen.getByLabelText('Search leads'), { target: { value: 'bal' } })
    expect(await screen.findByText('Lead Inputs (1)')).toBeTruthy()
    expect(screen.queryByText('Asha')).toBeNull()
    fireEvent.change(screen.getByLabelText('Search leads'), { target: { value: '' } })
    expect(await screen.findByText('Asha')).toBeTruthy()

    fireEvent.click(screen.getByText('Outreach Agent Leads'))
    expect(screen.queryByText('Asha')).toBeNull()

    fireEvent.click(screen.getByText('All Leads'))
    fireEvent.change(screen.getByLabelText('Campaign'), { target: { value: 'Campaign 1' } })
    expect(screen.queryByText('Bala')).toBeNull()

    fireEvent.change(screen.getByLabelText('Consent status'), { target: { value: 'No' } })
    expect(screen.getByText('No leads match.')).toBeTruthy()
  })
})
