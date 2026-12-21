import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Workspace } from '../api/workspace'

const mutate = vi.fn()
const funnel = {
  stages: [
    { stage: 'research', leads: 10, conversion_pct: null, from: null },
    { stage: 'outreach', leads: 5, conversion_pct: 50, from: 'research' },
    { stage: 'handoff', leads: null, conversion_pct: null, from: 'qualifier' },
  ],
  nurture: 2, biggest_drop: { stage: 'outreach', from: 'research', conversion_pct: 50 }, unavailable: ['handoff'],
}
vi.mock('../components/workspaces/ui', async (orig) => {
  const real = await orig<typeof import('../components/workspaces/ui')>()
  return {
    ...real,
    useAgentGet: (_a: string, path: string) => ({
      data: path.includes('funnel') ? funnel
        : path.includes('lost') ? { rows: [{ lead_id: 'L1', from: 'calling', to: 'nurture', reason: 'no consent', status: 'sent', created_at: '2030-01-01T00:00:00' }], total: 1, by_agent: [{ name: 'calling', value: 1 }], unavailable: [] }
        : path.includes('fixes') ? [{ title: 'Weakest step: research → outreach', severity: 'high', numbers: 'Only 50% of leads reach outreach.', action: 'Review it.' }]
        : { tests: [], message: 'No A/B tests recorded yet.' },
    }),
    useAgentPost: () => ({ mutate, isPending: false }),
    useDecide: () => ({ mutate }),
    useItems: () => ({ data: [
      { id: 1, kind: 'report', title: 'Weekly report', lead_id: null, status: 'draft', decided_by: null, created_at: null, content: { text: 'Weekly funnel report', note: 'MOCK: nothing sent' } },
      { id: 2, kind: 'report', title: 'Old report', lead_id: null, status: 'approved', decided_by: 'a', created_at: null, content: { text: 'x' } },
    ] }),
  }
})
vi.mock('../components/workspaces/shell', async (orig) => ({ ...(await orig<object>()), ChatHistory: () => <div>chats</div>, Assistant: () => <div>assistant</div> }))

import { AgentWorkspace } from '../components/workspaces/shell'
import { analyticsTabs } from '../components/workspaces/analytics'

const ws = { configured: true, number: 10, title: 'Analytics', subtitle: '', inputs: [], steps: [], outputs: [], rule: { title: '', text: '', alert: false }, tools: [], outcome: '', work: { total: 0, draft: 0 }, profile: { id: 'x', name: 'Example', languages: [], scorecard: [] } } as unknown as Workspace
afterEach(() => cleanup())

describe('Analytics workspace', () => {
  const open = (label: string) => {
    render(<AgentWorkspace agent="analytics" data={ws} tabs={analyticsTabs(ws)} />)
    fireEvent.click(screen.getByRole('button', { name: label }))
  }
  it('has the tabs in order', () => {
    render(<AgentWorkspace agent="analytics" data={ws} tabs={analyticsTabs(ws)} />)
    const names = screen.getAllByRole('button').map((b) => b.textContent)
    expect(names).toEqual(['Overview', 'Chat', 'Funnel', 'A/B results', 'Lost deals', 'Fix list', 'Slack reports', 'AI assistant'])
  })
  it('funnel shows conversion and says unavailable agents are missing, not zero', () => {
    open('Funnel')
    expect(screen.getByText(/50%/, { selector: 'b' })).toBeTruthy()
    expect(screen.getByRole('status').textContent).toMatch(/missing, not zero/)
  })
  it('A/B is an honest empty state', () => {
    open('A/B results')
    expect(screen.getByText('No A/B tests recorded yet.')).toBeTruthy()
  })
  it('lost deals and fix list cite real rows', () => {
    open('Lost deals')
    expect(screen.getByText('no consent')).toBeTruthy()
    cleanup()
    open('Fix list')
    expect(screen.getByText('Only 50% of leads reach outreach.')).toBeTruthy()
  })
  it('slack reports: approve a draft, post an approved one', () => {
    open('Slack reports')
    fireEvent.click(screen.getByRole('button', { name: 'Approve' }))
    expect(mutate).toHaveBeenCalledWith({ id: 1, approve: true })
    fireEvent.click(screen.getByRole('button', { name: 'Post to Slack' }))
    expect(mutate).toHaveBeenCalledWith(2)
  })
})
