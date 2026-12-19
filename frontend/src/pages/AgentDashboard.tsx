import { Area, AreaChart, Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Link, Navigate, useParams } from 'react-router'
import { AGENTS } from '../api/agents'
import { useAgentDashboard, useAgentsHealth } from '../api/queries'
import { WorkItems } from '../components/WorkItems'
import { AgentContent } from '../components/AgentContent'
import { Kpi } from '../components/Kpi'
import { LeadAssist } from '../components/LeadAssist'
import { LeadInputs } from '../components/LeadInputs'
import { LeadProgress } from '../components/LeadProgress'
import { PageHead } from '../components/PageHead'
import { Empty, ErrorState, Loading } from '../components/States'
import { WhatsAppLeads } from '../components/WhatsAppLeads'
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
          {d.live && agent.id === 'whatsapp' && (
            <div className="stack">
              <LeadAssist />
              <LeadProgress />
              <LeadInputs />
              <AgentContent />
            </div>
          )}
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
            {d.live && agent.id === 'whatsapp' ? (
              <WhatsAppLeads />
            ) : (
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
            )}
          </div>
        </>
      )}
    </>
  )
}
