import { Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { Kpi } from '../../../components/Kpi'
import { Empty } from '../../../components/States'
import { chart, color } from '../../../design/tokens'
import { useData } from '../DataContext'
import { counts, findLead, sectorsIn } from '../model'
import { Chip, PageIntro } from '../ui'

export function DashboardPage() {
  const data = useData()
  const c = counts(data)
  const sectorData = sectorsIn(data).map((s) => ({
    name: s,
    leads: data.leads.filter((l) => l.sector === s).length,
  }))
  const funnel = [
    { label: 'Leads', value: c.leads },
    { label: 'Drafted', value: c.drafted },
    { label: 'Approved', value: c.approved },
    { label: 'Sent', value: c.sent },
    { label: 'Replied or clicked', value: c.replied },
    { label: 'Handoff', value: c.handoff },
  ]
  const sentNote = data.automation.mode === 'smtp' ? 'Accepted by the email provider' : 'Not connected: sending is off'
  const inbox = data.inbox

  return (
    <div className="stack">
      <PageIntro title="Dashboard" description="Where the leads are, from research through to handoff." />
      <div className={inbox.receiving ? 'ob-note' : 'ob-note ob-note-bad'}>
        {inbox.receiving ? 'Receiving from the Research Agent.' : 'Not receiving from the Research Agent: the event stream is not connected.'}{' '}
        {inbox.leads === 0
          ? 'Nothing has arrived yet.'
          : `${inbox.leads} lead${inbox.leads === 1 ? '' : 's'} so far` +
            (inbox.lastEventAt ? `, the last at ${inbox.lastEventAt}.` : '.')}
        {inbox.refused.length > 0 && ` ${inbox.refused.length} hand-off(s) were refused: see Events.`}
      </div>

      <div className="kpis os-kpis">
        <Kpi
          label="Leads"
          value={c.leads}
          note={c.awaitingApproval > 0 ? `${c.awaitingApproval} awaiting your approval` : 'Received from the Research Agent'}
        />
        <Kpi label="Drafted" value={c.drafted} note="One email per lead" />
        <Kpi label="Approved" value={c.approved} note="Queued or sent" />
        <Kpi label="Sent" value={c.sent} note={sentNote} />
        <Kpi label="No Reply" value={c.noReply} note="Waiting" />
        <Kpi label="Bounced" value={c.bounced} note="Hard bounces suppressed" />
        <Kpi label="Replied" value={c.replied} note="Reply, click or demo" />
        <Kpi label="Handoff" value={c.handoff} note="Interested: to the Handoff Agent" />
        <Kpi label="WhatsApp" value={c.whatsapp} note="Little ok: to the WhatsApp Agent" />
        <Kpi label="Not interested" value={c.viewed} note="Suppressed (Viewed tab)" />
      </div>

      {c.leads === 0 ? (
        <Empty>No leads yet. Approve leads in the Research Agent and they arrive here.</Empty>
      ) : (
        <div className="grid2">
          <section className="card">
            <h3>Sector split</h3>
            <div
              className="chartbox"
              role="img"
              aria-label={`Leads by sector: ${sectorData.map((d) => `${d.name} ${d.leads}`).join(', ')}`}
            >
              <ResponsiveContainer width="100%" height="100%">
                <BarChart data={sectorData} layout="vertical" margin={chart.margin}>
                  <XAxis type="number" hide allowDecimals={false} />
                  <YAxis
                    type="category"
                    dataKey="name"
                    width={chart.labelAxisWidth}
                    tick={{ fontSize: chart.fontSize, fill: color.mute }}
                    axisLine={false}
                    tickLine={false}
                  />
                  <Tooltip
                    contentStyle={{
                      background: color.card,
                      borderColor: color.line,
                      color: color.ink,
                    }}
                    cursor={{ fill: color.bg }}
                  />
                  <Bar
                    dataKey="leads"
                    name="Leads"
                    fill={color.teal}
                    barSize={chart.barSize}
                    radius={[0, chart.barRadius, chart.barRadius, 0]}
                    label={{
                      position: 'right',
                      fontSize: chart.fontSize,
                      fill: color.ink,
                    }}
                    isAnimationActive={false}
                  />
                </BarChart>
              </ResponsiveContainer>
            </div>
          </section>

          <section className="card">
            <h3>Funnel</h3>
            <ol className="os-funnel" aria-label="Outreach funnel">
              {funnel.map((f) => (
                <li key={f.label}>
                  <span>
                    {f.label} <b>{f.value}</b>
                  </span>
                  <i
                    style={{
                      width: `${c.leads ? (f.value / c.leads) * 100 : 0}%`,
                    }}
                  />
                </li>
              ))}
            </ol>
          </section>
        </div>
      )}

      <section className="card">
        <h3>Research data</h3>
        {data.research.length === 0 ? (
          <Empty>Nothing has arrived from the Research Agent yet.</Empty>
        ) : (
          <div className="tablewrap">
            <table className="tb fit ob-table">
              <thead>
                <tr>
                  <th scope="col">Organisation</th>
                  <th scope="col">Sector</th>
                  <th scope="col">City</th>
                  <th scope="col">Came from</th>
                  <th scope="col">Verified email</th>
                  <th scope="col">Date found</th>
                </tr>
              </thead>
              <tbody>
                {data.research.map((r) => {
                  const l = findLead(data, r.leadId)
                  return (
                    <tr key={r.leadId}>
                      <td data-label="Organisation">
                        <b>{l?.organisation ?? '-'}</b>
                      </td>
                      <td data-label="Sector">{l?.sector ?? '-'}</td>
                      <td data-label="City">{l?.city || '-'}</td>
                      <td data-label="Came from" className="small">
                        {r.from ?? r.source}
                      </td>
                      <td data-label="Verified email">
                        {r.verifiedEmail ? <Chip tone="green">Yes</Chip> : <Chip tone="grey">No</Chip>}
                      </td>
                      <td data-label="Date found">{r.dateFound}</td>
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </div>
  )
}
