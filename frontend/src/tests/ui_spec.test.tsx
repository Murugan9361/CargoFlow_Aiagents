import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router'
import { afterEach, describe, expect, it } from 'vitest'
import { AgentFlowGraph } from '../flow/AgentFlowGraph'
import { FLOW } from '../flow/flow'

afterEach(cleanup)

function Where() {
  return <p data-testid="where">{useLocation().pathname}</p>
}

function mount() {
  return render(
    <MemoryRouter initialEntries={['/flow']}>
      <Routes>
        <Route path="/flow" element={<AgentFlowGraph />} />
        <Route path="*" element={<Where />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('UI1 the left workflow matches the flow file (and so the image)', () => {
  it('draws every node with its name and every arrow', () => {
    const { container } = mount()
    for (const node of FLOW.nodes) {
      expect(container.textContent).toContain(node.name)
      // agents open their chat; the Salesperson is a person, not an agent page
      if (node.kind !== 'human') expect(screen.getByLabelText(`Open ${node.name}`)).toBeTruthy()
    }
    expect(FLOW.nodes).toHaveLength(11)
    expect(container.querySelectorAll('.fedge')).toHaveLength(FLOW.edges.length)
    expect(FLOW.edges).toHaveLength(14)
  })
  it('shows the labelled connections', () => {
    const { container } = mount()
    const text = container.textContent ?? ''
    for (const e of FLOW.edges) if (e.label) expect(text).toContain(e.label)
  })
})

describe('UI2 clicking a node opens that agent', () => {
  it('goes to the agent page, which holds its chat', () => {
    mount()
    const node = FLOW.nodes.find((n) => n.id === 'qualifier')!
    fireEvent.click(screen.getByLabelText(`Open ${node.name}`))
    expect(screen.getByTestId('where').textContent).toBe('/agents/qualifier')
  })
})

describe('DB3 timestamps are shown in IST', () => {
  it('shows UTC times in India time whatever the browser zone is', async () => {
    const { formatIST } = await import('../lib/time')
    expect(formatIST('2026-12-18T04:30:00+00:00')).toBe('18 Dec 2026, 10:00 am IST')
    expect(formatIST('2026-12-18T14:00:00Z')).toBe('18 Dec 2026, 7:30 pm IST')
  })
})
