import type { ReactNode } from 'react'
import { Area, AreaChart, Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useDashboard } from '../api/queries'
import { Kpi } from '../components/Kpi'
import { PageHead } from '../components/PageHead'
import { Empty, ErrorState, Loading } from '../components/States'
import { WhatsAppPanel } from '../components/WhatsAppPanel'
import { chart, color } from '../design/tokens'

const tick = { fontSize: chart.fontSize, fill: color.mute }
const tooltip = {
  contentStyle: { background: color.card, borderColor: color.line, color: color.ink },
  cursor: { fill: color.bg },
}

function Bars({ data, label }: { data: { name: string; leads: number }[]; label: string }) {
  return (
    <div
      className="chartbox"
      role="img"
      aria-label={`${label}: ${data.map((d) => `${d.name} ${d.leads}`).join(', ')}`}
    >
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={data} layout="vertical" margin={chart.margin}>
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
            dataKey="leads"
            name="Leads"
            fill={color.teal}
            barSize={chart.barSize}
            radius={[0, chart.barRadius, chart.barRadius, 0]}
            label={{ position: 'right', fontSize: chart.fontSize, fill: color.ink }}
            isAnimationActive={false}
          />
        </BarChart>
      </ResponsiveContainer>
    </div>
  )
}

const Panel = ({ title, children }: { title: string; children: ReactNode }) => (
  <section className="card">
    <h3>{title}</h3>
    {children}
  </section>
)

export function Dashboard() {
  const query = useDashboard()
  const d = query.data
  return (
    <>
      <PageHead title="Dashboard" subtitle="Cargoflow sales automation · sample data" />
      <div className="stack">
        <WhatsAppPanel />
      </div>
      {query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : !d ? (
        <Empty>No pipeline activity yet. Numbers appear here once leads enter the pipeline.</Empty>
      ) : (
        <>
          <div className="kpis">
            <Kpi label="Leads in pipeline" value={d.totals.leads} note="Forwarders, CHAs, NVOCCs, 3PLs" />
            <Kpi label="Qualified (70+)" value={d.totals.qualified} note="Ready for a salesperson" />
            <Kpi label="Demos booked" value={d.totals.demos} note="Including leads now in closing" />
            <Kpi label="Cost per lead" value={`₹${d.totals.costPerLeadInr}`} note="Ad spend ÷ ad leads" />
          </div>
          <div className="stack">
            <div className="grid2">
              <Panel title="Funnel: leads that reached each stage">
                <Bars label="Funnel" data={d.funnel.map((f) => ({ name: f.stage, leads: f.leads }))} />
              </Panel>
              <Panel title="Demos booked by week">
                <div
                  className="chartbox"
                  role="img"
                  aria-label={`Demos booked by week: ${d.demosByWeek.map((w) => `${w.week} ${w.demos}`).join(', ')}`}
                >
                  <ResponsiveContainer width="100%" height="100%">
                    <AreaChart data={d.demosByWeek} margin={chart.margin}>
                      <XAxis dataKey="week" tick={tick} axisLine={false} tickLine={false} />
                      <YAxis
                        width={chart.valueAxisWidth}
                        allowDecimals={false}
                        tick={tick}
                        axisLine={false}
                        tickLine={false}
                      />
                      <Tooltip {...tooltip} />
                      <Area
                        dataKey="demos"
                        name="Demos"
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
              </Panel>
            </div>
            <div className="grid2">
              <Panel title="Leads by city">
                <Bars label="Leads by city" data={d.byCity.map((c) => ({ name: c.city, leads: c.leads }))} />
              </Panel>
              <Panel title="Cost per lead by channel">
                <div className="tablewrap">
                  <table className="tb fit">
                    <thead>
                      <tr>
                        <th scope="col">Channel</th>
                        <th scope="col" className="r">
                          Leads
                        </th>
                        <th scope="col" className="r">
                          Cost per lead
                        </th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.costPerLead.map((c) => (
                        <tr key={c.channel}>
                          <td>{c.channel}</td>
                          <td className="r">{c.leads}</td>
                          <td className="r">₹{c.costInr}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </Panel>
            </div>
          </div>
        </>
      )}
    </>
  )
}
