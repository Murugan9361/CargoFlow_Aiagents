import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Workspace } from '../api/workspace'

const leads = [
  { lead_id: 'A', company: 'Ready Co', contact: '', language: '', track: 'normal', step: 1, next_send_at: '2030-01-02T05:00:00', status: 'active', consent: true, source: 'calling', last_reply: '' },
  { lead_id: 'B', company: 'Slow Co', contact: '', language: '', track: 'long', step: 0, next_send_at: null, status: 'opted_out', consent: null, source: 'qualifier', last_reply: '' },
]
const msgs = [
  { id: 1, lead_id: 'A', content: 'Checking in with a short update', day: 3, work_item_id: 9, status: 'draft', sent_at: null },
  { id: 2, lead_id: 'A', content: 'Approved note', day: 5, work_item_id: 10, status: 'approved', sent_at: null },
]
const data: Record<string, unknown> = {
  '/nurture/leads': leads,
  '/nurture/messages': msgs,
  '/nurture/replies': [{ id: 1, lead_id: 'A', text: 'Can I get a demo?', routed_to: 'handoff', trigger: 'asks_demo', at: '2030-01-02T05:00:00' }],
  '/nurture/opt-outs': [{ id: 1, lead_id: 'B', reason: 'Not interested', at: '2030-01-02T05:00:00' }],
  '/nurture/stats': { leads: 2, active: 1, long_track: 1, sent: 4, waiting_approval: 1, replies: 1, reply_rate: 25, opt_outs: 1,
    by_status: [{ name: 'active', value: 1 }], by_track: [], replies_by_route: [{ name: 'handoff', value: 1 }], adapter: 'MOCK adapter: nothing was really sent' },
}
const decide = vi.fn()
vi.mock('../components/workspaces/ui', async (orig) => ({
  ...(await orig<typeof import('../components/workspaces/ui')>()),
  useAgentGet: (_a: string, path: string, empty: unknown) => ({ data: data[path] ?? empty }),
  useAgentPost: () => ({ mutate: vi.fn(), isPending: false, isError: false, data: undefined }),
  useDecide: () => ({ mutate: decide, isPending: false }),
}))
vi.mock('../chat/ChatPanel', () => ({ ChatPanel: () => <div>chat panel</div> }))

import { nurtureTabs } from '../components/workspaces/nurture'

const ws = {} as Workspace
const tab = (id: string) => nurtureTabs(ws).find((t) => t.id === id)!.render()
afterEach(cleanup)

describe('Nurture workspace', () => {
  it('has the tabs from the design, in order', () => {
    expect(nurtureTabs(ws).map((t) => t.label)).toEqual(['Chat', 'Schedules', 'Content', 'Replies', 'Opt-outs', 'AI assistant', 'Reports'])
  })
  it('schedules shows track, consent and the mock note', () => {
    render(tab('schedules'))
    expect(screen.getByText('Ready Co')).toBeTruthy()
    expect(screen.getByText('Long nurture')).toBeTruthy()
    expect(screen.getByText(/Mock sending/)).toBeTruthy()
  })
  it('content approves a draft by its work item', () => {
    render(tab('content'))
    fireEvent.click(screen.getByText('Approve'))
    expect(decide).toHaveBeenCalledWith({ id: 9, approve: true })
  })
  it('replies show where each went', () => {
    render(tab('replies'))
    expect(screen.getByText('Human (Handoff)')).toBeTruthy()
  })
  it('opt-outs list the reason', () => {
    render(tab('optouts'))
    expect(screen.getByText('Not interested')).toBeTruthy()
  })
  it('reports show real counts and the mock label', () => {
    render(tab('reports'))
    expect(screen.getByText('25% of sent')).toBeTruthy()
    expect(screen.getByText(/MOCK adapter/)).toBeTruthy()
  })
})
