import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Workspace } from '../api/workspace'

const { mutate, row } = vi.hoisted(() => {
const brief = {
  company: 'Acme Ltd', contact: { name: 'Ravi', role: 'Owner', phone: '+91 98xxx', email: 'r@acme.test' }, location: 'Pune',
  score: 82, score_reasons: ['Clear need'], pains_in_their_words: ['replies are slow'], recording_link: 'not provided',
  next_step: 'Call', language: 'en', pricing: 'Not discussed by the agent. The salesperson handles pricing.',
}
const row = (lead_id: string, status: string) => ({
  lead_id, team: 'national', owner: null, status, brief, lead_message: '', deadline_at: '2030-01-02T05:00:00',
  escalate_at: '2030-01-02T05:30:00', created_at: '2030-01-02T04:50:00', picked_up_at: null, escalated_at: null,
})
  return { mutate: vi.fn(), row }
})
vi.mock('../components/workspaces/ui', async (orig) => {
  const real = await orig<typeof import('../components/workspaces/ui')>()
  const data: Record<string, unknown> = {
    '/assignments': [row('A', 'assigned'), row('B', 'escalated')],
    '/handoff/stats': { total: 2, waiting: 1, picked_up: 0, escalated: 1, pickup_minutes: 15, picked_in_time: 0, pickup_in_time_pct: null, by_owner: [{ name: 'national queue', value: 2 }], per_day: [] },
    '/handoff/rules': { timezone: 'Asia/Kolkata', work_start: '10:00', work_end: '19:00', response_minutes: 15, next_day_deadline: '10:30', escalate_after_minutes: 30, demo_minutes: 30, teams: [{ key: 'national', name: 'Sales team', members: [] }], home_region: { states: ['x'], cities: [], team: 'chennai' }, sales_head: { name: 'Sales head', slack_channel: '#h' }, slack_channel: '#n', rule_text: 'Call within 15 minutes.' },
    '/handoff/escalations': { overdue: [row('B', 'escalated')], triggered: [{ lead_id: 'A', from: 'qualifier', trigger: 'asks_price', reason: 'r', status: 'waiting', received_at: '2030-01-02T05:00:00' }] },
  }
  return { ...real, useAgentGet: (_a: string, p: string) => ({ data: data[p] }), useAgentPost: () => ({ mutate, isPending: false, isError: false }) }
})
vi.mock('../chat/ChatPanel', () => ({ ChatPanel: () => <div>chat panel</div> }))
import { AgentWorkspace } from '../components/workspaces/shell'
import { handoffTabs } from '../components/workspaces/handoff'

const ws = { agent: 'handoff', name: 'Handoff', number: 7, title: 'Handoff', subtitle: '', steps: ['s'], rule: { title: 'r', text: 't' }, tools: [], outcome: null, inputs: [], outputs: [], profile: { id: 'p', name: 'Sample', languages: ['English'], scorecard: [] }, configured: true, work: { draft: 0, total: 0 } } as unknown as Workspace
const open = (tab: string) => {
  render(<MemoryRouter><AgentWorkspace agent="handoff" data={ws} tabs={handoffTabs(ws)} /></MemoryRouter>)
  fireEvent.click(screen.getByRole('button', { name: tab }))
}
afterEach(cleanup)

describe('Handoff workspace', () => {
  it('has the tabs in order', () => {
    render(<MemoryRouter><AgentWorkspace agent="handoff" data={ws} tabs={handoffTabs(ws)} /></MemoryRouter>)
    const names = screen.getAllByRole('button').map((b) => b.textContent)
    expect(names).toEqual(['Overview', 'Chat', 'Handoff queue', 'Briefs', 'Owners and rules', 'Escalations', 'AI assistant', 'Reports'])
  })
  it('picks up a waiting lead', () => {
    open('Handoff queue')
    fireEvent.click(screen.getAllByRole('button', { name: 'Pick up' })[0])
    expect(mutate).toHaveBeenCalledWith({ lead_id: 'A', owner: undefined })
  })
  it('shows the brief in the lead’s words', () => {
    open('Briefs')
    expect(screen.getByText(/replies are slow/)).toBeTruthy()
    expect(screen.getByText('One-page brief: Acme Ltd')).toBeTruthy()
  })
  it('shows rules and escalations', () => {
    open('Owners and rules')
    expect(screen.getByText('Assignment rules')).toBeTruthy()
    cleanup()
    open('Escalations')
    fireEvent.click(screen.getByRole('button', { name: 'Check now' }))
    expect(mutate).toHaveBeenCalled()
    expect(screen.getByText('Asked about price')).toBeTruthy()
  })
  it('chat lists handoffs with a pick-up button', () => {
    open('Chat')
    expect(screen.getByText('Handoffs')).toBeTruthy()
    expect(screen.getAllByRole('button', { name: 'Pick up' }).length).toBeGreaterThan(0)
  })
  it('reports counts', () => {
    open('Reports')
    expect(screen.getByText('Handoffs this week')).toBeTruthy()
    expect(screen.getByText('By salesperson')).toBeTruthy()
  })
})
