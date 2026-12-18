import { useState } from 'react'
import { AgentFlowGraph } from '../flow/AgentFlowGraph'
import { FLOW, nodeById } from '../flow/flow'
import { PageHead } from '../components/PageHead'

const modeText = { auto: 'Automatic', needs_approval: 'Needs approval' } as const

export function Flow() {
  const [selected, setSelected] = useState<string | undefined>()
  const agents = FLOW.nodes.filter((n) => n.kind === 'agent')
  return (
    <>
      <PageHead title="Agent flow" subtitle={FLOW.title} />
      <div className="card">
        <h3>How a lead travels</h3>
        <p className="mut">
          A lead can only move along an arrow. Long dashes wait for a person to approve. Short amber dashes
          are hand-overs to a salesperson: only for a price, demo, contract or person request, an upset lead,
          or two unanswered questions. Click an agent box to open it, or pick one below to light up where it
          can send a lead.
        </p>
        <div className="flowpick" role="group" aria-label="Highlight an agent">
          {agents.map((n) => (
            <button
              key={n.id}
              type="button"
              className={n.id === selected ? 'chip on' : 'chip'}
              aria-pressed={n.id === selected}
              onClick={() => setSelected(n.id === selected ? undefined : n.id)}
            >
              {n.n}. {n.name.replace(' Agent', '')}
            </button>
          ))}
        </div>
        <AgentFlowGraph selected={selected} />
      </div>
      <div className="card flowtable">
        <h3>Connections</h3>
        <div className="tablewrap">
          <table>
            <thead>
              <tr>
                <th>From</th>
                <th>To</th>
                <th>When</th>
                <th>Mode</th>
              </tr>
            </thead>
            <tbody>
              {FLOW.edges.map((e) => (
                <tr key={`${e.from}-${e.to}`}>
                  <td>{nodeById(e.from)?.name}</td>
                  <td>{nodeById(e.to)?.name}</td>
                  <td>
                    {e.kind === 'escalation' ? `only for ${e.label}` : e.label || 'always'}
                    {e.note ? <small className="mut"> · {e.note}</small> : null}
                  </td>
                  <td>{e.kind === 'escalation' ? 'Hand over at once' : modeText[e.mode]}</td>
                </tr>
              ))}
              <tr>
                <td>Analytics Agent</td>
                <td>Slack</td>
                <td>every Monday, read-only</td>
                <td>Never changes a lead</td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </>
  )
}
