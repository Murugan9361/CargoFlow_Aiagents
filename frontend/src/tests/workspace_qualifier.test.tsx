import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Workspace } from '../api/workspace'

vi.mock('../components/workspaces/qualifier_data', () => ({
  useScoreRows: () => ({ data: [
    { id: 2, lead_id: 'L1', total: 82, route: 'handoff', track: null, factors: {}, unknown: [], notes: '', previous: [30], source: 'calling', trigger: '', created_at: '2030-01-02T05:00:00' },
    { id: 1, lead_id: 'L1', total: 30, route: 'nurture', track: 'long_nurture', factors: {}, unknown: [], notes: '', previous: [], source: 'whatsapp', trigger: '', created_at: '2030-01-01T05:00:00' }] }),
  useScoreStats: () => ({ data: { total: 2, average: 56, waiting: 1, by_route: [{ name: 'To Handoff', value: 1 }], per_day: [] } }),
  useRules: () => ({ data: { profile: { id: 'p', name: 'Sample' }, thresholds: { hand_over: 70, nurture: 40 },
    scorecard: [{ key: 'fit', label: 'Business fit', weight: 60, hint: 'matches the ICP' }, { key: 'pain', label: 'Pain', weight: 40, hint: '' }],
    routes: [{ band: '70 to 100', to: 'handoff', track: null, text: 'Goes to Handoff' }] } }),
  useScoreLead: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
  useQInbox: () => ({ data: { items: [{ id: 1, lead_id: 'W1', from: 'calling', reason: 'x', received_at: '', payload: { summary: 'Lead asked about timing' }, status: 'waiting' }] } }),
  useSendTo: () => ({ mutate: vi.fn(), isPending: false, isError: false }),
  useOverride: () => ({ mutate: vi.fn(), isPending: false, isError: false, isSuccess: false }),
}))
vi.mock('../components/workspaces/ui', async (orig) => ({ ...(await orig<object>()), useAgentGet: () => ({ data: [] }) }))
vi.mock('../chat/ChatPanel', () => ({ ChatPanel: () => <div>chat panel</div> }))
import { AgentWorkspace } from '../components/workspaces/shell'
import { qualifierTabs } from '../components/workspaces/qualifier'

const ws = { agent: 'qualifier', name: 'Qualifier Agent', number: 6, title: 'Q', subtitle: '', steps: ['Scores'], rule: { title: 'r', text: 'x' },
  tools: [], outcome: null, inputs: [], outputs: [], profile: { id: 'p', name: 'Sample', languages: [], scorecard: [] }, configured: true, work: { draft: 0, total: 0 } } as unknown as Workspace
const open = (tab: string) => {
  render(<QueryClientProvider client={new QueryClient()}><AgentWorkspace agent="qualifier" data={ws} tabs={qualifierTabs(ws)} /></QueryClientProvider>)
  fireEvent.click(screen.getByRole('button', { name: tab }))
}
afterEach(cleanup)

describe('Qualifier workspace', () => {
  it('has the tabs in order', () => {
    open('Scored leads')
    const names = screen.getAllByRole('button').slice(0, 8).map((b) => b.textContent)
    expect(names).toEqual(['Overview', 'Chat', 'Scored leads', 'Score history', 'Scorecard', 'Routing rules', 'AI assistant', 'Reports'])
  })
  it('lists scored leads with filters and source', () => {
    open('Scored leads')
    expect(screen.getByText('Handoff Agent')).toBeTruthy()
    expect(screen.getByText('Calling')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Below 40' }))
    expect(screen.queryByText('Handoff Agent')).toBeNull()
  })
  it('chat shows the breakdown, actions and waiting leads', () => {
    open('Chat')
    expect(screen.getByText(/Score 82 \/ 100/)).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Send to Handoff' })).toBeTruthy()
    expect(screen.getByRole('button', { name: /Override score/ })).toBeTruthy()
    expect(screen.getByText(/not scored yet/)).toBeTruthy()
  })
  it('shows score history with old and new', () => {
    open('Score history')
    expect(screen.getByText('Score history: L1')).toBeTruthy()
    expect(screen.getByText('Every score and its reason is kept. Rescoring never overwrites history.')).toBeTruthy()
  })
  it('shows scorecard and routing rules', () => {
    open('Scorecard')
    expect(screen.getByText('matches the ICP')).toBeTruthy()
    expect(screen.getByText('Weights total 100')).toBeTruthy()
    cleanup()
    open('Routing rules')
    expect(screen.getByText('Manual override')).toBeTruthy()
  })
  it('reports the week and bands', () => {
    open('Reports')
    expect(screen.getByText('Leads scored this week')).toBeTruthy()
    expect(screen.getByText('Leads by score band')).toBeTruthy()
  })
})
