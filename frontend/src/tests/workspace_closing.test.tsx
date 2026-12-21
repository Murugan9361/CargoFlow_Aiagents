import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { Workspace } from '../api/workspace'

const item = (id: number, kind: string, title: string, content: Record<string, unknown>, status = 'draft') =>
  ({ id, kind, title, lead_id: 'L1', content, status, decided_by: null, created_at: '2030-01-02T05:00:00' })
const mutate = vi.fn()
const decide = vi.fn()
vi.mock('../components/workspaces/ui', async (orig) => {
  const real = await orig<typeof import('../components/workspaces/ui')>()
  return {
    ...real,
    useAgentGet: (_a: string, path: string) => ({
      data: path.endsWith('drafts') ? [item(1, 'followup', 'Nudge Acme', { body: 'Checking in.' })]
        : { total: 4, waiting: 2, approved: 1, rejected: 1, approval_rate: 50, kinds: [{ name: 'proposal', value: 2 }] },
    }),
    useItems: (_a: string, kind: string) => ({
      data: kind === 'proposal' ? [item(2, 'proposal', 'Proposal: Acme', { price: 'To be added by the salesperson' })]
        : kind === 'objection' ? [item(3, 'objection', 'Too slow', { answer: 'We start in a week.' })] : [],
    }),
    useAgentPost: () => ({ mutate, isPending: false, isError: false }),
    useDecide: () => ({ mutate: decide, isPending: false }),
    useSaveItem: () => ({ mutate, isPending: false, isError: false }),
  }
})
vi.mock('../chat/ChatPanel', () => ({ ChatPanel: () => <div>chat panel</div> }))
import { AgentWorkspace } from '../components/workspaces/shell'
import { closingTabs } from '../components/workspaces/closing'

const ws: Workspace = {
  agent: 'closing', name: 'Closing Agent', number: 9, title: 'Closing Agent', subtitle: '', steps: ['Drafts a follow-up'],
  rule: { title: 'No prices', text: 'x' }, tools: [], outcome: null, inputs: [], outputs: [],
  profile: { id: 'p', name: 'Sample', languages: ['English'], scorecard: [] }, configured: true, work: { draft: 0, total: 0 },
}
const open = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
const show = () => render(<AgentWorkspace agent="closing" data={ws} tabs={closingTabs(ws)} />)

describe('Closing workspace', () => {
  afterEach(() => { cleanup(); vi.clearAllMocks() })

  it('has the tabs in order', () => {
    show()
    const names = screen.getAllByRole('button').map((b) => b.textContent)
    expect(names).toEqual(['Overview', 'Chat', 'Drafts', 'Proposals', 'Templates', 'Objection answers', 'AI assistant', 'Reports'])
  })
  it('approves a follow-up draft', () => {
    show(); open('Drafts')
    expect(screen.getByText('Nudge Acme')).toBeTruthy()
    fireEvent.click(screen.getByText('Approve'))
    expect(decide).toHaveBeenCalledWith({ id: 1, approve: true })
  })
  it('proposals keep the price for the salesperson and show a mock link', () => {
    show(); open('Proposals')
    expect(screen.getByText('To be added by the salesperson')).toBeTruthy()
    expect(screen.getByText('Mock link')).toBeTruthy()
  })
  it('lists objection answers and saves a template for approval', () => {
    show(); open('Objection answers')
    expect(screen.getByText('We start in a week.')).toBeTruthy()
    open('Templates')
    expect(screen.getByText(/No template/)).toBeTruthy()
    fireEvent.change(screen.getByPlaceholderText('Title'), { target: { value: 'Intro' } })
    fireEvent.change(screen.getByPlaceholderText('Text (no prices)'), { target: { value: 'Hello' } })
    fireEvent.submit(screen.getByRole('form', { name: 'New template' }))
    expect(mutate.mock.calls[0][0]).toEqual({ kind: 'template', title: 'Intro', content: { body: 'Hello' } })
  })
  it('reports numbers', () => {
    show(); open('Reports')
    expect(screen.getByText('50%')).toBeTruthy()
  })
})
