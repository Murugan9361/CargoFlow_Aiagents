import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { gateway } from '../api/client'
import { AgentContent } from '../components/AgentContent'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

describe('AgentContent', () => {
  it('turns an unanswered question into a draft and approves it', async () => {
    vi.spyOn(gateway, 'pending').mockImplementation((path: string) =>
      Promise.resolve(
        (path.endsWith('/faqs')
          ? {
              faqs: [{ id: 1, question: 'Do you ship to Dubai?', answer: 'Yes.', approved: false }],
              unanswered: ['Do you handle customs?'],
            }
          : []) as never,
      ),
    )
    const send = vi.spyOn(gateway, 'send').mockResolvedValue({} as never)
    render(
      <QueryClientProvider client={new QueryClient()}>
        <AgentContent />
      </QueryClientProvider>,
    )

    fireEvent.click(await screen.findByText('Do you handle customs?'))
    expect((screen.getByLabelText('Question') as HTMLInputElement).value).toBe('Do you handle customs?')

    fireEvent.click(screen.getByText('Approve'))
    await vi.waitFor(() =>
      expect(send).toHaveBeenCalledWith(
        'PUT',
        '/api/whatsapp/faqs/1',
        expect.objectContaining({ approved: true }),
      ),
    )
  })
})
