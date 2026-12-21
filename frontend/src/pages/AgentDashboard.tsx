import { Area, AreaChart, Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Link, Navigate, useParams } from 'react-router'
import { AGENTS } from '../api/agents'
import { useAgentDashboard, useAgentsHealth } from '../api/queries'
import type { AgentDashboard as Dashboard } from '../api/types'
import { WorkItems } from '../components/WorkItems'
import { Kpi } from '../components/Kpi'
import { PageHead } from '../components/PageHead'
import { Empty, ErrorState, Loading } from '../components/States'
import { AgentWorkspace, WORKSPACES } from '../components/workspaces'
import { CallingWorkspace } from '../components/CallingWorkspace'
import { FlowWorkspace } from '../components/FlowWorkspace'
import { WhatsAppWorkspace } from '../components/WhatsAppWorkspace'
import { useWorkspace } from '../api/workspace'
import { chart, color } from '../design/tokens'

const tick = { fontSize: chart.fontSize, fill: color.mute }
const tooltip = {
  contentStyle: { background: color.card, borderColor: color.line, color: color.ink },
  cursor: { fill: color.bg },
}

export function AgentDashboard() {
  const { id } = useParams()
  const agent = AGENTS.find((a) => a.id === id)
  const query = useAgentDashboard(id ?? '', !!agent)
  const health = useAgentsHealth()
  const flow = useWorkspace(id ?? '')
  if (!agent) return <Navigate to="/agents" replace />

  const h = health.data?.agents.find((x) => x.service === agent.service)
  const [tone, status] = !h
    ? ['tone-off', 'No data']
    : !h.healthy
      ? ['tone-bad', 'Down']
      : h.ready
        ? ['tone-ok', 'Healthy']
        : ['tone-warn', 'Not ready']
  const d = query.data

  if (agent.id === 'whatsapp' && d?.live)
    return (
      <>
        <div className="agentbar">
          <b>{agent.name}</b>
          <span className={`st ${tone}`}>{status}</span>
        </div>
        <WhatsAppWorkspace reports={<Reports data={d} />} drafts={<WorkItems agent={agent.id} />} />
      </>
    )

  const ws = flow.data
  if (ws?.configured && agent.id === 'calling')
    return (
      <>
        <div className="agentbar">
          <b>{agent.name}</b>
          <span className={`st ${tone}`}>{status}</span>
        </div>
        <CallingWorkspace data={ws} />
      </>
    )
  if (ws?.configured && WORKSPACES[agent.id])
    return (
      <>
        <div className="agentbar">
          <b>{agent.name}</b>
          <span className={`st ${tone}`}>{status}</span>
        </div>
        <AgentWorkspace agent={agent.id} data={ws} tabs={WORKSPACES[agent.id](ws)} />
      </>
    )
  if (ws?.configured)
    return (
      <>
        <Link className="back" to="/agents">
          ← All agents
        </Link>
        <PageHead title={`${ws.number ?? ''} · ${ws.title ?? agent.name}`} subtitle={ws.subtitle ?? ''} />
        <div className="agentbar">
          <span className={`st ${tone}`}>{status}</span>
          <span className="small mut">{h?.latency_ms != null ? `Health check ${Math.round(h.latency_ms)} ms` : ''}</span>
        </div>
        <FlowWorkspace data={ws} />
        {ws.work.total > 0 && (
          <details className="card">
            <summary>Made in chat ({ws.work.draft} waiting for approval)</summary>
            <WorkItems agent={agent.id} />
          </details>
        )}
      </>
    )

  return (
    <>
      <Link className="back" to="/agents">
        ← All agents
      </Link>
      <PageHead title={agent.name} subtitle={d?.subtitle ?? 'Agent dashboard'} />
      <div className="agentbar">
        <span className={`st ${tone}`}>{status}</span>
        <span className="small mut">
          {h?.latency_ms != null ? `Health check ${Math.round(h.latency_ms)} ms` : 'No latency reading'}
          {health.data && (health.data.source === 'gateway' ? ' · Live' : ' · Sample health')}
        </span>
      </div>
      <WorkItems agent={agent.id} />
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : !d ? (
        <Empty>No activity for this agent yet.</Empty>
      ) : (
        <>
          {!d.live && (
            <div className="banner" role="status">
              The numbers, charts and table below are sample data until this agent’s backend is built.
            </div>
          )}
          <Reports data={d} />
          <div className="stack">
            <section className="card">
              <h3>{d.table.title}</h3>
              <div className="tablewrap">
                <table className="tb fit">
                  <thead>
                    <tr>
                      {d.table.columns.map((c) => (
                        <th key={c} scope="col">
                          {c}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {d.table.rows.map((row) => (
                      <tr key={row.join('|')}>
                        {row.map((cell, i) => (
                          <td key={d.table.columns[i]}>{cell}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </div>
        </>
      )}
    </>
  )
}

/** The number cards and the two charts. */
function Reports({ data: d }: { data: Dashboard }) {
  return (
    <>
      <div className="kpis">
        {d.kpis.map((k) => (
          <Kpi key={k.label} {...k} />
        ))}
      </div>
      <div className="stack">
        <div className="grid2">
          <section className="card">
            <h3>{d.trend.title}</h3>
            <div
              className="chartbox"
              role="img"
              aria-label={`${d.trend.title}: ${d.trend.points.map((p) => `${p.day} ${p.value}`).join(', ')}`}
            >
              <ResponsiveContainer width="100%" height="100%">
                <AreaChart data={d.trend.points} margin={chart.margin}>
                  <XAxis dataKey="day" tick={tick} axisLine={false} tickLine={false} />
                  <YAxis width={chart.valueAxisWidth} tick={tick} axisLine={false} tickLine={false} />
                  <Tooltip {...tooltip} />
                  <Area
                    dataKey="value"
                    name="Count"
                    stroke={color.teal}
                    strokeWidth={chart.strokeWidth}
                    fill={color.teal}
                    fillOpacity={chart.areaOpacity}
                    dot={{ r: chart.dotRadius, fill: color.teal }}
                    isAnimationActive={false}
                  />
                </AreaChart>
              </ResponsiveContainer>
            </div>
          </section>
          <section className="card">
            <h3>{d.breakdown.title}</h3>
            <div
              className="chartbox"
              role="img"
              aria-label={`${d.breakdown.title}: ${d.breakdown.items.map((b) => `${b.name} ${b.value}`).join(', ')}`}
            >
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={d.breakdown.items} layout="vertical" margin={chart.margin}>
                  <XAxis type="number" hide />
                  <YAxis
                    type="category"
                    dataKey="name"
                    width={chart.labelAxisWidth}
                    tick={tick}
                    axisLine={false}
                    tickLine={false}
                    interval={0}
                  />
                  <Tooltip {...tooltip} />
                  <Bar
                    dataKey="value"
                    name="Count"
                    fill={color.teal}
                    barSize={chart.barSize}
                    radius={[0, chart.barRadius, chart.barRadius, 0]}
                    label={{ position: 'right', fontSize: chart.fontSize, fill: color.ink }}
                    isAnimationActive={false}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </section>
        </div>
      </div>
    </>
  )
}
