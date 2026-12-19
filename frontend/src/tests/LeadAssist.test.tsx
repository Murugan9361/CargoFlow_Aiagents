import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { gateway } from '../api/client'
import { LeadAssist } from '../components/LeadAssist'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('LeadAssist', () => {
  it('sends a win-back message only after it is written and approved', async () => {
    vi.spyOn(gateway, 'pending').mockResolvedValue([
      { id: 7, name: 'Asha', quiet_hours: 3, can_send: true },
    ] as never)
    const send = vi.spyOn(gateway, 'send').mockResolvedValue({ text: 'Shall we continue?' } as never)
    render(
      <QueryClientProvider client={new QueryClient()}>
        <LeadAssist />
      </QueryClientProvider>,
    )

    fireEvent.click(await screen.findByText('Write message'))
    expect(await screen.findByDisplayValue('Shall we continue?')).toBeTruthy()
    expect(send).toHaveBeenCalledTimes(1)

    fireEvent.click(screen.getByText('Approve and send'))
    await vi.waitFor(() =>
      expect(send).toHaveBeenCalledWith('POST', '/api/whatsapp/winback/7/send', {
        text: 'Shall we continue?',
      }),
    )
  })
})
