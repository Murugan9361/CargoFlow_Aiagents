import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { gateway } from '../api/client'
import { LeadCard, type Progress } from '../components/LeadProgress'

const lead = (id: number, name: string): Progress => ({
  id,
  name,
  phone: `9190000000${String(id).padStart(2, '0')}`,
  language: 'en',
  state: 'call_requested',
  created_at: '2026-12-18T10:00:00',
  updated_at: '2026-12-18T10:00:00',
  sources: ['ad_agent'],
  steps: ['done', 'done', 'done', 'done', 'skipped', 'done'],
  destination: 'calling',
  note: 'Lead agreed to a call',
  label: 'Sent to Calling',
  need: 'Sea freight',
  budget: null,
  timeline: null,
  consent: true,
  followup_consent: null,
  interest: 'high',
  summary: 'Exports garments.',
  next_step: null,
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('LeadProgress', () => {
  it('opens WhatsApp with the written message', async () => {
    vi.spyOn(gateway, 'send').mockResolvedValue({ text: 'Hello Asha & team' } as never)
    render(
      <QueryClientProvider client={new QueryClient()}>
        <LeadCard lead={lead(1, 'Asha')} />
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByText('Write WhatsApp message'))
    const link = await screen.findByText('Open in WhatsApp')
    expect(link.getAttribute('href')).toBe('https://wa.me/919000000001?text=Hello%20Asha%20%26%20team')
  })

  it('passes a lead on by hand only after the owner confirms', async () => {
    const send = vi.spyOn(gateway, 'send').mockResolvedValue({} as never)
    const confirm = vi.spyOn(window, 'confirm').mockReturnValueOnce(false).mockReturnValue(true)
    render(
      <QueryClientProvider client={new QueryClient()}>
        <LeadCard lead={lead(1, 'Asha')} />
      </QueryClientProvider>,
    )
    fireEvent.click(await screen.findByText('Pass to Handoff Agent'))
    expect(send).not.toHaveBeenCalled()
    fireEvent.click(screen.getByText('Pass to Handoff Agent'))
    await vi.waitFor(() =>
      expect(send).toHaveBeenCalledWith('POST', '/api/whatsapp/conversations/1/pass', {
        to: 'handoff',
        confirmed: false,
      }),
    )
    expect(confirm).toHaveBeenCalledTimes(2)
  })

  it('shows the six stages and where the lead went', () => {
    render(
      <QueryClientProvider client={new QueryClient()}>
        <LeadCard lead={lead(1, 'Asha')} />
      </QueryClientProvider>,
    )
    expect(screen.getByLabelText('Follow-up: not needed')).toBeTruthy()
    expect(screen.getByText('Lead agreed to a call')).toBeTruthy()
    expect(screen.getByText('Hot lead')).toBeTruthy()
    expect(screen.getByText('Exports garments.')).toBeTruthy()
  })
})
