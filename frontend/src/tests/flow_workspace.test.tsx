import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router'
import { afterEach, describe, expect, it } from 'vitest'
import type { Workspace } from '../api/workspace'
import { FlowWorkspace } from '../components/FlowWorkspace'

const data: Workspace = {
  agent: 'calling',
  name: 'Calling Agent',
  number: 5,
  title: 'Calling Agent',
  subtitle: 'Follow-up call, only with consent',
  steps: ['Checks calling permission before every dial', 'Writes call summary and outcome to the CRM'],
  rule: { title: 'Calling permission check', text: 'Call only with consent.', alert: 'No permission? → Nurture / do not call' },
  tools: ['Sarvam voice', 'Google Calendar'],
  outcome: 'consented calls only',
  inputs: [
    { name: 'WhatsApp Agent', note: 'Lead said wants a call', agents: ['whatsapp'], waiting: 3, done: 1 },
    { name: 'Calendar', note: 'Free slots', external: true, waiting: null, done: null },
  ],
  outputs: [
    { name: 'Qualifier Agent', note: 'Call summary', agent: 'qualifier', total: 4, pending: 0 },
    { name: 'Handoff Agent (escalate)', note: 'Price or person', agent: 'handoff', escalation: true, total: 2, pending: 2 },
  ],
  profile: { id: 'sample_software', name: 'B2B software company (sample)', languages: ['English'], scorecard: [] },
  configured: true,
  work: { draft: 0, total: 0 },
}

describe('FlowWorkspace', () => {
  afterEach(cleanup)

  it('lays the agent out like its flow diagram', () => {
    render(<MemoryRouter><FlowWorkspace data={data} /></MemoryRouter>)
    expect(screen.getByText('1 · Inputs')).toBeTruthy()
    expect(screen.getByText('2 · What the agent does')).toBeTruthy()
    expect(screen.getByText('3 · Outputs & routes')).toBeTruthy()
    expect(screen.getByText('Checks calling permission before every dial')).toBeTruthy()
    expect(screen.getByText('No permission? → Nurture / do not call')).toBeTruthy()
    expect(screen.getByText(/B2B software company/)).toBeTruthy()
  })

  it('shows live counts, and none where there is no data source', () => {
    render(<MemoryRouter><FlowWorkspace data={data} /></MemoryRouter>)
    expect(screen.getByText('3 waiting · 1 done')).toBeTruthy()
    expect(screen.getByText('2 so far · 2 waiting for approval')).toBeTruthy()
    expect(screen.queryByText(/Calendar.*waiting/)).toBeNull()
    expect(screen.getAllByText(/waiting/).length).toBe(2) // Calendar card has no count at all
  })

  it('links the other agents and escalations', () => {
    render(<MemoryRouter><FlowWorkspace data={data} /></MemoryRouter>)
    expect(screen.getByRole('link', { name: 'Qualifier Agent' }).getAttribute('href')).toBe('/agents/qualifier')
    expect(screen.getByRole('link', { name: 'WhatsApp Agent' }).getAttribute('href')).toBe('/agents/whatsapp')
  })
})
