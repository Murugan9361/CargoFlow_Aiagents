import { useState } from 'react'
import { Link } from 'react-router'
import { Area, AreaChart, Bar, BarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { useAgentsHealth } from '../api/queries'
import {
  CITIES,
  useLatestRun,
  useResearch,
  useStartRun,
  type ResearchData,
  type ResearchFilters,
} from '../api/research'
import { Kpi } from '../components/Kpi'
import { PageHead } from '../components/PageHead'
import { Empty, ErrorState, Loading } from '../components/States'
import { chart, color } from '../design/tokens'
import { formatIST, istDay, shiftDay } from '../lib/time'

const tick = { fontSize: chart.fontSize, fill: color.mute }
const tooltip = {
  contentStyle: { background: color.card, borderColor: color.line, color: color.ink },
  cursor: { fill: color.bg },
}

const utcFormat = (options: Intl.DateTimeFormatOptions) =>
  new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', ...options })
const weekday = utcFormat({ weekday: 'short' })
const dayMonth = utcFormat({ day: 'numeric', month: 'short' })

export function ResearchStats({ stats }: { stats: ResearchData['stats'] }) {
  const share = stats.companies_found ? Math.round((stats.leads_enriched / stats.companies_found) * 100) : 0
  return (
    <div className="kpis">
      <Kpi label="Companies found" value={stats.companies_found} note="In the selected dates" />
      <Kpi label="Leads enriched" value={stats.leads_enriched} note={`${share}% of companies found`} />
      <Kpi label="Verified contacts" value={stats.verified_contacts} note="Phone or email confirmed" />
      <Kpi label="Duplicates removed" value={stats.duplicates_removed} note="Before entering the pipeline" />
    </div>
  )
}

export function ResearchFilterBar({
  value,
  onChange,
}: {
  value: ResearchFilters
  onChange: (value: ResearchFilters) => void
}) {
  const set = (patch: Partial<ResearchFilters>) => onChange({ ...value, ...patch })
  return (
    <div className="filters">
      <label className="field">
        City
        <select className="input" value={value.city} onChange={(e) => set({ city: e.target.value })}>
          <option value="">All cities</option>
          {CITIES.map((city) => (
            <option key={city}>{city}</option>
          ))}
        </select>
      </label>
      <label className="field">
        From
        <input
          className="input"
          type="date"
          value={value.from}
          max={value.to}
          onChange={(e) => e.target.value && set({ from: e.target.value })}
        />
      </label>
      <label className="field">
        To
        <input
          className="input"
          type="date"
          value={value.to}
          min={value.from}
          onChange={(e) => e.target.value && set({ to: e.target.value })}
        />
      </label>
    </div>
  )
}

function Charts({ data }: { data: ResearchData }) {
  const format = data.perDay.length <= 7 ? weekday : dayMonth
  const days = data.perDay.map((d) => ({ day: format.format(new Date(d.date)), count: d.count }))
  return (
    <div className="grid2">
      <section className="card">
        <h3>Companies found per day</h3>
        <div
          className="chartbox"
          role="img"
          aria-label={`Companies found per day: ${days.map((d) => `${d.day} ${d.count}`).join(', ')}`}
        >
          <ResponsiveContainer width="100%" height="100%">
            <AreaChart data={days} margin={chart.margin}>
              <XAxis dataKey="day" tick={tick} axisLine={false} tickLine={false} />
              <YAxis
                width={chart.valueAxisWidth}
                allowDecimals={false}
                tick={tick}
                axisLine={false}
                tickLine={false}
              />
              <Tooltip {...tooltip} />
              <Area
                dataKey="count"
                name="Companies"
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
        <h3>Leads by business type</h3>
        <div
          className="chartbox"
          role="img"
          aria-label={`Leads by business type: ${data.byType.map((t) => `${t.business_type} ${t.count}`).join(', ')}`}
        >
          <ResponsiveContainer width="100%" height="100%">
            <BarChart data={data.byType} layout="vertical" margin={chart.margin}>
              <XAxis type="number" hide />
              <YAxis
                type="category"
                dataKey="business_type"
                width={chart.labelAxisWidth}
                tick={tick}
                axisLine={false}
                tickLine={false}
                interval={0}
              />
              <Tooltip {...tooltip} />
              <Bar
                dataKey="count"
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
      </section>
    </div>
  )
}

export function Research() {
  const [filters, setFilters] = useState<ResearchFilters>(() => {
    const today = istDay(new Date())
    return { from: shiftDay(today, -6), to: today, city: '' }
  })
  const validRange = filters.from <= filters.to
  const query = useResearch(filters, validRange)
  const latest = useLatestRun().data
  const start = useStartRun()
  const health = useAgentsHealth()

  const h = health.data?.agents.find((x) => x.service === 'research-agent')
  const [tone, status] = !h
    ? ['tone-off', 'No data']
    : !h.healthy
      ? ['tone-bad', 'Down']
      : h.ready
        ? ['tone-ok', 'Healthy']
        : ['tone-warn', 'Not ready']
  const running = start.isPending || latest?.status === 'running'
  const d = query.data

  return (
    <>
      <Link className="back" to="/agents">
        ← All agents
      </Link>
      <PageHead title="Research Agent" subtitle="Finds freight companies and enriches them into leads." />
      <div className="agentbar">
        <span className={`st ${tone}`}>{status}</span>
        <span className="small mut">
          {latest
            ? `Last run ${formatIST(latest.finished_at ?? latest.started_at)} · ${latest.status.replace('_', ' ')}`
            : 'No runs yet'}
        </span>
        <button className="btn end" disabled={running} onClick={() => start.mutate()}>
          {running ? 'Research running…' : 'Run research now'}
        </button>
      </div>
      {start.error && (
        <div className="banner" role="alert">
          {start.error.message}
        </div>
      )}
      {latest?.alert && (
        <div className="banner" role="alert">
          {latest.alert}
        </div>
      )}
      <ResearchFilterBar value={filters} onChange={setFilters} />
      {!validRange ? (
        <Empty>The “From” date must be on or before the “To” date.</Empty>
      ) : query.isPending ? (
        <Loading />
      ) : query.isError ? (
        <ErrorState error={query.error} onRetry={() => void query.refetch()} />
      ) : !d ? null : (
        <>
          <ResearchStats stats={d.stats} />
          <div className="stack">
            <Charts data={d} />
            <section className="card">
              <h3>Recent research</h3>
              {d.recent.length ? (
                <div className="tablewrap">
                  <table className="tb fit">
                    <thead>
                      <tr>
                        <th scope="col">Company</th>
                        <th scope="col">City</th>
                        <th scope="col">Type</th>
                        <th scope="col">Result</th>
                      </tr>
                    </thead>
                    <tbody>
                      {d.recent.map((row) => (
                        <tr key={row.id}>
                          <td>
                            {row.company}
                            <small className="stamp">{formatIST(row.found_at)}</small>
                          </td>
                          <td>{row.city ?? '—'}</td>
                          <td>{row.business_type ?? '—'}</td>
                          <td>{row.result}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <Empty>No companies match these filters.</Empty>
              )}
            </section>
          </div>
        </>
      )}
    </>
  )
}
