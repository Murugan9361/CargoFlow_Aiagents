import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import * as api from '../chat/api'
import { WorkItems } from '../components/WorkItems'

const draft: api.WorkItem = {
  id: 4,
  kind: 'email_sequence',
  title: 'Emails: Acme Freight',
  lead_id: null,
  content: { subject: 'Hello' },
  status: 'draft',
  decided_by: null,
  created_at: null,
}

function mount() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  render(
    <QueryClientProvider client={client}>
      <WorkItems agent="outreach" />
    </QueryClientProvider>,
  )
}

describe('WorkItems', () => {
  afterEach(() => {
    cleanup()
    vi.restoreAllMocks()
  })

  it('shows nothing when the agent made nothing', async () => {
    vi.spyOn(api, 'loadWorkItems').mockResolvedValue([])
    mount()
    await Promise.resolve()
    expect(screen.queryByText('Made in chat')).toBeNull()
  })

  it('lets a person approve a draft', async () => {
    vi.spyOn(api, 'loadWorkItems').mockResolvedValue([draft])
    const decide = vi.spyOn(api, 'decideWorkItem').mockResolvedValue({ ...draft, status: 'approved' })
    mount()
    expect(await screen.findByText('Emails: Acme Freight')).toBeTruthy()
    expect(screen.getByText('Waiting for approval')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }))
    await vi.waitFor(() => expect(decide).toHaveBeenCalledWith('outreach', 4, true))
  })
})
