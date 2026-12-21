import { Link } from 'react-router'
import type { FlowInput, FlowOutput, Workspace } from '../api/workspace'

const count = (n: number | null) => (n === null ? null : n)

function InCard({ c }: { c: FlowInput }) {
  const link = c.agents?.length === 1 ? `/agents/${c.agents[0]}` : null
  return (
    <li className={`fw-card ${c.escalation ? 'esc' : c.external ? 'ext' : 'agent'}`}>
      <b>{link ? <Link to={link}>{c.name}</Link> : c.name}</b>
      <span className="small mut">{c.note}</span>
      {count(c.waiting) !== null && (
        <span className="fw-count" aria-label={`${c.name}: ${c.waiting} waiting, ${c.done} done`}>
          {c.waiting} waiting · {c.done} done
        </span>
      )}
    </li>
  )
}

function OutCard({ c }: { c: FlowOutput }) {
  return (
    <li className={`fw-card ${c.escalation ? 'esc' : c.agent ? 'agent' : 'ext'}`}>
      <b>{c.agent && !c.track ? <Link to={`/agents/${c.agent}`}>{c.name}</Link> : c.name}</b>
      <span className="small mut">{c.note}</span>
      {count(c.total) !== null && (
        <span className="fw-count">
          {c.total} so far{c.pending ? ` · ${c.pending} waiting for approval` : ''}
        </span>
      )}
    </li>
  )
}

/** The agent's page, laid out like its flow diagram: inputs, what it does, outputs and routes, the rule, the tools. */
export function FlowWorkspace({ data: w }: { data: Workspace }) {
  return (
    <div className="flowws">
      <p className="fw-profile small mut">
        Business profile: <b>{w.profile.name}</b>
      </p>
      <div className="fw-grid">
        <section aria-label="Inputs">
          <h4 className="fw-head">1 · Inputs</h4>
          <ul>{w.inputs.map((c) => <InCard key={c.name} c={c} />)}</ul>
        </section>
        <section aria-label="What the agent does">
          <h4 className="fw-head">2 · What the agent does</h4>
          <div className="fw-card main">
            <h3>{w.title}</h3>
            <ul className="fw-steps">{(w.steps ?? []).map((s) => <li key={s}>{s}</li>)}</ul>
          </div>
          {w.rule && (
            <div className="fw-card rule">
              <b>{w.rule.title}</b>
              <span className="small mut">{w.rule.text}</span>
              {w.rule.alert && <span className="fw-alert">{w.rule.alert}</span>}
            </div>
          )}
        </section>
        <section aria-label="Outputs and routes">
          <h4 className="fw-head">3 · Outputs &amp; routes</h4>
          <ul>{w.outputs.map((c) => <OutCard key={c.name} c={c} />)}</ul>
        </section>
      </div>
      {w.tools && (
        <div className="fw-tools" aria-label="Tools">
          <span className="fw-toolhead">Shared AI + automation layer — tools</span>
          <b>{w.tools.join('  •  ')}</b>
        </div>
      )}
      {w.outcome && <p className="fw-outcome">Outcome: {w.outcome}</p>}
    </div>
  )
}
